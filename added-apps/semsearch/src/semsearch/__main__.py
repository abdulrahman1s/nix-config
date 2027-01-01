"""`semsearch`: run the daemon, or talk to it from a terminal."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import sys
import time

from .config import Config, socket_path

DEFAULT_CONFIG = "/etc/semsearch/config.json"


class _Connection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def call(method: str, route: str, body: dict | None = None, timeout: float = 120) -> dict:
    connection = _Connection(socket_path(), timeout)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        connection.request(method, route, payload, {"Content-Type": "application/json"} if payload else {})
        response = connection.getresponse()
        reply = json.loads(response.read())
    except (OSError, ValueError) as error:
        raise SystemExit(f"semsearch: the search service is not answering on {socket_path()} ({error}).\n"
                         "Check it with: systemctl --user status semsearch") from None
    finally:
        connection.close()
    if response.status != 200:
        raise SystemExit(f"semsearch: {reply.get('error', response.status)}")
    return reply


def _place(hit: dict) -> str:
    loc = hit.get("loc")
    if hit.get("line"):
        return f":{hit['line']}"
    if loc is None:
        return ""
    if hit["segment"] in ("audio", "frame"):
        return f" @ {int(loc) // 60}:{int(loc) % 60:02d}"
    if hit["segment"] in ("page", "page_image"):
        return f" p.{int(loc)}"
    if hit["segment"] in ("slide", "sheet"):
        return f" {hit['segment']} {int(loc)}"
    return ""


def _print_status(status: dict) -> None:
    index = status["index"]
    print(f"model       {status['model']['id']} ({status['model']['device']} for indexing)")
    print(f"encoders    query: {status['model']['query_encoder']}, index: {status['model']['index_encoder']}")
    if status["model"]["query_error"]:
        print(f"            query encoder error: {status['model']['query_error']}")
    line = index["phase"]
    if index["phase"] == "indexing":
        line += f" {index['done']}/{index['total']}"
        if index.get("eta_seconds") is not None:
            line += f", about {index['eta_seconds'] // 60} min left"
    print(f"indexing    {line}")
    if index["error"]:
        print(f"            error: {index['error']}")
    scan = index.get("last_scan")
    if scan:
        print(f"last scan   +{scan['added']} new, {scan['changed']} changed, {scan['moved']} moved, "
              f"-{scan['removed']} removed, {time.strftime('%Y-%m-%d %H:%M', time.localtime(scan['at']))}")
        for root in scan["unavailable"]:
            print(f"            not available (index kept): {root}")
    for name, entry in sorted(status["collections"].items()):
        kinds = ", ".join(f"{kind} {value['indexed']}/{value['files']}" for kind, value in sorted(entry["kinds"].items()))
        print(f"{name:11s} {entry['indexed']}/{entry['files']} files indexed, {entry['pending']} waiting, "
              f"{entry['failed']} failed ({kinds})")
    print(f"vectors     {status['vectors']} stored, {status['memory']['vectors_loaded']} in memory")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="semsearch", description="Local multimodal semantic file search.")
    commands = parser.add_subparsers(dest="command", required=True)
    daemon = commands.add_parser("daemon", help="run the search service")
    daemon.add_argument("--config", default=os.environ.get("SEMSEARCH_CONFIG", DEFAULT_CONFIG),
                        help=f"settings file (JSON; default {DEFAULT_CONFIG})")
    search = commands.add_parser("search", help="search the index")
    search.add_argument("query", nargs="+")
    search.add_argument("--kind", action="append", default=[], help="document, pdf, image, audio, video or code")
    search.add_argument("-n", "--limit", type=int, default=10)
    search.add_argument("--json", action="store_true")
    status = commands.add_parser("status", help="what is indexed, and what the indexer is doing")
    status.add_argument("--json", action="store_true")
    index = commands.add_parser("index", help="look for new, changed and deleted files now")
    index.add_argument("--retry-failed", action="store_true", help="also try again the files that failed")
    index.add_argument("--wait", action="store_true", help="return when the pass is done")
    commands.add_parser("stop", help="stop the indexing pass that is running")
    failures = commands.add_parser("failures", help="files that could not be read, and why")
    failures.add_argument("--json", action="store_true")
    selftest = commands.add_parser("selftest", help="check retrieval end to end with the real model, on fixtures")
    selftest.add_argument("--config", default=os.environ.get("SEMSEARCH_CONFIG", DEFAULT_CONFIG))
    selftest.add_argument("--device", choices=("gpu", "cpu"), help="override the device used for indexing")
    selftest.add_argument("--keep", action="store_true", help="leave the temporary folder in place")
    options = parser.parse_args(arguments)

    if options.command == "daemon":
        from .daemon import serve
        return serve(Config.load(options.config))
    if options.command == "selftest":
        from .selftest import main as selftest_main
        return selftest_main(options.config, options.device, options.keep)
    if options.command == "search":
        reply = call("POST", "/search", {"query": " ".join(options.query), "kinds": options.kind,
                                          "limit": options.limit, "typing": False})
        if options.json:
            print(json.dumps(reply, ensure_ascii=False, indent=2))
            return 0
        if not reply["semantic"]["ok"]:
            print(f"! semantic search is unavailable, keyword matches only: {reply['semantic']['error']}",
                  file=sys.stderr)
        for hit in reply["hits"]:
            how = "+".join(part for part, on in (("meaning", hit["semantic"]), ("words", hit["keyword"] > 0)) if on)
            print(f"{hit['score']:6.2f}  {hit['kind']:8s} {hit['path']}{_place(hit)}  [{how}]"
                  f"{'  (weaker)' if hit['weak'] else ''}{'' if hit['available'] else '  (file not available)'}")
            if hit["snippet"]:
                print(f"        {hit['snippet'][:200]}")
        if not reply["hits"]:
            print("nothing found")
        return 0
    if options.command == "status":
        reply = call("GET", "/status")
        if options.json:
            print(json.dumps(reply, ensure_ascii=False, indent=2))
        else:
            _print_status(reply)
        return 0
    if options.command == "index":
        call("POST", "/index", {"retry_failed": options.retry_failed})
        if options.wait:
            time.sleep(0.5)
            while call("GET", "/status")["index"]["phase"] != "idle":
                time.sleep(1)
            _print_status(call("GET", "/status"))
        return 0
    if options.command == "stop":
        call("POST", "/index/stop", {})
        return 0
    if options.command == "failures":
        reply = call("GET", "/failures")
        if options.json:
            print(json.dumps(reply, ensure_ascii=False, indent=2))
        else:
            for failure in reply["failures"]:
                print(f"{failure['path']}\n    {failure['error']}")
            if not reply["failures"]:
                print("no failures")
        return 0
    return 2


def run() -> int:
    """Entry point: a reader that stops listening (`semsearch search … | head`) is not an error."""
    try:
        return main()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(run())
