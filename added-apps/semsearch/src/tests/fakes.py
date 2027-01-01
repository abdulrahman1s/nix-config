"""A stand-in for the model: deterministic vectors, so the pipeline can be tested without weights or a GPU."""

from __future__ import annotations

import hashlib
import json

import numpy as np

from semsearch.embedder import DIMENSIONS

TOPICS = ("bread", "tokyo", "invoice", "circle", "retry")


def vector_for(text: str) -> np.ndarray:
    """Texts sharing a topic word point the same way; everything else is spread by hash."""
    vector = np.zeros(DIMENSIONS, dtype=np.float32)
    lower = text.lower()
    for index, topic in enumerate(TOPICS):
        if topic in lower:
            vector[index] = 1.0
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "little")
    vector += np.random.default_rng(seed).normal(0, 0.05, DIMENSIONS).astype(np.float32)
    return vector / np.linalg.norm(vector)


class FakeServer:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.inputs: list = []
        self.fail: Exception | None = None

    def running(self) -> bool:
        return self.started > self.stopped

    def start(self) -> None:
        if self.fail:
            raise self.fail
        self.started += 1

    def stop(self) -> None:
        if self.running():
            self.stopped += 1

    def embed(self, inputs: list, timeout: float = 0) -> np.ndarray:
        if self.fail:
            raise self.fail
        self.inputs += inputs
        return np.stack([vector_for(item if isinstance(item, str) else json.dumps(item)[:200]) for item in inputs])
