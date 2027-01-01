"""End-to-end check with the real model: builds fixtures, runs a private daemon on them, asserts retrieval.

    semsearch selftest [--config <settings.json>] [--device cpu] [--keep]

Only the model, mmproj and llama-server paths are taken from the settings file; the daemon it starts
has its own folders under a temporary directory and its own socket, so the real index is not touched.
Exit status 0 means every check passed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import fixtures
from .__main__ import call

results: list[tuple[bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    results.append((bool(passed), name))
    print(f"{'PASS' if passed else 'FAIL'}  {name}{'' if passed or not detail else ' — ' + detail}", flush=True)


def search(query: str, **options) -> dict:
    return call("POST", "/search", {"query": query, "typing": False, "limit": 5, **options})


def top(query: str, **options) -> dict | None:
    hits = search(query, **options)["hits"]
    return hits[0] if hits else None


def expect(name: str, query: str, suffix: str, segment: str | None = None, loc=None, line: int | None = None,
           **options) -> None:
    hit = top(query, **options)
    got = "nothing" if hit is None else f"{hit['path']} {hit['segment']} loc={hit['loc']} line={hit['line']}"
    passed = hit is not None and hit["path"].endswith(suffix)
    if passed and segment:
        passed = hit["segment"] == segment
    if passed and loc is not None:
        low, high = loc if isinstance(loc, tuple) else (loc, loc)
        passed = hit["loc"] is not None and low <= hit["loc"] <= high
    if passed and line is not None:
        passed = hit["line"] == line
    check(f"{name}: {query!r}", passed, f"got {got}")


def index_pass(**options) -> dict:
    call("POST", "/index", options)
    time.sleep(0.3)
    while True:
        status = call("GET", "/status")
        if status["index"]["phase"] == "idle":
            return status
        time.sleep(0.3)


def main(config: str, device: str | None = None, keep: bool = False) -> int:
    results.clear()
    with open(config) as source:
        system = json.load(source)

    work = tempfile.mkdtemp(prefix="semsearch-selftest-")
    # A short path for the socket; inside the service's sandbox only its own runtime directory is writable.
    parents = [os.environ.get("RUNTIME_DIRECTORY"), os.environ.get("XDG_RUNTIME_DIR"), "/tmp"]
    runtime = tempfile.mkdtemp(prefix="sst-", dir=next(p for p in parents if p and os.access(p, os.W_OK)))
    os.environ["RUNTIME_DIRECTORY"] = runtime
    folder = os.path.join(work, "fx")
    fixtures.build(folder)
    docs, projects = os.path.join(folder, "docs"), os.path.join(folder, "projects")
    speech = os.path.exists(os.path.join(docs, "audio", "rec-004.wav"))
    settings = {key: system[key] for key in ("model", "mmproj", "model_id", "llama_server")}
    settings.update(roots=[docs], code_roots=[projects], state_dir=os.path.join(work, "state"),
                    cache_dir=os.path.join(work, "cache"), runtime_dir=runtime, query_idle_seconds=12,
                    device=device or system.get("device", "gpu"))
    config_path = os.path.join(work, "config.json")
    with open(config_path, "w") as out:
        json.dump(settings, out)
    log = open(os.path.join(work, "daemon.log"), "w")
    # The installed program when there is one (its wrapper carries the tools' PATH), else this interpreter.
    program = [sys.argv[0]] if os.path.basename(sys.argv[0]) != "__main__.py" and os.access(sys.argv[0], os.X_OK) \
        else [sys.executable, "-m", "semsearch"]
    daemon = subprocess.Popen([*program, "daemon", "--config", config_path], stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            if os.path.exists(os.path.join(runtime, "daemon.sock")):
                break
            time.sleep(0.1)

        print(f"── first pass ({settings['device']}) ──")
        started = time.time()
        status = index_pass()
        took = time.time() - started
        collections = status["collections"]
        check("indexing finished without an error", status["index"]["error"] is None, str(status["index"]["error"]))
        check("no file failed", sum(entry["failed"] for entry in collections.values()) == 0,
              json.dumps(call("GET", "/failures")["failures"])[:400])
        kinds = collections.get("docs", {}).get("kinds", {})
        check("every modality is in the index",
              all(kinds.get(kind, {}).get("indexed", 0) > 0 for kind in ("document", "pdf", "image", "audio", "video"))
              and collections.get("code", {}).get("indexed", 0) > 0, json.dumps(kinds))
        print(f"      {status['vectors']} vectors in {took:.1f} s")

        print("── meaning, across modalities ──")
        expect("text → photo", "a red circle on a white background", "IMG_2042.jpg", "image", kinds=["image"])
        expect("text → photo", "sunny landscape with green hills and a tree", "IMG_2041.jpg", "image", kinds=["image"])
        expect("text → chart", "bar chart of monthly sales", "figure-3.png", "image")
        expect("text → screenshot", "payment failed error dialog", "Screenshot from 2026-05-02.png", "image")
        expect("text → scanned PDF page", "restaurant receipt for dinner", "dinner-scan.pdf", "page_image", 1)
        expect("text → video frame", "a red circle", "clip-0007.mp4", "frame", (0, 7.9), kinds=["video"])
        expect("text → video frame", "landscape with hills and a sun", "clip-0007.mp4", "frame", (8, 16), kinds=["video"])
        expect("text → sound", "a steady high pitched beep tone", "rec-001.wav", "audio")
        expect("text → sound", "static hiss white noise", "rec-002.flac", "audio")
        if speech:
            expect("text → speech", "someone talking about a budget meeting on Friday", "rec-004.wav", "audio",
                   kinds=["audio"])
            expect("text → speech, first part", "growing tomatoes on a balcony", "long-voice.wav", "audio", (0, 30))
            expect("text → speech, later part", "lemon chicken with roasted potatoes", "long-voice.wav", "audio", (25, 400))
            expect("text → video soundtrack", "budget meeting moved to Friday", "clip-0007.mp4", "audio", kinds=["video"])
        else:
            print("SKIP  speech checks (espeak-ng is not installed)")

        print("── documents and their places ──")
        expect("text file", "how do I bake bread", "sourdough.txt")
        expect("markdown", "trip to see the Great Buddha", "tokyo-trip.md")
        expect("html", "wifi guest network name", "router.html")
        expect("rtf", "parking permit renewal", "memo.rtf")
        expect("csv", "how often to water basil", "plants.csv")
        expect("PDF page 2", "battery coverage months", "invoice-INV-2026-0187.pdf", "page", 2)
        expect("PDF page 3", "return policy refund warehouse", "invoice-INV-2026-0187.pdf", "page", 3)
        expect("docx", "onboarding mentor for new engineers", "onboarding.docx")
        expect("pptx slide", "encrypted sync", "roadmap.pptx", "slide", 2)
        expect("xlsx sheet", "conference tickets", "budget.xlsx", "sheet", 1)
        expect("odt", "security deposit", "lease.odt")
        expect("ods sheet", "oscilloscope probes shelf", "inventory.ods", "sheet", 1)
        expect("odp slide", "Jupiter moons binoculars", "astronomy.odp", "slide", 2)
        expect("epub", "fog bell during the storm", "lighthouse.epub")
        expect("PDF inside a project folder", "calibration button", "manual.pdf", "page", 1)

        print("── exact words ──")
        expect("an ID as written", "INV-2026-0187", "invoice-INV-2026-0187.pdf", "page", 1)
        expect("quoted phrase", '"thirty-six months"', "invoice-INV-2026-0187.pdf", "page", 2)
        check("a phrase that is nowhere finds nothing", top('"thirty-seven months"') is None)
        check("type filter excludes other kinds", top("tokyo ext:pdf") is None)
        expect("type filter", "tokyo ext:md", "tokyo-trip.md")
        hit = top("INV-2026-0187", semantic=False)
        check("keyword-only search says it used no meaning",
              hit is not None and not hit["semantic"] and not search("INV-2026-0187", semantic=False)["semantic"]["used"])

        print("── code ──")
        expect("by what it does", "code: retry a failed call with exponential backoff", "retry.py", "lines", line=5)
        expect("by name, at its definition", "code: circle_area", "geometry.rs", "lines", line=2)
        expect("by name, at its definition", "code: parse_duration", "retry.py", "lines", line=16)
        expect("by what it does", "code: check whether a point is inside a rectangle", "geometry.rs", "lines")
        check("code stays out of ordinary searches",
              all(hit["kind"] != "code" for hit in search("retry_with_backoff")["hits"]))

        print("── what must never be indexed ──")
        leaked = [word for word in ("never-indexed", "NEVER_INDEXED_GITIGNORED", "code: never-indexed",
                                    "code: NEVER_INDEXED_GITIGNORED")
                  if any(hit["keyword"] > 0 for hit in search(word, semantic=False)["hits"])]
        check("secrets, hidden folders, dependencies, caches, ignored and generated files", not leaked, str(leaked))
        check("the 48 px icon was left out", kinds.get("image", {}).get("files") == 4, json.dumps(kinds.get("image")))

        print("── previews ──")
        preview = call("POST", "/preview", {"path": os.path.join(docs, "finance/invoice-INV-2026-0187.pdf"), "loc": 2})
        check("PDF page preview", bool(preview.get("image")) and os.path.getsize(preview["image"]) > 1000, str(preview))
        preview = call("POST", "/preview", {"path": os.path.join(docs, "video/clip-0007.mp4"), "loc": 9})
        check("video frame preview", bool(preview.get("image")) and os.path.getsize(preview["image"]) > 1000, str(preview))
        preview = call("POST", "/preview", {"path": "/etc/passwd"})
        check("previews refuse files outside the index", preview.get("image") is None)

        print("── changes ──")
        vectors_before = call("GET", "/status")["vectors"]
        with open(os.path.join(docs, "notes/dentist.txt"), "w") as out:
            out.write("Dentist appointment\n\nThe dental cleaning is booked for the ninth of June with Doctor Okafor.\n")
        with open(os.path.join(docs, "notes/tokyo-trip.md"), "w") as out:
            out.write("# Itinerary\n\nPlans changed: we now fly to Osaka Kansai instead and visit Nara to feed the deer.\n")
        os.remove(os.path.join(docs, "notes/sourdough.txt"))
        os.makedirs(os.path.join(docs, "archive"))
        os.rename(os.path.join(docs, "pictures/IMG_2042.jpg"), os.path.join(docs, "archive/renamed-photo.jpg"))
        scan = index_pass()["index"]["last_scan"]
        check("scan saw 1 new, 1 changed, 1 moved, 1 deleted",
              (scan["added"], scan["changed"], scan["moved"], scan["removed"]) == (1, 1, 1, 1), json.dumps(scan))
        expect("new file", "dental cleaning appointment", "dentist.txt")
        expect("changed file, new content", "feeding deer in Nara", "tokyo-trip.md")
        check("changed file, old content is gone", search("Kamakura Buddha", semantic=False)["hits"] == [])
        check("deleted file is gone", all(not hit["path"].endswith("sourdough.txt")
                                          for hit in search("how do I bake sourdough bread")["hits"]))
        expect("moved file keeps its vector", "a red circle on a white background", "archive/renamed-photo.jpg", "image",
               kinds=["image"])
        check("the move embedded nothing again", call("GET", "/status")["vectors"] == vectors_before + 1 - 1,
              f"{vectors_before} → {call('GET', '/status')['vectors']}")

        print("── failures ──")
        with open(os.path.join(docs, "finance/truncated.pdf"), "wb") as out:
            out.write(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog")
        with open(os.path.join(docs, "pictures/broken.jpg"), "wb") as out:
            out.write(b"not really a jpeg" + os.urandom(5000))
        with open(os.path.join(docs, "audio/broken.mp3"), "wb") as out:
            out.write(os.urandom(20000))
        with open(os.path.join(docs, "office/broken.docx"), "wb") as out:
            out.write(b"PK\x03\x04 not a zip" + os.urandom(3000))
        status = index_pass()
        failures = {os.path.basename(item["path"]): item["error"] for item in call("GET", "/failures")["failures"]}
        check("four damaged files are reported, each with a reason",
              set(failures) == {"truncated.pdf", "broken.jpg", "broken.mp3", "broken.docx"} and all(failures.values()),
              json.dumps(failures)[:500])
        check("the rest of the index is unaffected", status["index"]["error"] is None
              and top("bar chart of monthly sales") is not None)
        for name in ("finance/truncated.pdf", "pictures/broken.jpg", "audio/broken.mp3", "office/broken.docx"):
            os.remove(os.path.join(docs, name))

        print("── a folder that is temporarily not there ──")
        files_before = index_pass()["collections"]["docs"]["files"]
        os.rename(docs, docs + ".away")
        status = index_pass()
        check("its index is kept", status["collections"]["docs"]["files"] == files_before
              and status["index"]["last_scan"]["unavailable"] == [docs], json.dumps(status["index"]["last_scan"]))
        hit = top("bar chart of monthly sales")
        check("its results say the file is not available", hit is not None and hit["available"] is False)
        os.rename(docs + ".away", docs)
        check("and it is back afterwards", index_pass()["index"]["last_scan"]["unavailable"] == []
              and top("bar chart of monthly sales")["available"] is True)

        print("── stale requests and overlapping jobs ──")
        search("bar chart", session="selftest", seq=7)
        check("an older request arriving late is dropped", search("bar", session="selftest", seq=6).get("superseded") is True)
        check("a newer one is answered", "hits" in search("bar chart of sales", session="selftest", seq=8))
        answers: dict[int, dict] = {}

        def ask(sequence: int, query: str, delay: float) -> None:
            time.sleep(delay)
            answers[sequence] = search(query, session="selftest-2", seq=sequence)

        threads = [threading.Thread(target=ask, args=(1, "an uncached question about lighthouse keepers", 0)),
                   threading.Thread(target=ask, args=(2, "fog bell", 0.003))]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        check("of two concurrent requests only the newer is answered",
              answers[1].get("superseded") is True and "hits" in answers[2], json.dumps(answers)[:300])
        os.utime(os.path.join(docs, "video/clip-0007.mp4"))
        replies = [call("POST", "/index", {}) for _ in range(3)]
        check("a second indexing job is queued, never run alongside",
              replies[0]["started"] and all(reply["queued"] and not reply["started"] for reply in replies[1:]),
              json.dumps(replies))
        index_pass()

        print("── memory ──")
        search("a question nobody has asked before, about tide tables")   # not in the query cache
        model = call("GET", "/status")
        check("query encoder runs for a search; the index encoder is stopped after a pass",
              model["model"]["query_encoder"] == "ready" and model["model"]["index_encoder"] == "stopped")
        time.sleep(settings["query_idle_seconds"] + 18)
        model = call("GET", "/status")
        check("idle: query encoder stopped and vectors released",
              model["model"]["query_encoder"] == "stopped" and model["memory"]["vectors_loaded"] == 0, json.dumps(model["model"]))
        expect("and the next search brings them back", "bar chart of monthly sales", "figure-3.png")
    finally:
        daemon.terminate()
        try:
            daemon.wait(timeout=30)
        except subprocess.TimeoutExpired:
            daemon.kill()
        log.close()
        shutil.rmtree(runtime, ignore_errors=True)
        if keep:
            print(f"kept {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)

    failed = [name for passed, name in results if not passed]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (f"; FAILED: {failed}" if failed else ""))
    return 1 if failed else 0
