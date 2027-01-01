"""Keeps the index in line with the chosen folders: finds what changed, reads it, embeds it.

One job runs at a time (the daemon holds the lock). A job scans every root,
then reads the files that are new or changed with a few workers. Files whose
folder is temporarily not there (an unmounted drive) keep what was indexed.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import extract, media, rules
from .embedder import (EmbedderError, InputRejected, LlamaServer, audio_input, document_prompt, embed_texts,
                       image_input)
from .store import AUDIO, IMAGE, NONE, TEXT, Segment, Store

# Anything that changes vectors is part of the fingerprint; an index never mixes settings.
PIPELINE = 1
MIN_PAGE_TEXT = 200       # a PDF page with less text than this is also embedded as a picture (scans, slides)
MAX_PDF_PAGES = 1500
MAX_PASSAGES = 3000       # per file; only machine-made giants get this far
AUTO_RETRIES = 3          # a failing file is tried on this many scans, then waits for a change or a manual retry
IMAGE_BATCH = 4
FRAME_BATCH = 8


class Skipped(Exception):
    """A file that is deliberately left out; it is recorded as indexed with a reason and no content."""


def fingerprint(model_id: str) -> str:
    return (f"{model_id} pipeline{PIPELINE} photo{media.PHOTO_TOKENS} shot{media.SCREENSHOT_TOKENS} "
            f"page{media.PAGE_TOKENS} frame{media.FRAME_TOKENS}/{media.FRAME_INTERVAL}s "
            f"audio{media.AUDIO_WINDOW}/{media.AUDIO_HOP}s passage{extract.PASSAGE_CHARS} "
            f"code{extract.CODE_STRETCH_CHARS}")


def quick_hash(path: str, size: int) -> str:
    """A cheap identity for a file's content: its size and its first and last 64 KiB."""
    digest = hashlib.sha256(str(size).encode())
    with open(path, "rb") as source:
        digest.update(source.read(65536))
        if size > 131072:
            source.seek(-65536, os.SEEK_END)
            digest.update(source.read(65536))
    return digest.hexdigest()


def title_of(path: str) -> str:
    stem = os.path.basename(path).rsplit(".", 1)[0]
    return " ".join(stem.replace("_", " ").replace("-", " ").split())


class Indexer:
    def __init__(self, config, store: Store, server: LlamaServer) -> None:
        self.config = config
        self.store = store
        self.server = server
        self.stop_requested = threading.Event()
        self.lock = threading.Lock()
        self.state: dict = {"phase": "idle", "total": 0, "done": 0, "failed": 0, "current": None,
                            "started_at": None, "finished_at": None, "error": None, "last_scan": None}

    def snapshot(self) -> dict:
        with self.lock:
            state = dict(self.state)
        if state["phase"] == "indexing" and state["done"] and state["started_at"]:
            elapsed = time.time() - state.get("indexing_since", state["started_at"])
            rate = state["done"] / max(elapsed, 1e-3)
            state["eta_seconds"] = round((state["total"] - state["done"]) / rate) if rate > 0 else None
        return state

    def _set(self, **changes) -> None:
        with self.lock:
            self.state.update(changes)

    # ── scanning ────────────────────────────────────────────────────────────
    def scan(self) -> dict:
        """Brings the list of files in line with the folders. Returns what changed."""
        summary = {"added": 0, "changed": 0, "removed": 0, "moved": 0, "unavailable": [], "at": time.time()}
        store = self.store
        plans = ((rules.DOCS, self.config.roots), (rules.CODE, self.config.code_roots))
        for collection, roots in plans:
            known = store.known(collection)
            seen: set[str] = set()
            fresh: list[tuple[rules.Found, str]] = []
            unavailable: list[str] = []
            for root in roots:
                if self.stop_requested.is_set():
                    return summary
                prefix = root.rstrip("/") + "/"
                had_files = any(path.startswith(prefix) for path in known)
                try:
                    with os.scandir(root) as entries:
                        empty = next(entries, None) is None
                except OSError:
                    empty = True
                # A folder that is gone, unreadable, or suddenly empty (a mount that is not there) keeps its index.
                if not os.path.isdir(root) or (empty and had_files):
                    unavailable.append(root)
                    continue
                for found in rules.walk(root, collection, self.config.git, self.stop_requested.is_set):
                    seen.add(found.path)
                    row = known.get(found.path)
                    if row is None:
                        fresh.append((found, root))
                    elif row[1] != found.size or row[2] != found.mtime_ns or row[5] != found.kind:
                        store.mark_changed(row[0], found.kind, found.size, found.mtime_ns, None)
                        summary["changed"] += 1
            if self.stop_requested.is_set():
                return summary
            summary["unavailable"] += unavailable
            away = tuple(root.rstrip("/") + "/" for root in unavailable)
            missing = {path: row for path, row in known.items()
                       if path not in seen and not (away and path.startswith(away))}
            # A new file with the content of one that disappeared was moved or renamed: keep its vectors.
            by_size: dict[int, list[str]] = {}
            for path, row in missing.items():
                if row[4] and row[3] == "indexed":
                    by_size.setdefault(row[1], []).append(path)
            for found, root in fresh:
                moved_from = None
                if found.size in by_size:
                    try:
                        identity = quick_hash(found.path, found.size)
                    except OSError:
                        identity = None
                    for path in by_size[found.size]:
                        row = missing.get(path)
                        if row and row[4] == identity and row[5] == found.kind:
                            moved_from = path
                            break
                if moved_from:
                    store.move_file(missing.pop(moved_from)[0], found.path, root, found.mtime_ns)
                    by_size[found.size].remove(moved_from)
                    summary["moved"] += 1
                else:
                    store.add_file(collection, found.path, root, found.kind, found.size, found.mtime_ns, None)
                    summary["added"] += 1
            if missing:
                store.remove_files([row[0] for row in missing.values()])
                summary["removed"] += len(missing)
        return summary

    # ── reading files ───────────────────────────────────────────────────────
    def _embed_texts(self, segments: list[Segment], prompts: list[str]) -> None:
        vectors = embed_texts(self.server, prompts)
        for segment, vector in zip(segments, vectors):
            segment.vector = vector

    def _passages(self, document: extract.Document, title: str) -> list[Segment]:
        segments, prompts = [], []
        for part in document.parts:
            for passage in extract.passages(part.text):
                if len(segments) >= MAX_PASSAGES:
                    break
                segments.append(Segment(part.label or "passage", TEXT, passage, part.loc))
                prompts.append(document_prompt(title, passage))
        self._embed_texts(segments, prompts)
        return segments

    def _document(self, path: str) -> tuple[list[Segment], dict]:
        with open(path, "rb") as source:
            head = source.read(8192)
        if rules.has_private_key(head):
            raise Skipped("contains a private key")
        document = extract.read_document(path)
        info = {"title": document.title} if document.title else {}
        return self._passages(document, title_of(path)), info

    def _pdf(self, path: str) -> tuple[list[Segment], dict]:
        document = extract.read_pdf(path, MAX_PDF_PAGES)
        title = title_of(path)
        segments: list[Segment] = []
        texts: list[Segment] = []
        prompts: list[str] = []
        for part in document.parts:
            page = int(part.loc)
            for passage in extract.passages(part.text):
                segment = Segment("page", TEXT, passage, page)
                segments.append(segment)
                texts.append(segment)
                prompts.append(document_prompt(title, passage))
            if len(part.text) < MIN_PAGE_TEXT:
                # A scan, a slide or a figure: what the page shows matters more than its few words.
                image = media.render_pdf_page(path, page)
                vector = self.server.embed([image_input(media.fit_image(image, media.PAGE_TOKENS))])[0]
                segments.append(Segment("page_image", IMAGE, loc=page, vector=vector))
            if len(segments) >= MAX_PASSAGES or self.stop_requested.is_set():
                break
        self._embed_texts(texts, prompts)
        info = dict(document.info or {})
        if document.title:
            info["title"] = document.title
        return segments, info

    def _code(self, path: str, root: str) -> tuple[list[Segment], dict]:
        with open(path, "rb") as source:
            data = source.read()
        if rules.looks_binary(data[:8192]):
            raise Skipped("binary content")
        if rules.has_private_key(data[:65536]):
            raise Skipped("contains a private key")
        text = extract.decode(data)
        if path.endswith(".ipynb"):
            text = extract.read_notebook(text)
        elif rules.looks_minified(text):
            raise Skipped("minified or generated")
        # The path inside its folder is the title: it says what the code belongs to.
        title = os.path.relpath(path, os.path.dirname(root.rstrip("/")))
        notebook = path.endswith(".ipynb")
        segments, prompts = [], []
        for first, last, body in extract.code_stretches(text)[:MAX_PASSAGES]:
            if notebook:   # line numbers of the extracted cells are not lines of the file
                segments.append(Segment("passage", TEXT, body))
            else:
                segments.append(Segment("lines", TEXT, body, first, last))
            prompts.append(document_prompt(title, body))
        self._embed_texts(segments, prompts)
        return segments, {"lines": text.count("\n") + 1}

    def _image(self, path: str) -> tuple[list[Segment], dict]:
        image = media.open_image(path)
        info = {"width": image.width, "height": image.height}
        if min(image.width, image.height) < media.MIN_IMAGE_SIDE:
            raise Skipped("smaller than a thumbnail")
        screenshot = media.is_screenshot(path)
        tokens = media.SCREENSHOT_TOKENS if screenshot else media.PHOTO_TOKENS
        vector = self.server.embed([image_input(media.fit_image(image, tokens))])[0]
        info["screenshot"] = screenshot
        return [Segment("image", IMAGE, vector=vector)], info

    def _sound(self, path: str, duration: float) -> list[Segment]:
        segments = []
        for start, end, wav in media.audio_windows(path, duration):
            if self.stop_requested.is_set():
                raise Interrupted()
            vector = self.server.embed([audio_input(wav)])[0]
            segments.append(Segment("audio", AUDIO, loc=round(start, 2), loc_end=round(end, 2), vector=vector))
        return segments

    def _tags(self, tags: dict) -> list[Segment]:
        words = " ".join(tags[key] for key in ("title", "artist", "album", "album_artist", "genre", "comment",
                                                "description", "show") if tags.get(key))
        return [Segment("tags", NONE, words[:2000])] if words.strip() else []

    def _audio(self, path: str) -> tuple[list[Segment], dict]:
        info = media.probe(path)
        if not info.has_audio:
            raise extract.ExtractError("no audio stream")
        segments = self._tags(info.tags) + self._sound(path, info.duration)
        return segments, {"duration": round(info.duration, 2)}

    def _video(self, path: str) -> tuple[list[Segment], dict]:
        info = media.probe(path)
        if not info.has_video and not info.has_audio:
            raise extract.ExtractError("no video or audio stream")
        segments = self._tags(info.tags)
        if info.has_video:
            batch: list[tuple[float, bytes]] = []

            def flush() -> None:
                vectors = self.server.embed([image_input(png) for _, png in batch])
                for (moment, _), vector in zip(batch, vectors):
                    segments.append(Segment("frame", IMAGE, loc=round(moment, 2), vector=vector))
                batch.clear()

            for moment, png in media.video_frames(path, info):
                if self.stop_requested.is_set():
                    raise Interrupted()
                batch.append((moment, png))
                if len(batch) >= FRAME_BATCH:
                    flush()
            if batch:
                flush()
        if info.has_audio:
            segments += self._sound(path, info.duration)
        details = {"duration": round(info.duration, 2)}
        if info.has_video:
            details.update(width=info.width, height=info.height)
        return segments, details

    def _read(self, path: str, root: str, kind: str) -> tuple[list[Segment], dict]:
        if kind == rules.SOURCE:
            return self._code(path, root)
        if kind == rules.PDF:
            return self._pdf(path)
        if kind == rules.IMAGE:
            return self._image(path)
        if kind == rules.AUDIO:
            return self._audio(path)
        if kind == rules.VIDEO:
            return self._video(path)
        return self._document(path)

    def _process(self, item: tuple[int, str, str, str, str]) -> None:
        file_id, _, path, root, kind = item
        if self.stop_requested.is_set():
            return
        self._set(current=path)
        failed = False
        try:
            try:
                size = os.stat(path).st_size
                identity = quick_hash(path, size)
                segments, info = self._read(path, root, kind)
            except Skipped as reason:
                segments, info, identity = [], {"skipped": str(reason)}, None
            self.store.save_segments(file_id, segments, info, identity)
        except Interrupted:
            return
        except FileNotFoundError:
            failed = True
            self.store.mark_failed(file_id, "the file is no longer there")
        except PermissionError:
            failed = True
            self.store.mark_failed(file_id, "permission denied")
        except InputRejected as error:
            failed = True
            self.store.mark_failed(file_id, f"the model refused this input: {error}")
        except EmbedderError as error:
            # The model itself is in trouble: stop the job and leave the file waiting.
            self._set(error=f"Embedding model unavailable: {error}")
            self.stop_requested.set()
            return
        except (extract.ExtractError, OSError, ValueError, MemoryError) as error:
            failed = True
            self.store.mark_failed(file_id, str(error) or type(error).__name__)
        except Exception as error:   # one unreadable file must never stop the job
            failed = True
            self.store.mark_failed(file_id, f"{type(error).__name__}: {error}")
        with self.lock:
            self.state["done"] += 1
            if failed:
                self.state["failed"] += 1

    # ── the job ─────────────────────────────────────────────────────────────
    def run(self, retry_failed: bool = False) -> None:
        """One pass: scan, then read everything that is waiting. The caller makes sure only one runs."""
        self.stop_requested.clear()
        self._set(phase="scanning", total=0, done=0, failed=0, current=None, error=None, started_at=time.time(),
                  finished_at=None)
        try:
            current = fingerprint(self.config.model_id)
            stored = self.store.meta("fingerprint")
            if stored != current:
                if stored is not None:
                    self.store.reset_vectors()
                self.store.set_meta("fingerprint", current)
            self.store.retry_failed(None if retry_failed else AUTO_RETRIES)
            summary = self.scan()
            self._set(last_scan=summary)
            if self.stop_requested.is_set():
                return
            waiting = self.store.pending()
            if not waiting:
                return
            self._set(phase="indexing", total=len(waiting), indexing_since=time.time())
            try:
                self.server.start()
            except EmbedderError as error:
                self._set(error=f"Embedding model unavailable: {error}")
                return
            with ThreadPoolExecutor(max_workers=max(1, self.config.index_workers),
                                    thread_name_prefix="index") as pool:
                list(pool.map(self._process, waiting))
        except Exception as error:
            self._set(error=f"Indexing stopped: {type(error).__name__}: {error}")
        finally:
            self.server.stop()
            self._set(phase="idle", current=None, finished_at=time.time())

    def stop(self) -> None:
        self.stop_requested.set()


class Interrupted(Exception):
    """The job was asked to stop in the middle of a long file; the file stays waiting."""
