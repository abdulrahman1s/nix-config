"""The search service: owns the index, the indexing job and the model processes.

It speaks HTTP with JSON bodies over a unix socket in the user's runtime
directory. The launcher extension is its only expected client; `semsearch` on
the command line talks to the same socket.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import signal
import socketserver
import sys
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler

from . import media
from .config import SOCKET_NAME, Config
from .embedder import EmbedderError, LlamaServer, query_prompt
from .extract import ExtractError
from .indexer import Indexer
from .rules import IMAGE, PDF, VIDEO
from .search import Searcher, parse_query
from .store import Store

QUERY_CACHE = 256
PREVIEW_FILES = 400
# Pictures a launcher can show as they are; anything else gets a PNG preview.
DIRECT_IMAGES = (".jpg", ".jpeg", ".png", ".webp", ".gif")


class Daemon:
    def __init__(self, config: Config) -> None:
        self.config = config
        for folder in (config.state_dir, config.cache_dir, config.runtime_dir):
            os.makedirs(folder, mode=0o700, exist_ok=True)
        self.previews = os.path.join(config.cache_dir, "previews")
        os.makedirs(self.previews, mode=0o700, exist_ok=True)
        # The GPU driver keeps compiled shaders where the service unit says; it does not create the folder.
        shaders = os.environ.get("__GL_SHADER_DISK_CACHE_PATH")
        if shaders:
            os.makedirs(shaders, mode=0o700, exist_ok=True)
        # One daemon per index: a second one would run a second indexing job over the same files.
        self.lock_file = open(os.path.join(config.state_dir, "daemon.lock"), "w")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("semsearch: another daemon already uses this index") from None
        self.store = Store(os.path.join(config.state_dir, "index.sqlite"))
        self.query_server = LlamaServer(config, "query")
        self.index_server = LlamaServer(config, "index")
        self.searcher = Searcher(self.store)
        self.indexer = Indexer(config, self.store, self.index_server)
        self.job_lock = threading.Lock()
        self.job: threading.Thread | None = None
        self.again: dict | None = None        # a pass asked for while one runs
        self.query_lock = threading.Lock()
        self.query_cache: OrderedDict[tuple[bool, str], object] = OrderedDict()
        self.query_error: str | None = None
        self.sessions: dict[str, int] = {}
        self.sessions_lock = threading.Lock()
        self.last_search = time.monotonic()
        self.closing = threading.Event()
        threading.Thread(target=self._idle_watch, name="idle", daemon=True).start()

    # ── model lifetime ──────────────────────────────────────────────────────
    def _idle_watch(self) -> None:
        """Stops the query encoder and frees the vectors once nobody has searched for a while."""
        while not self.closing.wait(15):
            idle = time.monotonic() - max(self.last_search, self.query_server.last_used)
            if idle >= self.config.query_idle_seconds and (self.query_server.running() or self.searcher.loaded_vectors()):
                with self.query_lock:
                    self.query_server.stop()
                self.searcher.release()

    def _query_vector(self, text: str, code: bool):
        key = (code, text)
        with self.query_lock:
            cached = self.query_cache.get(key)
            if cached is not None:
                self.query_cache.move_to_end(key)
                return cached
            # The query encoder holds 512 tokens; a pasted paragraph is cut rather than refused.
            vector = self.query_server.embed([query_prompt(text[:1200], code)], timeout=60)[0]
            self.query_cache[key] = vector
            while len(self.query_cache) > QUERY_CACHE:
                self.query_cache.popitem(last=False)
            return vector

    def prewarm(self) -> dict:
        self.last_search = time.monotonic()

        def warm() -> None:
            try:
                with self.query_lock:
                    self.query_server.start()
                self.query_error = None
            except EmbedderError as error:
                self.query_error = str(error)

        if not self.query_server.running():
            threading.Thread(target=warm, name="prewarm", daemon=True).start()
        return {"ok": True}

    # ── search ──────────────────────────────────────────────────────────────
    def _superseded(self, session: str | None, sequence: int) -> bool:
        if not session:
            return False
        with self.sessions_lock:
            return self.sessions.get(session, 0) > sequence

    def search(self, body: dict) -> dict:
        self.last_search = time.monotonic()
        raw = str(body.get("query", ""))
        session = body.get("session")
        sequence = int(body.get("seq", 0))
        if session:
            with self.sessions_lock:
                if len(self.sessions) > 64:
                    self.sessions.clear()
                self.sessions[session] = max(self.sessions.get(session, 0), sequence)
        query = parse_query(raw, body.get("kinds"))
        query.prefix_last = bool(body.get("typing", True)) and query.prefix_last
        state = self.indexer.snapshot()
        semantic = {"ok": True, "used": False, "error": None}
        vector = None
        if query.text and body.get("semantic", True):
            try:
                vector = self._query_vector(query.text, query.code)
                semantic["used"] = True
                self.query_error = None
            except EmbedderError as error:
                # Never pass keyword matches off as meaning: say that the model is not answering.
                self.query_error = str(error)
                semantic.update(ok=False, error=str(error))
        if self._superseded(session, sequence):
            return {"superseded": True}
        if not query.text and not query.phrases:
            result = {"hits": [], "terms": [], "took_ms": 0.0}
        else:
            result = self.searcher.search(query, vector, limit=max(1, min(int(body.get("limit", 30)), 100)),
                                          indexing=state["phase"] != "idle")
        result["semantic"] = semantic
        result["collection"] = query.collection
        result["index"] = {"phase": state["phase"], "total": state["total"], "done": state["done"],
                           "error": state["error"]}
        return result

    # ── indexing ────────────────────────────────────────────────────────────
    def start_index(self, retry_failed: bool = False) -> dict:
        with self.job_lock:
            if self.job is not None and self.job.is_alive():
                # Never two jobs at once: remember that another pass is wanted.
                self.again = {"retry_failed": retry_failed or bool(self.again and self.again["retry_failed"])}
                return {"started": False, "queued": True}
            self.job = threading.Thread(target=self._run_job, args=(retry_failed,), name="indexer", daemon=True)
            self.job.start()
            return {"started": True, "queued": False}

    def _run_job(self, retry_failed: bool) -> None:
        while True:
            self.indexer.run(retry_failed)
            with self.job_lock:
                again, self.again = self.again, None
                if again is None or self.closing.is_set() or self.indexer.state["error"]:
                    self.job = None
                    return
            retry_failed = again["retry_failed"]

    def stop_index(self) -> dict:
        with self.job_lock:
            self.again = None
        self.indexer.stop()
        return {"ok": True}

    def status(self) -> dict:
        counts = self.store.counts()
        state = self.indexer.snapshot()
        return {
            "index": state,
            "collections": counts["collections"],
            "vectors": counts["vectors"],
            "roots": self.config.roots,
            "code_roots": self.config.code_roots,
            "model": {"id": self.config.model_id, "device": self.config.device,
                      "query_encoder": "ready" if self.query_server.running() else "stopped",
                      "index_encoder": "ready" if self.index_server.running() else "stopped",
                      "query_error": self.query_error},
            "memory": {"vectors_loaded": self.searcher.loaded_vectors()},
            "state_dir": self.config.state_dir,
        }

    # ── previews ────────────────────────────────────────────────────────────
    def preview(self, body: dict) -> dict:
        """A picture of what a hit points at: a PDF page, a video frame, or the image itself."""
        path = str(body.get("path", ""))
        with self.store.read() as db:
            row = db.execute("SELECT kind, mtime_ns FROM files WHERE path = ?", (path,)).fetchone()
        if row is None:
            return {"image": None, "error": "not in the index"}   # the socket never reads files outside it
        kind, mtime_ns = row
        loc = body.get("loc")
        if kind == IMAGE and path.lower().endswith(DIRECT_IMAGES):
            return {"image": path}
        if kind not in (IMAGE, PDF, VIDEO):
            return {"image": None}
        key = hashlib.sha256(f"{path}\0{mtime_ns}\0{loc}".encode()).hexdigest()[:24]
        target = os.path.join(self.previews, f"{key}.png")
        if not os.path.exists(target):
            try:
                if kind == PDF:
                    image = media.render_pdf_page(path, max(1, int(loc or 1)), 1100)
                elif kind == VIDEO:
                    image = media.render_video_frame(path, float(loc or 0))
                else:
                    image = media.open_image(path)
                    image.thumbnail((1400, 1400))
                temporary = f"{target}.{threading.get_ident()}.tmp"
                image.save(temporary, "PNG", compress_level=3)
                os.replace(temporary, target)
            except (ExtractError, OSError, ValueError) as error:
                return {"image": None, "error": str(error)}
            self._prune_previews()
        return {"image": target}

    def _prune_previews(self) -> None:
        try:
            entries = sorted((entry.stat().st_mtime, entry.path) for entry in os.scandir(self.previews)
                             if entry.name.endswith(".png"))
        except OSError:
            return
        for _, path in entries[:-PREVIEW_FILES]:
            try:
                os.unlink(path)
            except OSError:
                pass

    def close(self) -> None:
        self.closing.set()
        self.stop_index()
        job = self.job
        if job is not None:
            job.join(timeout=20)
        self.query_server.stop()
        self.index_server.stop()
        self.store.close()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    daemon: Daemon

    def log_message(self, *arguments) -> None:   # the journal does not need a line per keystroke
        pass

    def address_string(self) -> str:
        return "unix"

    def _send(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1 << 20:
            raise ValueError("request too large")
        body = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(body, dict):
            raise ValueError("request must be a JSON object")
        return body

    def _route(self, method: str) -> None:
        daemon = self.daemon
        try:
            body = self._body() if method == "POST" else {}
            route = (method, self.path.split("?", 1)[0])
            if route == ("GET", "/status"):
                reply = daemon.status()
            elif route == ("GET", "/failures"):
                reply = {"failures": daemon.store.failures()}
            elif route == ("POST", "/search"):
                reply = daemon.search(body)
            elif route == ("POST", "/prewarm"):
                reply = daemon.prewarm()
            elif route == ("POST", "/index"):
                reply = daemon.start_index(bool(body.get("retry_failed")))
            elif route == ("POST", "/index/stop"):
                reply = daemon.stop_index()
            elif route == ("POST", "/preview"):
                reply = daemon.preview(body)
            else:
                self._send(404, {"error": f"no such route: {method} {self.path}"})
                return
            self._send(200, reply)
        except (ValueError, KeyError, TypeError) as error:
            self._send(400, {"error": f"bad request: {error}"})
        except BrokenPipeError:
            pass
        except Exception as error:   # report, never take the service down for one request
            try:
                self._send(500, {"error": f"{type(error).__name__}: {error}"})
            except OSError:
                pass

    def do_GET(self) -> None:
        self._route("GET")

    def do_POST(self) -> None:
        self._route("POST")


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32


def serve(config: Config) -> int:
    daemon = Daemon(config)
    path = os.path.join(config.runtime_dir, SOCKET_NAME)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    previous = os.umask(0o077)   # only this user may connect
    try:
        server = _Server(path, type("Handler", (_Handler,), {"daemon": daemon}))
    finally:
        os.umask(previous)

    def shutdown(*_arguments) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(f"semsearch: listening on {path}; index in {config.state_dir}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    finally:
        daemon.close()
        server.server_close()
        try:
            os.unlink(path)
        except OSError:
            pass
    return 0
