"""Local web UI: pick a clip, say what you need to deliver (or tick presets), Plan, Deliver, read the report.

    deliverables ui [--source CLIP] [--port 8767] [--no-open]

Starts the server in the background if it is not running yet (so an agent's command returns at once),
prints {"ok": true, "url": ...} and opens the browser. The server listens on 127.0.0.1 only.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import cli

HOST = "127.0.0.1"
DEFAULT_PORT = 8767
HOME = Path.home()
WORK = Path(os.environ.get("DELIVERABLES_WORK", HOME / "deliverables-runs"))
PAGE = Path(__file__).with_name("ui.html")
TYPES = {".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".png": "image/png", ".json": "application/json",
         ".csv": "text/csv", ".md5": "text/plain", ".mp4": "video/mp4", ".mov": "video/quicktime"}

JOBS: dict[str, dict] = {}
FOLDERS: set[Path] = set()  # output folders this server made; only files inside them are served
LOCK = threading.Lock()


def _ns(body: dict, dry: bool) -> argparse.Namespace:
    return argparse.Namespace(sources=[body["source"]], ask=(body.get("ask") or "").strip() or None,
                              preset=body.get("presets") or None, spec=None, hw=bool(body.get("hw")), out=None,
                              name="{stem}_{name}", dry_run=dry)


def _job(jid: str, body: dict) -> None:
    def progress(p):
        with LOCK:
            JOBS[jid]["progress"] = p

    try:
        res = cli.cmd_deliver(_ns(body, False), progress)
        if res.get("ok"):
            with LOCK:
                FOLDERS.add(Path(res["outputs"]["folder"]).resolve())
            res["full"] = json.loads(Path(res["outputs"]["report_json"]).read_text())
        state = {"status": "done", "result": res}
    except Exception as e:  # noqa: BLE001
        state = {"status": "error", "error": f"{type(e).__name__}: {e}"}
    with LOCK:
        JOBS[jid].update(state, finished=time.time())


class Handler(BaseHTTPRequestHandler):
    server_version = "deliverables-ui"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, default=str).encode(), "application/json")

    def _local_only(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self._json({"error": "local only"}, 403)
            return False
        return True

    def _file(self, f: Path) -> None:
        size = f.stat().st_size
        ctype = TYPES.get(f.suffix.lower(), "application/octet-stream")
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a or 0)
            end = min(size - 1, int(b) if b else size - 1)
            with f.open("rb") as fh:
                fh.seek(start)
                data = fh.read(end - start + 1)
            return self._send(206, data, ctype, {"Content-Range": f"bytes {start}-{end}/{size}",
                                                 "Accept-Ranges": "bytes"})
        self._send(200, f.read_bytes(), ctype, {"Accept-Ranges": "bytes"})

    def do_GET(self):  # noqa: N802
        if not self._local_only():
            return
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/presets":
            return self._json(cli.cmd_presets(None)["presets"])
        if u.path == "/api/ls":
            p = Path(q.get("path", [str(HOME)])[0] or str(HOME)).expanduser()
            if not p.is_dir():
                p = p.parent if p.parent.is_dir() else HOME
            try:
                items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
            except PermissionError:
                return self._json({"error": f"cannot read {p}"}, 403)
            return self._json({"path": str(p), "parent": str(p.parent),
                               "dirs": [x.name for x in items if x.is_dir() and not x.name.startswith(".")],
                               "videos": [x.name for x in items if x.is_file() and x.suffix.lower() in cli.VIDEO_EXT]})
        if u.path == "/api/probe":
            src = q.get("source", [""])[0]
            return self._json(cli.cmd_probe(argparse.Namespace(sources=[src])))
        if u.path.startswith("/api/job/"):
            jid = u.path.rsplit("/", 1)[-1]
            with LOCK:
                job = dict(JOBS.get(jid) or {"status": "unknown"})
            if job.get("status") == "running":
                job["elapsed"] = round(time.time() - job["started"], 1)
            return self._json(job)
        if u.path == "/api/ping":
            return self._json({"ok": True})
        if u.path == "/file":
            f = Path(q.get("p", [""])[0]).resolve()
            with LOCK:
                ok = any(d == f.parent or d in f.parents for d in FOLDERS)
            if not ok or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            return self._file(f)
        self._send(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        if not self._local_only():
            return
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        if u.path == "/api/upload":
            name = Path(urllib.parse.parse_qs(u.query).get("name", ["upload.mov"])[0]).name
            dest = WORK / "uploads" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            return self._json({"path": str(dest)})
        body = json.loads(self.rfile.read(n) or b"{}")
        if u.path in ("/api/plan", "/api/deliver"):
            src = Path(body.get("source") or "").expanduser()
            if not src.is_file():
                return self._json({"error": f"clip not found: {body.get('source')}"}, 400)
            body["source"] = str(src.resolve())
            if u.path == "/api/plan":
                return self._json(cli.cmd_deliver(_ns(body, True)))
            jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
            with LOCK:
                JOBS[jid] = {"status": "running", "started": time.time(), "progress": None}
            threading.Thread(target=_job, args=(jid, body), daemon=True).start()
            return self._json({"job": jid})
        self._send(404, b"not found", "text/plain")


def serve(port: int) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    ThreadingHTTPServer((HOST, port), Handler).serve_forever()


def _alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/ping", timeout=1) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def launch(args) -> dict:
    port = args.port
    if not _alive(port):
        WORK.mkdir(parents=True, exist_ok=True)
        log = WORK / "ui.log"
        subprocess.Popen([sys.executable, "-m", "deliverables.ui", "serve", "--port", str(port)],
                         stdout=log.open("ab"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True)
        for _ in range(50):
            if _alive(port):
                break
            time.sleep(0.2)
        else:
            return {"ok": False, "command": "ui", "error": f"server did not start, see {log}"}
    url = f"http://{HOST}:{port}/"
    if args.source:
        url += "?" + urllib.parse.urlencode({"source": str(Path(args.source).expanduser().resolve())})
    opened = False
    if not args.no_open:
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            opened = True
        else:
            opened = webbrowser.open(url)
    return {"ok": True, "command": "ui", "url": url, "opened_browser": opened,
            "note": "Local page on this machine only (127.0.0.1). Pick the clip, say what you need to deliver, "
                    "press Plan to see what will be made, then Deliver. Each file is verified and listed PASS/FAIL."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="deliverables-ui")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = ap.parse_args(argv)
    serve(a.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
