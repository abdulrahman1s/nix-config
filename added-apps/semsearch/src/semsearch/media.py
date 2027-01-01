"""Pictures, sound and video prepared for the embedding model.

Images are resized here exactly as the model's reference image processor does
it, so llama.cpp receives them at their final size. Sound is cut into 30 s
windows (the model ignores anything past 30 s of one input), and video becomes
sampled frames plus the same windows of its soundtrack.
"""

from __future__ import annotations

import io
import json
import math
import os
import subprocess
import tempfile
import threading
import wave
from dataclasses import dataclass
from typing import Iterator

import numpy as np
from PIL import Image, ImageOps

from .extract import ExtractError, run_tool

try:   # HEIC/HEIF photos (phones)
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:   # pragma: no cover - optional
    pillow_heif = None

# Vision soft tokens per input: more tokens keep small text readable.
PHOTO_TOKENS = 140
SCREENSHOT_TOKENS = 280
PAGE_TOKENS = 280
FRAME_TOKENS = 70

SAMPLE_RATE = 16_000
AUDIO_WINDOW = 30.0
AUDIO_HOP = 25.0
MAX_AUDIO_WINDOWS = 480        # per file; longer recordings are sampled more sparsely
SILENCE_RMS = 60.0             # int16 samples; below this a window holds nothing to hear
FRAME_INTERVAL = 3.0
MAX_FRAMES = 600               # per file; longer videos are sampled more sparsely
KEYFRAMES_ONLY_AFTER = 1200.0  # seconds: decode only keyframes of long videos
MIN_IMAGE_SIDE = 128

Image.MAX_IMAGE_PIXELS = 250_000_000


def image_target(height: int, width: int, tokens: int) -> tuple[int, int] | None:
    """The (height, width) Gemma's image processor gives an image for a token budget.

    Each soft token covers 3 x 3 patches of 16 px; the image is scaled to fill
    the budget, keeping its aspect ratio, each side a multiple of 48 px.
    """
    if height <= 0 or width <= 0:
        return None
    side = 48
    max_patches = tokens * 9
    factor = math.sqrt(max_patches * 256 / (height * width))
    target_height = int(factor * height / side) * side
    target_width = int(factor * width / side) * side
    if target_height == 0 and target_width == 0:
        return None
    longest = tokens * side
    if target_height == 0:
        target_height, target_width = side, min(width // height * side, longest)
    elif target_width == 0:
        target_width, target_height = side, min(height // width * side, longest)
    return target_height, target_width


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    return out.getvalue()


def _rgb(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def open_image(path: str) -> Image.Image:
    try:
        image = Image.open(path)
        image.draft("RGB", (2048, 2048))   # decode big JPEGs at reduced size
        image = ImageOps.exif_transpose(image)
        return _rgb(image)
    except Exception as error:
        raise ExtractError(f"cannot read image: {str(error)[:200]}") from None


def fit_image(image: Image.Image, tokens: int) -> bytes:
    target = image_target(image.height, image.width, tokens)
    if target is None:
        raise ExtractError("image is too thin to embed")
    return _png(image.resize((target[1], target[0]), Image.Resampling.BICUBIC))


def is_screenshot(path: str) -> bool:
    lower = path.lower()
    if any(word in lower for word in ("screenshot", "screen shot", "screen_shot", "screencast", "screen-")):
        return True
    return lower.endswith(".png")


# ── ffmpeg ──────────────────────────────────────────────────────────────────

@dataclass
class Probe:
    duration: float
    has_audio: bool
    has_video: bool
    width: int
    height: int
    tags: dict


def probe(path: str) -> Probe:
    raw = run_tool(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                   timeout=120)
    try:
        data = json.loads(raw)
    except ValueError:
        raise ExtractError("ffprobe returned no description") from None
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        duration = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    width = height = 0
    if video:
        width, height = int(video.get("width") or 0), int(video.get("height") or 0)
        rotation = 0
        for side in video.get("side_data_list", []):
            rotation = int(float(side.get("rotation", rotation) or 0))
        rotation = rotation or int(float(video.get("tags", {}).get("rotate", 0) or 0))
        if abs(rotation) % 180 == 90:
            width, height = height, width
    tags = {key.lower(): str(value) for key, value in (data.get("format", {}).get("tags") or {}).items()}
    return Probe(duration, audio is not None, video is not None and width > 0 and height > 0, width, height, tags)


class _Stream:
    """An ffmpeg process read from its stdout, killed if it outlives `timeout`."""

    def __init__(self, arguments: list[str], timeout: float) -> None:
        self.errors = tempfile.TemporaryFile()
        try:
            self.process = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", *arguments],
                                            stdout=subprocess.PIPE, stderr=self.errors, stdin=subprocess.DEVNULL)
        except FileNotFoundError:
            raise ExtractError("ffmpeg is not installed") from None
        self.timed_out = False
        self.closed = False
        self.timer = threading.Timer(timeout, self._expire)
        self.timer.daemon = True
        self.timer.start()

    def _expire(self) -> None:
        self.timed_out = True
        self.process.kill()

    def read(self, count: int) -> bytes:
        data = bytearray()
        while len(data) < count:
            piece = self.process.stdout.read(count - len(data))
            if not piece:
                break
            data += piece
        return bytes(data)

    def close(self, check: bool = True) -> None:
        """Ends the process. With `check`, a failed run raises ExtractError with ffmpeg's last words."""
        if self.closed:
            return
        self.closed = True
        if check:
            try:
                code = self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                code = self.process.wait()
        else:
            if self.process.poll() is None:
                self.process.kill()
            code = self.process.wait()
        self.timer.cancel()
        self.process.stdout.close()
        try:
            if self.timed_out:
                raise ExtractError("ffmpeg took too long and was stopped")
            if check and code != 0:
                self.errors.seek(0)
                words = self.errors.read().decode("utf-8", "replace").strip().splitlines()
                raise ExtractError(f"ffmpeg failed: {words[-1][:300] if words else code}")
        finally:
            self.errors.close()


def _wav(samples: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SAMPLE_RATE)
        writer.writeframes(samples)
    return out.getvalue()


def _audible(samples: bytes) -> bool:
    values = np.frombuffer(samples, dtype=np.int16).astype(np.float32)
    return values.size > 0 and float(np.sqrt(np.mean(values * values))) >= SILENCE_RMS


def audio_windows(path: str, duration: float) -> Iterator[tuple[float, float, bytes]]:
    """Overlapping (start, end, WAV) windows of a recording or a video's soundtrack. Silent ones are skipped."""
    hop = max(AUDIO_HOP, duration / MAX_AUDIO_WINDOWS) if duration > 0 else AUDIO_HOP
    window_bytes = int(AUDIO_WINDOW * SAMPLE_RATE) * 2
    hop_bytes = int(hop * SAMPLE_RATE) * 2
    stream = _Stream(["-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                      "-f", "s16le", "-"], timeout=max(900.0, duration))
    offset = 0        # byte position of the buffer's start in the decoded stream
    emitted = 0
    buffer = bytearray()
    finished = False
    try:
        while emitted < MAX_AUDIO_WINDOWS:
            piece = stream.read(1 << 18)
            if not piece:
                break
            buffer += piece
            while len(buffer) >= window_bytes and emitted < MAX_AUDIO_WINDOWS:
                window = bytes(buffer[:window_bytes])
                emitted += 1
                if _audible(window):
                    start = offset / 2 / SAMPLE_RATE
                    yield start, start + AUDIO_WINDOW, _wav(window)
                del buffer[:hop_bytes]
                skip = hop_bytes - window_bytes   # sparse sampling: drop what lies between windows
                while skip > 0:
                    dropped = stream.read(min(skip, 1 << 20))
                    if not dropped:
                        break
                    skip -= len(dropped)
                offset += hop_bytes
        # The tail: a short file as a whole, or what the last window did not cover.
        covered = 0 if offset == 0 else max(window_bytes - hop_bytes, 0)
        if len(buffer) - covered >= SAMPLE_RATE and emitted < MAX_AUDIO_WINDOWS:
            tail = bytes(buffer[:window_bytes])
            emitted += 1
            if _audible(tail):
                start = offset / 2 / SAMPLE_RATE
                yield start, start + len(tail) / 2 / SAMPLE_RATE, _wav(tail)
        finished = True
    finally:
        # A recording damaged part-way keeps the windows before the damage.
        stream.close(check=finished and emitted == 0)


def _average_hash(image: Image.Image) -> int:
    small = np.asarray(image.convert("L").resize((8, 8), Image.Resampling.BOX), dtype=np.float32)
    bits = (small > small.mean()).flatten()
    return int("".join("1" if bit else "0" for bit in bits), 2)


def video_frames(path: str, info: Probe) -> Iterator[tuple[float, bytes]]:
    """(seconds, PNG) for sampled frames of a video, without near-duplicates of the frame before."""
    target = image_target(info.height, info.width, FRAME_TOKENS)
    if target is None:
        return
    height, width = target
    interval = max(FRAME_INTERVAL, info.duration / MAX_FRAMES) if info.duration > 0 else FRAME_INTERVAL
    arguments = []
    if info.duration > KEYFRAMES_ONLY_AFTER:
        arguments += ["-skip_frame", "nokey"]
    arguments += ["-i", path, "-map", "0:v:0", "-an", "-sn", "-dn",
                  "-vf", f"fps=1/{interval:.4f},scale={width}:{height}:flags=bicubic",
                  "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    stream = _Stream(arguments, timeout=max(1800.0, info.duration * 2))
    frame_bytes = width * height * 3
    last_hash = None
    index = 0
    finished = False
    try:
        while index < MAX_FRAMES:
            data = stream.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            moment = index * interval
            index += 1
            if float(np.frombuffer(data, dtype=np.uint8).std()) < 4.0:   # a blank frame (fade, black screen)
                continue
            image = Image.frombuffer("RGB", (width, height), data, "raw", "RGB", 0, 1)
            current = _average_hash(image)
            if last_hash is not None and (current ^ last_hash).bit_count() <= 4:
                continue
            last_hash = current
            yield moment, _png(image)
        finished = True
    finally:
        stream.close(check=finished and index == 0)


# ── Rendering for embedding and previews ────────────────────────────────────

def render_pdf_page(path: str, page: int, pixels: int = 1400) -> Image.Image:
    with tempfile.TemporaryDirectory(prefix="semsearch-page-") as folder:
        prefix = os.path.join(folder, "page")
        run_tool(["pdftoppm", "-f", str(page), "-l", str(page), "-scale-to", str(pixels), "-png", "-singlefile",
                  path, prefix], timeout=120)
        try:
            with Image.open(prefix + ".png") as image:
                return _rgb(image)
        except OSError:
            raise ExtractError(f"page {page} could not be rendered") from None


def render_video_frame(path: str, seconds: float, pixels: int = 960) -> Image.Image:
    raw = run_tool(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(seconds, 0):.3f}", "-i", path, "-map", "0:v:0",
                    "-frames:v", "1", "-vf", f"scale='min({pixels},iw)':-2", "-f", "image2pipe", "-c:v", "png", "-"],
                   timeout=120)
    try:
        return _rgb(Image.open(io.BytesIO(raw)))
    except Exception:
        raise ExtractError("no frame could be read at that moment") from None
