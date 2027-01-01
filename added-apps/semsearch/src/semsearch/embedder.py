"""EmbeddingGemma 2 through llama.cpp's `llama-server`, as a child process.

The model never loads into this process: a server is started when vectors are
needed and stopped when they are not, which returns all of its memory. Two
roles exist. The query encoder is text-only and runs on the CPU, where it
starts in about a second and holds no VRAM. The index encoder also loads the
vision and audio encoders and uses the GPU.

The server listens on a unix socket in the runtime directory; nothing here
opens a network port.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import subprocess
import threading
import time

import numpy as np

DIMENSIONS = 768
# One input must fit one slot: the model card's 2,048-token cut for a single input.
SLOT_TOKENS = 2048


class EmbedderError(Exception):
    """The model could not be started or did not answer; the message is shown to the user."""


def query_prompt(text: str, code: bool = False) -> str:
    return f"task: {'code retrieval' if code else 'search result'} | query: {text}"


def document_prompt(title: str | None, text: str) -> str:
    return f"title: {title.strip() if title and title.strip() else 'none'} | text: {text}"


def image_input(png: bytes) -> dict:
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return {"content": [{"type": "image_url", "image_url": {"url": url}}]}


def audio_input(wav: bytes) -> dict:
    data = base64.b64encode(wav).decode("ascii")
    return {"content": [{"type": "input_audio", "input_audio": {"data": data, "format": "wav"}}]}


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class LlamaServer:
    """One llama-server process for one role ("query" or "index")."""

    def __init__(self, config, role: str) -> None:
        self.config = config
        self.role = role
        self.multimodal = role == "index"
        # Relative to the runtime directory: unix socket paths are limited to 107 bytes.
        self.socket_name = f"llama-{role}.sock"
        self.log_path = os.path.join(config.state_dir, f"llama-{role}.log")
        self.process: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self.last_used = 0.0
        self.started_at = 0.0
        self.load_seconds: float | None = None

    @property
    def socket_path(self) -> str:
        return os.path.join(self.config.runtime_dir, self.socket_name)

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def _command(self) -> list[str]:
        config = self.config
        command = [config.llama_server, "--embedding", "--model", config.model, "--host", self.socket_name,
                   "--no-webui", "--offline", "--log-verbosity", "2"]
        if self.multimodal:
            slots = max(1, config.index_workers)
            command += ["--mmproj", config.mmproj, "--parallel", str(slots),
                        "--ctx-size", str(SLOT_TOKENS * slots), "--batch-size", str(SLOT_TOKENS),
                        "--ubatch-size", str(SLOT_TOKENS),
                        # Images arrive at their final size (media.fit_image); never let the server rescale them.
                        "--image-min-tokens", "1", "--image-max-tokens", "1024"]
        else:
            command += ["--no-mmproj", "--parallel", "1", "--ctx-size", "512", "--batch-size", "512",
                        "--ubatch-size", "512"]
        if self.multimodal and config.device == "gpu":
            command += ["--gpu-layers", "999"]
        else:
            command += ["--gpu-layers", "0", "--device", "none", "--threads", str(config.cpu_threads)]
            if self.multimodal:
                command += ["--no-mmproj-offload"]
        return command

    def start(self) -> None:
        with self.lock:
            if self.running():
                return
            self.stop()
            for path in (self.config.model, *([self.config.mmproj] if self.multimodal else [])):
                if not os.path.isfile(path):
                    raise EmbedderError(f"model file is missing: {path}")
            try:
                os.unlink(self.socket_path)
            except FileNotFoundError:
                pass
            started = time.monotonic()
            environment = {**os.environ, "DISABLE_MANGOHUD": "1", "MANGOHUD": "0"}
            with open(self.log_path, "wb") as log:
                try:
                    self.process = subprocess.Popen(self._command(), cwd=self.config.runtime_dir, stdout=log,
                                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                                    env=environment)
                except OSError as error:
                    raise EmbedderError(f"cannot start llama-server: {error}") from None
            deadline = started + self.config.start_timeout
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    code = self.process.returncode
                    self.process = None
                    raise EmbedderError(f"llama-server exited with status {code} while loading the model"
                                        f"{self._log_tail()}")
                try:
                    status, _ = self._request("GET", "/health", None, timeout=2)
                    if status == 200:
                        self.load_seconds = time.monotonic() - started
                        self.started_at = self.last_used = time.monotonic()
                        return
                except OSError:
                    pass
                time.sleep(0.1)
            self.stop()
            raise EmbedderError(f"llama-server was not ready after {int(self.config.start_timeout)} s"
                                f"{self._log_tail()}")

    def stop(self) -> None:
        with self.lock:
            process, self.process = self.process, None
            if process is None:
                return
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass

    def _log_tail(self) -> str:
        try:
            with open(self.log_path, "rb") as log:
                lines = [line for line in log.read()[-4000:].decode("utf-8", "replace").splitlines() if line.strip()]
        except OSError:
            return ""
        return ": " + " / ".join(line[-200:] for line in lines[-3:]) if lines else ""

    def _request(self, method: str, path: str, body: dict | None, timeout: float) -> tuple[int, bytes]:
        connection = _UnixConnection(self.socket_path, timeout)
        try:
            payload = json.dumps(body).encode() if body is not None else None
            connection.request(method, path, payload, {"Content-Type": "application/json"} if payload else {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def embed(self, inputs: list, timeout: float = 600) -> np.ndarray:
        """Unit-length vectors for `inputs` (prompted strings, or image/audio parts), one row each."""
        if not inputs:
            return np.zeros((0, DIMENSIONS), dtype=np.float32)
        self.start()
        self.last_used = time.monotonic()
        try:
            status, raw = self._request("POST", "/v1/embeddings", {"input": inputs, "encoding_format": "float"},
                                        timeout)
        except OSError as error:
            if not self.running():
                self.process = None
                raise EmbedderError(f"llama-server stopped unexpectedly{self._log_tail()}") from None
            raise EmbedderError(f"llama-server did not answer: {error}") from None
        finally:
            self.last_used = time.monotonic()
        if status != 200:
            try:
                message = json.loads(raw).get("error", {}).get("message", "")
            except (ValueError, AttributeError):
                message = raw[:200].decode("utf-8", "replace")
            raise InputRejected(message or f"HTTP {status}", status)
        try:
            rows = sorted(json.loads(raw)["data"], key=lambda row: row["index"])
            vectors = np.asarray([row["embedding"] for row in rows], dtype=np.float32)
        except (ValueError, KeyError, TypeError):
            raise EmbedderError("llama-server returned an unreadable answer") from None
        if vectors.shape != (len(inputs), DIMENSIONS) or not np.isfinite(vectors).all():
            raise EmbedderError(f"llama-server returned vectors of shape {vectors.shape}, or values that are not numbers")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if (norms < 1e-6).any():
            raise EmbedderError("llama-server returned an empty vector")
        return vectors / norms


class InputRejected(EmbedderError):
    """The server refused this input (too long, undecodable media); other inputs may still work."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def embed_texts(server: LlamaServer, prompts: list[str], batch: int = 32) -> np.ndarray:
    """Embeds prompts in batches. A prompt the server finds too long is cut in half until it fits."""
    out = np.zeros((len(prompts), DIMENSIONS), dtype=np.float32)
    for start in range(0, len(prompts), batch):
        group = prompts[start:start + batch]
        try:
            out[start:start + len(group)] = server.embed(group)
            continue
        except InputRejected:
            pass
        for offset, prompt in enumerate(group):
            while True:
                try:
                    out[start + offset] = server.embed([prompt])[0]
                    break
                except InputRejected:
                    if len(prompt) < 200:
                        raise
                    prompt = prompt[:len(prompt) // 2]
    return out
