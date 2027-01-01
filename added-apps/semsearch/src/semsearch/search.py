"""Hybrid search: meaning (the model's vectors) and exact words (SQLite FTS5).

Meaning is cosine similarity put on one scale per query. Every vector is scored
anyway, so the distribution is free: each score becomes "how many standard
deviations above the average of its modality", and only segments that stand
out count as matches. Text, image and audio vectors sit at different levels for
the same query, which is why the average is taken per modality. That also gives
an honest "nothing found". Words rescue what a vector cannot hold exactly:
codes, IDs and names. (The scoring follows the design notes published with
DigUp, MIT; the implementation here is independent.)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from .embedder import DIMENSIONS
from .rules import AUDIO, CODE, DOCS, DOCUMENT, IMAGE, KINDS, PDF, SOURCE, VIDEO
from .store import SCALE_SEGMENTS, Store

Z_GATE = 2.0              # how far a meaning match must stand out
SMALL_INDEX = 20          # with fewer vectors the scale is too rough for the full gate
WORD_WEIGHT = 2.0
CODE_WORD_WEIGHT = 1.0    # the words of a query are everywhere in code
WEAK_RATIO = 0.5          # hits scoring below this share of the best are "weaker matches"
SNIPPET_CHARS = 320
CONTEXT_CHARS = 2400      # the matched passage or stretch of code, for the preview

STOPWORDS = frozenset("""a an and are as at be but by for from how i if in into is it its me my of on or our
so that the their them then there these they this to was we were what when where which who why will with you
your about show find search file files""".split())

KIND_HINTS = {
    PDF: {"pdf", "pdfs"},
    IMAGE: {"photo", "photos", "picture", "pictures", "image", "images", "screenshot", "screenshots", "pic"},
    VIDEO: {"video", "videos", "clip", "movie", "footage"},
    AUDIO: {"audio", "song", "songs", "recording", "recordings", "podcast", "music", "sound"},
    DOCUMENT: {"document", "documents", "doc", "docs", "spreadsheet", "slides", "presentation", "note", "notes"},
}

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_QUOTED = re.compile(r'"([^"]+)"')
_FILTER = re.compile(r"(?:^|\s)(ext|kind|type|in):(\S+)", re.IGNORECASE)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:::|\.|->)[A-Za-z_][A-Za-z0-9_]*)*")
_SUBWORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_DEFINERS = re.compile(
    r"\b(?:def|fn|func|function|class|struct|enum|trait|interface|type|impl|module|mod|const|let|var|val|"
    r"static|macro_rules!|#define|sub|proc|package|namespace)\b")


@dataclass
class Query:
    text: str                       # what is embedded and matched, without filters
    code: bool = False
    kinds: set[str] | None = None
    extensions: set[str] = field(default_factory=set)
    folder: str | None = None
    phrases: list[str] = field(default_factory=list)
    prefix_last: bool = False

    @property
    def collection(self) -> str:
        return CODE if self.code else DOCS


def parse_query(raw: str, kinds: list[str] | None = None) -> Query:
    """Splits what was typed into the words to search and its filters ("code:", ext:, kind:, in:, "phrases")."""
    text = raw.strip()
    code = text[:5].lower() == "code:"
    if code:
        text = text[5:].strip()
    query = Query(text="", code=code, prefix_last=bool(raw) and not raw[-1].isspace())
    chosen = {kind for kind in (kinds or []) if kind in KINDS}
    for match in _FILTER.finditer(text):
        key, value = match.group(1).lower(), match.group(2).lower()
        if key == "ext":
            query.extensions.update(part.lstrip(".") for part in value.split(",") if part.strip("."))
        elif key == "in":
            query.folder = value
        elif value in KINDS:
            chosen.add(value)
    text = _FILTER.sub(" ", text)
    query.phrases = [phrase.strip() for phrase in _QUOTED.findall(text) if phrase.strip()]
    query.text = " ".join(text.replace('"', " ").split())
    if SOURCE in chosen:
        query.code = True
    query.kinds = (chosen - {SOURCE}) or None if not query.code else None
    return query


def terms(text: str) -> list[str]:
    """The content words of a query, as keyword search keeps them."""
    seen, out = set(), []
    for word in _TOKEN.findall(text.lower()):
        if len(word) >= 2 and word not in STOPWORDS and word not in seen:
            seen.add(word)
            out.append(word)
    return out


def is_lookup(text: str) -> bool:
    """A query made of codes, IDs or long numbers means nothing to an embedding and everything to keywords."""
    words = _TOKEN.findall(text)
    if not words:
        return False
    def code_like(word: str) -> bool:
        digits = sum(character.isdigit() for character in word)
        return (digits >= 1 and len(word) >= 4) or (word.isupper() and len(word) >= 3 and word.isascii())
    return all(code_like(word) for word in words)


def identifier(text: str) -> str | None:
    """A code query that is one name ("quantize_row", "Indexer.finishLongFiles"), or None."""
    text = text.strip()
    if not _IDENTIFIER.fullmatch(text):
        return None
    plain = text.replace("::", "").replace(".", "").replace("->", "")
    mixed_case = plain != plain.lower() and plain != plain.capitalize()
    if "_" in text or mixed_case or plain != text:
        return text
    return None


def _phrase(words: str) -> str | None:
    tokens = _TOKEN.findall(words.lower())
    return '"' + " ".join(tokens) + '"' if tokens else None


class VectorSet:
    """The vectors of one collection in memory, as float16 rows scored a block at a time."""

    def __init__(self, collection: str) -> None:
        self.collection = collection
        self.lock = threading.Lock()
        self.generation = -1
        self.loaded = False
        self.checked_at = 0.0
        self._clear()

    def _clear(self) -> None:
        self.ids = np.zeros(0, dtype=np.int64)
        self.files = np.zeros(0, dtype=np.int64)
        self.modality = np.zeros(0, dtype=np.uint8)
        self.scale = np.zeros(0, dtype=bool)
        self.kinds = np.zeros(0, dtype=np.uint8)
        self.vectors = np.zeros((0, DIMENSIONS), dtype=np.float16)

    def release(self) -> None:
        with self.lock:
            self._clear()
            self.loaded = False
            self.generation = -1

    def rows(self, store: Store, min_interval: float = 0.0) -> "Rows":
        """The rows, brought in line with the index first: what is gone is dropped, what is new appended.

        The arrays handed out are never changed afterwards, so a search can use them while another syncs.
        """
        with self.lock:
            self._sync(store, min_interval)
            return Rows(self.ids, self.files, self.modality, self.scale, self.kinds, self.vectors)

    def _sync(self, store: Store, min_interval: float) -> None:
        if self.loaded and store.generation == self.generation:
            return
        now = time.monotonic()
        if self.loaded and now - self.checked_at < min_interval:
            return   # while indexing runs, a few seconds of staleness beat re-reading on every keystroke
        generation = store.generation
        ids, files, modality, scale, kinds, blobs = [], [], [], [], [], []
        with store.read() as db:
            present = np.fromiter(
                (row[0] for row in db.execute(
                    "SELECT s.id FROM segments s JOIN files f ON f.id = s.file_id "
                    "WHERE f.collection = ? AND s.vector IS NOT NULL", (self.collection,))),
                dtype=np.int64)
            if self.ids.size:
                keep = np.isin(self.ids, present, assume_unique=True)
                if not keep.all():
                    self.ids, self.files, self.modality = self.ids[keep], self.files[keep], self.modality[keep]
                    self.scale, self.kinds, self.vectors = self.scale[keep], self.kinds[keep], self.vectors[keep]
            last = int(self.ids[-1]) if self.ids.size else 0
            for segment_id, file_id, mode, ordinal, kind, blob in db.execute(
                    "SELECT s.id, s.file_id, s.modality, s.ord, f.kind, s.vector FROM segments s "
                    "JOIN files f ON f.id = s.file_id WHERE f.collection = ? AND s.vector IS NOT NULL AND s.id > ? "
                    "ORDER BY s.id", (self.collection, last)):
                if len(blob) != DIMENSIONS * 2:
                    continue
                ids.append(segment_id)
                files.append(file_id)
                modality.append(mode)
                scale.append(ordinal < SCALE_SEGMENTS)
                kinds.append(KINDS.index(kind) if kind in KINDS else 0)
                blobs.append(blob)
        if ids:
            block = np.frombuffer(b"".join(blobs), dtype=np.float16).reshape(len(ids), DIMENSIONS)
            self.ids = np.concatenate([self.ids, np.asarray(ids, dtype=np.int64)])
            self.files = np.concatenate([self.files, np.asarray(files, dtype=np.int64)])
            self.modality = np.concatenate([self.modality, np.asarray(modality, dtype=np.uint8)])
            self.scale = np.concatenate([self.scale, np.asarray(scale, dtype=bool)])
            self.kinds = np.concatenate([self.kinds, np.asarray(kinds, dtype=np.uint8)])
            self.vectors = np.concatenate([self.vectors, block])
        self.loaded = True
        self.generation = generation
        self.checked_at = now


@dataclass(frozen=True)
class Rows:
    ids: np.ndarray
    files: np.ndarray
    modality: np.ndarray
    scale: np.ndarray
    kinds: np.ndarray
    vectors: np.ndarray

    def cosine(self, query: np.ndarray, block: int = 16384) -> np.ndarray:
        scores = np.empty(self.ids.size, dtype=np.float32)
        query = query.astype(np.float32)
        for start in range(0, self.ids.size, block):
            scores[start:start + block] = self.vectors[start:start + block].astype(np.float32) @ query
        return scores


def meaning_scores(scores: np.ndarray, modality: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """Each score as standard deviations above its modality's average for this query.

    The averages and the deviation come from the rows in `scale` (a file's first
    segments): a book's hundreds of pages would otherwise pull the text average
    down for every query. Scaling each modality by its own deviation inflates the
    narrow ones, so one deviation, of all rows together, is used.
    """
    if scores.size == 0:
        return scores
    base = scale if scale.sum() >= SMALL_INDEX else np.ones_like(scale)
    overall = float(scores[base].mean())
    centred = np.empty_like(scores)
    for mode in np.unique(modality):
        rows = modality == mode
        sample = rows & base
        centred[rows] = scores[rows] - (float(scores[sample].mean()) if sample.sum() >= SMALL_INDEX else overall)
    deviation = float(centred[base].std())
    return centred / max(deviation, 1e-6)


def excerpt(text: str, words: list[str], limit: int = SNIPPET_CHARS) -> str:
    """The part of `text` around the first of `words`, on one line."""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    position = -1
    lower = flat.lower()
    for word in words:
        found = lower.find(word)
        if found >= 0 and (position < 0 or found < position):
            position = found
    start = max(0, position - limit // 4) if position > 0 else 0
    if start:
        space = flat.find(" ", start)
        start = space + 1 if 0 <= space < start + 40 else start
    piece = flat[start:start + limit]
    if start + limit < len(flat):
        piece = piece.rsplit(" ", 1)[0] + "…"
    return ("…" if start else "") + piece


def _mentions(name: str) -> re.Pattern:
    last = re.split(r"::|\.|->", name)[-1]
    return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(last)}(?![A-Za-z0-9_])")


def defines(text: str, name: str) -> bool:
    """Whether a stretch of code holds a line that defines `name` (rather than only using it)."""
    mention = _mentions(name)
    return any(mention.search(line) and _DEFINERS.search(line) for line in text.split("\n"))


def focus_line(text: str, first_line: int, name: str | None, words: list[str]) -> int | None:
    """In a stretch of code: the line defining `name`, else the first line with one of the query's words."""
    lines = text.split("\n")
    if name:
        mention = _mentions(name)
        first = None
        for offset, line in enumerate(lines):
            if mention.search(line):
                if _DEFINERS.search(line):
                    return first_line + offset
                first = first if first is not None else offset
        if first is not None:
            return first_line + first
    for offset, line in enumerate(lines):
        lower = line.lower()
        if any(word in lower for word in words):
            return first_line + offset
    return None


class Searcher:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.sets = {DOCS: VectorSet(DOCS), CODE: VectorSet(CODE)}

    def release(self) -> None:
        for vectors in self.sets.values():
            vectors.release()

    def loaded_vectors(self) -> int:
        return sum(vectors.ids.size for vectors in self.sets.values())

    def _keyword(self, db, query: Query, words: list[str], name: str | None):
        """(best segment per file by bm25, share of the query's words found per file, files holding every phrase)."""
        patterns: list[str] = []
        if name:
            pattern = _phrase(" ".join(_SUBWORDS.findall(name)) or name)
            patterns = [pattern] if pattern else []
        else:
            for index, word in enumerate(words):
                prefix = query.prefix_last and index == len(words) - 1
                if not prefix and len(word) >= 3:
                    # A word that is in no file as typed matches as the start of longer ones ("grok" → "Grok4").
                    try:
                        present = db.execute("SELECT 1 FROM fts WHERE fts MATCH ? LIMIT 1", (f'"{word}"',)).fetchone()
                    except Exception:
                        present = True
                    prefix = present is None
                patterns.append(f'"{word}"*' if prefix else f'"{word}"')
        required = None
        for phrase in query.phrases:
            pattern = _phrase(phrase)
            if not pattern:
                continue
            files = {row[0] for row in db.execute(
                "SELECT DISTINCT s.file_id FROM fts JOIN segments s ON s.id = fts.rowid WHERE fts MATCH ?", (pattern,))}
            required = files if required is None else required & files
        best: dict[int, int] = {}
        coverage: dict[int, float] = {}
        if patterns:
            rows = db.execute(
                """SELECT s.file_id, s.id FROM fts JOIN segments s ON s.id = fts.rowid
                   JOIN files f ON f.id = s.file_id WHERE fts MATCH ? AND f.collection = ?
                   ORDER BY bm25(fts, 3.0, 1.0) LIMIT 4000""", (" OR ".join(patterns), query.collection))
            for file_id, segment_id in rows:
                if file_id not in best and len(best) < 400:
                    best[file_id] = segment_id
            if best:
                listed = ",".join(str(file_id) for file_id in best)
                for pattern in patterns:
                    for (file_id,) in db.execute(
                            f"""SELECT DISTINCT s.file_id FROM fts JOIN segments s ON s.id = fts.rowid
                                WHERE fts MATCH ? AND s.file_id IN ({listed})""", (pattern,)):
                        coverage[file_id] = coverage.get(file_id, 0.0) + 1.0 / len(patterns)
        return best, coverage, required

    def _defining_segment(self, db, file_id: int, name: str) -> int | None:
        pattern = _phrase(" ".join(_SUBWORDS.findall(name)) or name)
        if not pattern:
            return None
        rows = db.execute(
            """SELECT s.id, s.text FROM fts JOIN segments s ON s.id = fts.rowid
               WHERE fts MATCH ? AND s.file_id = ? AND s.kind = 'lines' ORDER BY s.ord LIMIT 200""",
            (pattern, file_id))
        return next((segment_id for segment_id, text in rows if text and defines(text, name)), None)

    def search(self, query: Query, vector: np.ndarray | None, limit: int = 30, indexing: bool = False) -> dict:
        with self.store.read() as db:
            return self._search(db, query, vector, limit, indexing)

    def _search(self, db, query: Query, vector: np.ndarray | None, limit: int, indexing: bool) -> dict:
        started = time.monotonic()
        store = self.store
        words = terms(query.text)
        name = identifier(query.text) if query.code else None
        kind_codes = None
        if query.kinds:
            kind_codes = np.asarray([KINDS.index(kind) for kind in query.kinds], dtype=np.uint8)

        keyword_best, coverage, required = self._keyword(db, query, words, name)

        # Meaning: every vector on this query's scale, each file's best segment. Rows are kept when they stand
        # out, or when their file matched by words (its meaning still adds to its score).
        semantic: dict[int, tuple[float, float, int]] = {}
        gate = Z_GATE
        if vector is not None:
            rows_now = self.sets[query.collection].rows(store, min_interval=5.0 if indexing else 0.0)
            if rows_now.ids.size:
                if rows_now.ids.size < SMALL_INDEX:
                    gate = 1.0
                cosine = rows_now.cosine(vector)
                z = meaning_scores(cosine, rows_now.modality, rows_now.scale)
                wanted = z >= gate
                if coverage:
                    worded = np.fromiter(coverage, dtype=np.int64, count=len(coverage))
                    wanted |= (z > 0) & np.isin(rows_now.files, worded)
                if kind_codes is not None:
                    wanted &= np.isin(rows_now.kinds, kind_codes)
                rows = np.nonzero(wanted)[0]
                rows = rows[np.argsort(-z[rows], kind="stable")]
                for row in rows:
                    file_id = int(rows_now.files[row])
                    if file_id not in semantic:
                        semantic[file_id] = (float(z[row]), float(cosine[row]), int(rows_now.ids[row]))

        # A file qualifies by standing out in meaning, or by holding at least half of the query's words.
        # Score: meaning + a bonus that grows with word coverage (+1 for the kind the query names). One common
        # word cannot beat a strong meaning match; all the words of an exact lookup usually do.
        lookup = is_lookup(query.text) or name is not None
        word_weight = CODE_WORD_WEIGHT if query.code else WORD_WEIGHT
        meaning_weight, words_weight = (0.5, word_weight * 2) if lookup else (1.0, word_weight)
        candidates = {file_id for file_id, (z_score, _, _) in semantic.items() if z_score >= gate}
        candidates |= {file_id for file_id, share in coverage.items() if share >= 0.5}
        if required is not None:
            candidates &= required
        if not candidates:
            return {"hits": [], "took_ms": round((time.monotonic() - started) * 1000, 1), "terms": words}

        files: dict[int, tuple] = {}
        listed = sorted(candidates)
        for start in range(0, len(listed), 500):
            chunk = ",".join(str(file_id) for file_id in listed[start:start + 500])
            for row in db.execute(f"SELECT id, path, root, kind, size, mtime_ns, info FROM files WHERE id IN ({chunk})"):
                files[row[0]] = row[1:]
        hinted = {kind for kind, names in KIND_HINTS.items() if names & set(_TOKEN.findall(query.text.lower()))}
        scored: list[tuple[float, int]] = []
        for file_id in candidates:
            entry = files.get(file_id)
            if entry is None:
                continue
            path, _, kind = entry[0], entry[1], entry[2]
            if query.kinds and kind not in query.kinds:
                continue
            if query.extensions and path.rsplit(".", 1)[-1].lower() not in query.extensions:
                continue
            if query.folder and query.folder not in path.lower():
                continue
            z_score = semantic.get(file_id, (0.0, 0.0, 0))[0]
            score = meaning_weight * max(z_score, 0.0) + words_weight * coverage.get(file_id, 0.0) ** 1.5
            if kind in hinted:
                score += 1.0
            scored.append((score, file_id))
        scored.sort(key=lambda item: (-item[0], item[1]))

        hits = []
        top = scored[0][0] if scored else 0.0
        for score, file_id in scored[:limit]:
            path, root, kind, size, mtime_ns, info = files[file_id]
            meaning = semantic.get(file_id)
            keyword_segment = keyword_best.get(file_id)
            # Point at the best meaning segment when it stands out; else at the segment the words matched.
            by_meaning = meaning is not None and (meaning[0] >= gate or keyword_segment is None)
            segment_id = meaning[2] if by_meaning else keyword_segment
            if name and keyword_segment is not None:
                # A name looked up points at the stretch that defines it, not at the ones that use it.
                segment_id = self._defining_segment(db, file_id, name) or keyword_segment
            segment = db.execute("SELECT kind, loc, loc_end, text FROM segments WHERE id = ?", (segment_id,)).fetchone()
            if segment is None:
                continue   # the file changed since the vectors were read
            segment_kind, loc, loc_end, text = segment
            snippet, line, context = None, None, None
            if text:
                snippet = excerpt(text, words)
                context = text[:CONTEXT_CHARS]
                if segment_kind == "lines" and loc is not None:
                    line = focus_line(text, int(loc), name, words) or int(loc)
            elif keyword_segment is not None and keyword_segment != segment_id:
                # A picture or a moment of sound has no words of its own; quote the file's matching text, if any.
                other = db.execute("SELECT kind, text FROM segments WHERE id = ?", (keyword_segment,)).fetchone()
                if other and other[0] != "name" and other[1]:
                    snippet = excerpt(other[1], words)
            hits.append({
                "path": path,
                "name": os.path.basename(path),
                "folder": os.path.dirname(path),
                "root": root,
                "kind": kind,
                "collection": query.collection,
                "score": round(score, 3),
                "z": round(meaning[0], 3) if meaning else None,
                "cosine": round(meaning[1], 4) if meaning else None,
                "semantic": bool(meaning and meaning[0] >= gate),
                "keyword": round(coverage.get(file_id, 0.0), 2),
                "weak": score < WEAK_RATIO * top,
                "segment": segment_kind,
                "loc": loc,
                "loc_end": loc_end,
                "line": line,
                "snippet": snippet,
                "context": context,
                "size": size,
                "modified": mtime_ns / 1e9,
                "info": json.loads(info) if info else {},
                "available": os.path.exists(path),
            })
        return {"hits": hits, "took_ms": round((time.monotonic() - started) * 1000, 1), "terms": words,
                "total": len(scored)}
