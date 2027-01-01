"""The index: one SQLite file holding files, their searchable segments, vectors and the keyword index.

A file has one `name` segment (keywords only) and any number of content
segments, each with the place it came from and, when the model embedded it, a
768-dimension vector stored as float16. Writes go through one connection under
a lock; each reader borrows a connection of its own (WAL mode).
"""

from __future__ import annotations

import json
import os
import queue
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np

SCHEMA = 1

# Modalities a vector can come from; scores are compared within one.
NONE, TEXT, IMAGE, AUDIO = 0, 1, 2, 3
# Only a file's first segments set the scale of a query's scores (search.meaning_scores).
SCALE_SEGMENTS = 30

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collection TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    root TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    quick_hash TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    indexed_at REAL,
    info TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS files_status ON files(collection, status);
CREATE TABLE IF NOT EXISTS segments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    kind TEXT NOT NULL,
    modality INTEGER NOT NULL,
    loc REAL,
    loc_end REAL,
    text TEXT,
    vector BLOB
);
CREATE INDEX IF NOT EXISTS segments_file ON segments(file_id);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    name, body, content='', contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2'
);
"""

_NAME_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+|[^\W\d_]+", re.UNICODE)


def name_text(path: str, root: str) -> str:
    """A file's name and the folders under its root, also split at camelCase and separators."""
    relative = os.path.relpath(path, root) if path.startswith(root.rstrip("/") + "/") else os.path.basename(path)
    words = " ".join(_NAME_WORDS.findall(relative))
    return f"{relative.replace('/', ' ')} {words}"


@dataclass
class Segment:
    kind: str                     # passage, page, page_image, slide, sheet, image, audio, frame, lines
    modality: int
    text: str | None = None       # what keyword search reads and snippets quote
    loc: float | None = None
    loc_end: float | None = None
    vector: np.ndarray | None = None


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.db = self._connect()
        # A Python SQLite connection must not be used by two threads at once: readers borrow one each.
        self.idle: queue.Queue[sqlite3.Connection] = queue.Queue(maxsize=8)
        with self.lock, self.db:
            self.db.executescript(_SCHEMA_SQL)
            self.db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(SCHEMA),))
        found = self.meta("schema")
        if found != str(SCHEMA):
            raise RuntimeError(f"index schema {found} is newer than this program ({SCHEMA}): {path}")
        # Bumped on every change to segments, so readers know their vectors are stale.
        self.generation = 0

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=60, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def read(self):
        """A connection for reading, for the length of the block (WAL: readers never wait for the writer)."""
        try:
            db = self.idle.get_nowait()
        except queue.Empty:
            db = self._connect()
        try:
            yield db
        finally:
            try:
                self.idle.put_nowait(db)
            except queue.Full:
                db.close()

    def close(self) -> None:
        with self.lock:
            self.db.close()
        while True:
            try:
                self.idle.get_nowait().close()
            except queue.Empty:
                return

    # ── meta ────────────────────────────────────────────────────────────────
    def meta(self, key: str) -> str | None:
        with self.read() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, value))

    # ── files ───────────────────────────────────────────────────────────────
    def known(self, collection: str) -> dict[str, tuple[int, int, int, str, str | None, str]]:
        """path → (id, size, mtime_ns, status, quick_hash, kind) for a collection."""
        with self.read() as db:
            rows = db.execute(
                "SELECT path, id, size, mtime_ns, status, quick_hash, kind FROM files WHERE collection = ?",
                (collection,))
            return {row[0]: row[1:] for row in rows}

    def add_file(self, collection: str, path: str, root: str, kind: str, size: int, mtime_ns: int,
                 quick_hash: str | None) -> int:
        with self.lock, self.db:
            cursor = self.db.execute(
                "INSERT INTO files(collection, path, root, kind, size, mtime_ns, quick_hash) VALUES (?,?,?,?,?,?,?)",
                (collection, path, root, kind, size, mtime_ns, quick_hash))
            file_id = cursor.lastrowid
            self._write_name(file_id, path, root)
            return file_id

    def _write_name(self, file_id: int, path: str, root: str) -> None:
        old = self.db.execute("SELECT id FROM segments WHERE file_id = ? AND kind = 'name'", (file_id,)).fetchone()
        if old:
            self.db.execute("DELETE FROM fts WHERE rowid = ?", (old[0],))
            self.db.execute("DELETE FROM segments WHERE id = ?", (old[0],))
        cursor = self.db.execute("INSERT INTO segments(file_id, ord, kind, modality) VALUES (?, -1, 'name', ?)",
                                 (file_id, NONE))
        self.db.execute("INSERT INTO fts(rowid, name, body) VALUES (?, ?, '')", (cursor.lastrowid, name_text(path, root)))

    def mark_changed(self, file_id: int, kind: str, size: int, mtime_ns: int, quick_hash: str | None) -> None:
        with self.lock, self.db:
            self.db.execute(
                "UPDATE files SET kind = ?, size = ?, mtime_ns = ?, quick_hash = ?, status = 'pending', error = NULL, "
                "attempts = 0 WHERE id = ?", (kind, size, mtime_ns, quick_hash, file_id))

    def move_file(self, file_id: int, path: str, root: str, mtime_ns: int) -> None:
        """A file found again under another name: its segments and vectors are kept."""
        with self.lock, self.db:
            self.db.execute("UPDATE files SET path = ?, root = ?, mtime_ns = ? WHERE id = ?",
                            (path, root, mtime_ns, file_id))
            self._write_name(file_id, path, root)
            self.generation += 1

    def remove_files(self, file_ids: list[int]) -> None:
        with self.lock, self.db:
            for file_id in file_ids:
                self._drop_segments(file_id, keep_name=False)
                self.db.execute("DELETE FROM files WHERE id = ?", (file_id,))
            if file_ids:
                self.generation += 1

    def _drop_segments(self, file_id: int, keep_name: bool) -> None:
        condition = "file_id = ?" + (" AND kind != 'name'" if keep_name else "")
        ids = [row[0] for row in self.db.execute(f"SELECT id FROM segments WHERE {condition}", (file_id,))]
        self.db.executemany("DELETE FROM fts WHERE rowid = ?", ((segment_id,) for segment_id in ids))
        self.db.execute(f"DELETE FROM segments WHERE {condition}", (file_id,))

    def pending(self, limit: int = 0) -> list[tuple[int, str, str, str, str]]:
        """(id, collection, path, root, kind) of files waiting to be read, quick kinds first."""
        sql = """SELECT id, collection, path, root, kind FROM files WHERE status = 'pending'
                 ORDER BY CASE kind WHEN 'image' THEN 0 WHEN 'document' THEN 1 WHEN 'pdf' THEN 2
                          WHEN 'code' THEN 3 WHEN 'audio' THEN 4 ELSE 5 END, size"""
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self.read() as db:
            return db.execute(sql).fetchall()

    def save_segments(self, file_id: int, segments: list[Segment], info: dict, quick_hash: str | None = None) -> None:
        """Replaces a file's content segments and marks it indexed, in one transaction."""
        with self.lock, self.db:
            if self.db.execute("SELECT 1 FROM files WHERE id = ?", (file_id,)).fetchone() is None:
                return   # removed while it was being read
            self._drop_segments(file_id, keep_name=True)
            for ordinal, segment in enumerate(segments):
                vector = None
                if segment.vector is not None:
                    vector = np.asarray(segment.vector, dtype=np.float16).tobytes()
                cursor = self.db.execute(
                    "INSERT INTO segments(file_id, ord, kind, modality, loc, loc_end, text, vector) VALUES (?,?,?,?,?,?,?,?)",
                    (file_id, ordinal, segment.kind, segment.modality, segment.loc, segment.loc_end, segment.text, vector))
                if segment.text:
                    self.db.execute("INSERT INTO fts(rowid, name, body) VALUES (?, '', ?)",
                                    (cursor.lastrowid, segment.text))
            self.db.execute(
                "UPDATE files SET status = 'indexed', error = NULL, indexed_at = ?, info = ?, quick_hash = ? WHERE id = ?",
                (time.time(), json.dumps(info, ensure_ascii=False), quick_hash, file_id))
            self.generation += 1

    def mark_failed(self, file_id: int, error: str) -> None:
        with self.lock, self.db:
            self.db.execute("UPDATE files SET status = 'failed', error = ?, attempts = attempts + 1 WHERE id = ?",
                            (error[:500], file_id))

    def retry_failed(self, max_attempts: int | None = None) -> int:
        """Queues failed files again: all of them, or only those tried fewer than `max_attempts` times."""
        with self.lock, self.db:
            if max_attempts is None:
                cursor = self.db.execute("UPDATE files SET status = 'pending', attempts = 0 WHERE status = 'failed'")
            else:
                cursor = self.db.execute("UPDATE files SET status = 'pending' WHERE status = 'failed' AND attempts < ?",
                                         (max_attempts,))
            return cursor.rowcount

    def reset_vectors(self) -> None:
        """Drops every vector and queues every file again (the model or the way inputs are prepared changed).

        Vectors of two models must never be compared, so the old ones go at once; names and text stay
        searchable by keyword while the files are embedded again.
        """
        with self.lock, self.db:
            self.db.execute("UPDATE segments SET vector = NULL WHERE vector IS NOT NULL")
            self.db.execute("UPDATE files SET status = 'pending', error = NULL, attempts = 0")
            self.generation += 1

    # ── reading ─────────────────────────────────────────────────────────────
    def counts(self) -> dict:
        out: dict = {"collections": {}}
        with self.read() as db:
            rows = db.execute(
                "SELECT collection, kind, status, COUNT(*) FROM files GROUP BY collection, kind, status").fetchall()
            out["vectors"] = db.execute("SELECT COUNT(*) FROM segments WHERE vector IS NOT NULL").fetchone()[0]
        for collection, kind, status, count in rows:
            entry = out["collections"].setdefault(collection, {"files": 0, "indexed": 0, "pending": 0, "failed": 0,
                                                               "kinds": {}})
            entry["files"] += count
            entry[status] = entry.get(status, 0) + count
            kinds = entry["kinds"].setdefault(kind, {"files": 0, "indexed": 0})
            kinds["files"] += count
            if status == "indexed":
                kinds["indexed"] += count
        return out

    def failures(self, limit: int = 200) -> list[dict]:
        with self.read() as db:
            rows = db.execute(
                "SELECT path, kind, error, attempts FROM files WHERE status = 'failed' ORDER BY path LIMIT ?",
                (limit,)).fetchall()
        return [{"path": row[0], "kind": row[1], "error": row[2], "attempts": row[3]} for row in rows]
