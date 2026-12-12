#!/usr/bin/env python3
"""Paper-to-Engineering -- read-only public snapshot server for ModelScope Studio (魔搭创空间).

Serves the snapshot written by studio/web/tools/export_snapshot.py:
  * GET/HEAD of any route listed in manifest.json (static pages, /api/... JSON, figures);
  * POST/PUT/PATCH/DELETE -> 403 {"error": "只读演示版，不支持提交"};
  * a small "read-only demo" notice injected into /v2/ at serve time (app.js itself is not changed);
  * .zip routes (the download packages /files/<KEY>/package.zip and /files/_cases/<CASE_ID>/package.zip) are sent
    with Content-Disposition: attachment, so the 下载复现资料 / 下载案例资料 links download inside the platform iframe;
    the MCP service bundle /files/_mcp/p2e-mcp.zip (MCP 接入 page, record at /api/mcp/bundle) is served the same way.

Standard library only (Python 3.8+).  Listens on 0.0.0.0:7860 by default, which is what the ModelScope Gradio SDK
(the platform runs `python app.py`) and the Docker route expect.  The snapshot is read from ./snapshot/ when that
directory exists, otherwise directly from ./snapshot.zip or its parts ./snapshot.part00.zip, ... (no unpacking).

    python app.py [--host 0.0.0.0] [--port 7860] [--snapshot PATH] [--quiet]
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import io
import json
import os
import re
import sys
import threading
import urllib.parse
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
READONLY = {"error": "只读演示版，不支持提交", "code": 403}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    # the platform shows the app inside an iframe on modelscope.cn, so frame-ancestors is not restricted here
}
FILE_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"
PKG_CSP = "default-src 'none'"  # download packages (.zip attachments): never rendered, and a sandbox would block them
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,150}$")


def download_name(route: str, r: dict) -> str:
    """File name for a .zip route: the manifest's "download" field (written by the exporter), else derived from the
    route (/files/_cases/<ID>/package.zip -> P2E_<ID>_case.zip, /files/<KEY>/package.zip -> P2E_<KEY>_repro.zip)."""
    name = str(r.get("download") or "")
    if not SAFE_NAME.match(name) or not name.lower().endswith(".zip"):
        parts = route.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["files", "_cases"] and parts[3] == "package.zip":
            name = f"P2E_{parts[2]}_case.zip"
        elif len(parts) == 3 and parts[0] == "files" and parts[2] == "package.zip":
            name = f"P2E_{parts[1]}_repro.zip"
        else:
            name = parts[-1] if parts else "download.zip"
        if not SAFE_NAME.match(name):
            name = "download.zip"
    return name


class Parts(io.RawIOBase):
    """snapshot.part00.zip, snapshot.part01.zip, ... read as the one file they were cut from (the platform's build
    machine fetches several files at a time, so one slow connection does not hold up the whole deployment)."""

    def __init__(self, files):
        super().__init__()
        self.fh, self.start, self.at = [open(f, "rb") for f in files], [0], 0
        for f in files:
            self.start.append(self.start[-1] + f.stat().st_size)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.at

    def seek(self, pos, whence=0):
        self.at = pos + (0, self.at, self.start[-1])[whence]
        return self.at

    def readinto(self, buf):
        if self.at >= self.start[-1]:
            return 0
        k = bisect.bisect_right(self.start, self.at) - 1
        self.fh[k].seek(self.at - self.start[k])
        n = self.fh[k].readinto(memoryview(buf)[:self.start[k + 1] - self.at])
        self.at += n
        return n


class Snapshot:
    def __init__(self, path: Path):
        self.lock = threading.Lock()
        if path.is_dir():
            self.dir, self.zip, parts = path, None, {}
            manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        else:
            parts = sorted(path.parent.glob("snapshot.part*.zip")) if path.name.startswith("snapshot.part") else []
            self.dir, self.zip = None, zipfile.ZipFile(io.BufferedReader(Parts(parts), 1 << 20) if parts else path)
            manifest = json.loads(self.zip.read("manifest.json").decode("utf-8"))
            parts = json.loads(self.zip.read("parts.json")) if "parts.json" in self.zip.NameToInfo else {}
        self.packages, self.inflate = parts.get("packages") or {}, parts.get("inflate") or {}
        self.routes = manifest["routes"]
        self.exported = str(manifest.get("exported_at") or "")[:10]
        self.msg = manifest.get("readonly_message") or READONLY["error"]
        notice = HERE / "notice.html"
        self.notice = notice.read_text(encoding="utf-8").replace("{{EXPORTED}}", self.exported) if notice.is_file() else ""

    def read(self, rel: str) -> bytes:
        if self.dir is not None:
            return (self.dir / "site" / rel).read_bytes()
        rel = "site/" + rel
        if rel in self.packages:  # joined from blobs shared by many packages (export_snapshot.write_zip)
            head, seg = self.packages[rel]
            lit, at, out = self._raw("blobs/" + head), 0, []
            for n, h in seg:
                out += [lit[at:at + n], self._raw("blobs/" + h)]
                at += n
            return b"".join([*out, lit[at:]])
        if rel in self.inflate:  # the same file is a deflated member of a package
            return zlib.decompress(self._raw("blobs/" + self.inflate[rel]), -15)
        return self._raw(rel)

    def _raw(self, name: str) -> bytes:
        with self.lock:
            return self.zip.read(name)

    def verify(self) -> int:
        bad = 0
        for url, r in self.routes.items():
            try:
                if hashlib.sha256(self.read(r["file"])).hexdigest() != r["sha256"]:
                    bad += 1
            except (KeyError, OSError):
                bad += 1
        return bad


def find_snapshot(arg):
    for p in ([Path(arg)] if arg else []) + [HERE / "snapshot", HERE / "snapshot.zip"]:
        if p.is_dir() and (p / "manifest.json").is_file():
            return p
        if p.is_file() and zipfile.is_zipfile(p):
            return p
    part = HERE / "snapshot.part00.zip"
    if part.is_file():
        return part
    sys.exit("no snapshot found: put snapshot.zip (or the snapshot/ folder) next to app.py")


class Handler(BaseHTTPRequestHandler):
    server_version = "P2E-Snapshot/1.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if not self.server.quiet:  # type: ignore[attr-defined]
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def _send(self, code, body: bytes, ctype, cache="no-cache", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", "no-store")

    def _lookup(self, path):
        routes = self.server.snap.routes  # type: ignore[attr-defined]
        cands = [path]
        if path in ("", "/index.html"):
            cands = ["/"]
        elif path.endswith("/index.html"):
            cands.append(path[: -len("index.html")])
        elif not path.endswith("/") and "." not in path.rsplit("/", 1)[-1] and not path.startswith("/api/"):
            cands.append(path + "/")
        for c in cands:
            if c in routes:
                return c, routes[c]
        return None, None

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        try:
            path = urllib.parse.unquote(u.path, errors="strict")
        except UnicodeDecodeError:
            path = ""
        if "\x00" in path or "/../" in path + "/":
            return self._json(404, {"error": "页面不存在", "code": 404})
        if path in ("/v2", "/healthz"):
            if path == "/healthz":
                return self._json(200, {"ok": True, "readonly": True, "exported": self.server.snap.exported})  # type: ignore[attr-defined]
            self.send_response(301)
            self.send_header("Location", "/v2/" + (("?" + u.query) if u.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        key, r = self._lookup(path)
        if r is None:
            self.server.note_miss(path)  # type: ignore[attr-defined]
            if path.startswith("/api/"):
                return self._json(404, {"error": "公开演示版未收录该内容", "code": 404})
            return self._send(404, "页面不存在（公开演示版未收录）".encode("utf-8"), "text/plain; charset=utf-8")
        snap = self.server.snap  # type: ignore[attr-defined]
        body = snap.read(r["file"])
        ctype = r["type"]
        extra = None
        if key == "/v2/" and snap.notice:
            html = body.decode("utf-8")
            marker = '<script src="/v2/app.js"></script>'
            html = html.replace(marker, snap.notice + marker, 1) if marker in html else html.replace("</body>", snap.notice + "</body>", 1)
            body = html.encode("utf-8")
        if key.startswith("/files/") or "/file/" in key:
            extra = {"Content-Security-Policy": FILE_CSP}
            cache = "public, max-age=3600"
        elif key.startswith("/api/"):
            cache = "no-cache"
        else:
            cache = "no-cache"
        if "attachment" in ctype:
            ctype = "application/octet-stream"
        if key.lower().endswith(".zip"):
            # no CSP sandbox here (as studio/web/server.py serve_package): browsers block downloads from a sandboxed
            # response; no-cache so a rebuilt package reaches visitors after a redeploy
            extra = {**(extra or {}), "Content-Security-Policy": PKG_CSP,
                     "Content-Disposition": 'attachment; filename="%s"' % download_name(key, r)}
            cache = "no-cache"
            if not ctype.startswith(("application/zip", "application/octet-stream")):
                ctype = "application/zip"
        self._send(200, body, ctype, cache, extra)

    do_HEAD = do_GET

    def _refuse(self):
        # drain a small body so the connection stays usable; refuse big uploads without reading them
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if 0 < n <= 1 << 20:
            self.rfile.read(n)
        elif n:
            self.close_connection = True
        self._json(403, {"error": self.server.snap.msg, "code": 403})  # type: ignore[attr-defined]

    do_POST = do_PUT = do_PATCH = do_DELETE = _refuse

    def do_OPTIONS(self):
        self._json(403, {"error": self.server.snap.msg, "code": 403})  # type: ignore[attr-defined]


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, snap, quiet=False):
        super().__init__(addr, Handler)
        self.snap, self.quiet = snap, quiet
        self.misses = {}
        self._ml = threading.Lock()

    def note_miss(self, path):
        with self._ml:
            self.misses[path] = self.misses.get(path, 0) + 1
            first = self.misses[path] == 1
        if first:
            sys.stderr.write("[miss] %s\n" % path[:300])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Paper-to-Engineering read-only snapshot server")
    ap.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "7860")))
    ap.add_argument("--snapshot", default=os.environ.get("AI4R_SNAPSHOT"))
    ap.add_argument("--verify", action="store_true", help="check every file's SHA-256 against the manifest first")
    ap.add_argument("--quiet", action="store_true", help="log only misses, not every request")
    ap.add_argument("--front", choices=("auto", "gradio", "plain"), default=os.environ.get("AI4R_FRONT", "auto"),
                    help="gradio: serve a minimal Gradio app at / (the ModelScope Gradio SDK renders its own Gradio "
                         "page at / and needs /config) that sends the visitor on to /v2/; auto = gradio when installed")
    a = ap.parse_args(argv)
    snap = Snapshot(find_snapshot(a.snapshot))
    if a.verify:
        bad = snap.verify()
        if bad:
            sys.exit(f"snapshot integrity check failed for {bad} file(s)")
    if a.front != "plain":
        try:
            import gradio  # noqa: F401
        except ImportError:
            if a.front == "gradio":
                sys.exit("--front gradio needs the gradio package")
        else:
            return run_gradio_front(snap, a.host, a.port, a.quiet)
    srv = Server((a.host, a.port), snap, quiet=a.quiet)
    print(f"Paper-to-Engineering read-only snapshot ({len(snap.routes)} routes, exported {snap.exported}) "
          f"on http://{a.host}:{a.port}/v2/", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


# ---------------------------------------------------------------------------------------------------------------
# Gradio front (ModelScope Gradio SDK)
#
# For a Gradio-type space the platform does not show "/" from the app: it renders its own Gradio page there and asks
# the app for /config.  A plain server answers 404 and the space shows "Could not load this space" (deep links with
# ?app_path=/v2/... bypass "/" and work).  So when gradio is installed, run a tiny Gradio Blocks at "/" whose page
# script moves the visitor to /v2/, and pass /v2, /api, /files, /assets and /healthz through to the read-only
# snapshot server, which runs unchanged on a private loopback port (/assets/ only for the snapshot's own files).
# The download packages and the MCP bundle live under /files/ (passed through, Content-Disposition included: it is not a
# hop header).
# ---------------------------------------------------------------------------------------------------------------
SNAPSHOT_PREFIXES = ("v2", "api", "files", "healthz")  # /assets/ is also Gradio's own: only exact snapshot files pass
REDIRECT_JS = """() => {
  const h = (window.location.hash || "").split("?")[0];
  window.location.replace("/v2/" + (h && h !== "#" ? h : "#/"));
}"""


def run_gradio_front(snap, host, port, quiet=False):
    import http.client
    import socket

    import gradio as gr
    import uvicorn
    from fastapi import FastAPI, Request
    from fastapi.responses import Response

    with socket.socket() as s:  # private port for the snapshot server
        s.bind(("127.0.0.1", 0))
        inner = s.getsockname()[1]
    srv = Server(("127.0.0.1", inner), snap, quiet=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    local = threading.local()

    def forward(method, target, body, headers):
        for attempt in (1, 2):  # one retry on a stale keep-alive connection
            conn = getattr(local, "conn", None)
            if conn is None:
                conn = local.conn = http.client.HTTPConnection("127.0.0.1", inner, timeout=60)
            try:
                conn.request(method, target, body=body, headers=headers)
                r = conn.getresponse()
                return r.status, r.getheaders(), r.read()
            except (http.client.HTTPException, OSError):
                conn.close()
                local.conn = None
                if attempt == 2:
                    raise

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hop = {"connection", "keep-alive", "transfer-encoding", "content-length", "server", "date"}

    async def passthrough(request: Request):
        target = request.url.path + (("?" + request.url.query) if request.url.query else "")
        body = await request.body() if request.method not in ("GET", "HEAD") else None
        fwd = {k: v for k, v in request.headers.items() if k.lower() in ("content-type", "content-length", "accept")}
        status, headers, data = forward(request.method, target, body, fwd)
        out = {k: v for k, v in headers if k.lower() not in hop}
        if not quiet:
            sys.stderr.write("%s %s %s\n" % (request.method, target[:200], status))
        return Response(content=b"" if request.method == "HEAD" else data, status_code=status, headers=out)

    passthrough.__annotations__ = {"request": Request}  # this module uses string annotations; FastAPI needs the class

    methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    for pre in SNAPSHOT_PREFIXES:  # registered before the Gradio mount, so they win over it
        app.add_api_route("/" + pre, passthrough, methods=methods, include_in_schema=False)
        app.add_api_route("/" + pre + "/{rest:path}", passthrough, methods=methods, include_in_schema=False)
    for route in snap.routes:
        if route.startswith("/assets/"):
            app.add_api_route(route, passthrough, methods=["GET", "HEAD"], include_in_schema=False)

    with gr.Blocks(title="Paper-to-Engineering · 大语言模型驱动的多智能体电力系统自主分析框架", analytics_enabled=False) as demo:
        gr.HTML('<div style="padding:40px 16px;font-size:16px">正在打开 Paper-to-Engineering…'
                ' 如未自动跳转，请点击 <a href="/v2/" target="_self">这里</a>。</div>')
    app = gr.mount_gradio_app(app, demo, path="", js=REDIRECT_JS, ssr_mode=False, show_error=False)
    print(f"Paper-to-Engineering read-only snapshot ({len(snap.routes)} routes, exported {snap.exported}) behind a Gradio front "
          f"on http://{host}:{port}/ (snapshot server on 127.0.0.1:{inner})", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
