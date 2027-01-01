"""Settings: a JSON file written by the system configuration, plus where state lives."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

SOCKET_NAME = "daemon.sock"


def _expand(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def runtime_dir() -> str:
    # systemd sets RUNTIME_DIRECTORY for the service; clients derive the same path.
    return os.environ.get("RUNTIME_DIRECTORY") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "semsearch")


def socket_path() -> str:
    return os.path.join(runtime_dir(), SOCKET_NAME)


@dataclass
class Config:
    model: str
    mmproj: str
    model_id: str
    llama_server: str = "llama-server"
    roots: list[str] = field(default_factory=list)        # documents, pictures, recordings, videos
    code_roots: list[str] = field(default_factory=list)   # source code, searched with "code:"
    device: str = "gpu"                                    # "gpu" or "cpu", for indexing
    index_workers: int = 4
    cpu_threads: int = 4
    query_idle_seconds: float = 300.0
    start_timeout: float = 180.0
    git: str = "git"
    state_dir: str = ""
    cache_dir: str = ""
    runtime_dir: str = ""

    @classmethod
    def load(cls, path: str) -> "Config":
        with open(path, encoding="utf-8") as source:
            raw = json.load(source)
        unknown = set(raw) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"unknown settings in {path}: {', '.join(sorted(unknown))}")
        config = cls(**raw)
        config.roots = [_expand(root) for root in config.roots]
        config.code_roots = [_expand(root) for root in config.code_roots]
        if config.device not in ("gpu", "cpu"):
            raise ValueError(f"device must be \"gpu\" or \"cpu\", not {config.device!r}")
        home = os.path.expanduser("~")
        config.state_dir = _expand(config.state_dir or os.environ.get("STATE_DIRECTORY") or os.path.join(
            os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local/state"), "semsearch"))
        config.cache_dir = _expand(config.cache_dir or os.environ.get("CACHE_DIRECTORY") or os.path.join(
            os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache"), "semsearch"))
        config.runtime_dir = _expand(config.runtime_dir or runtime_dir())
        return config
