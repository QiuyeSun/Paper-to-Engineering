"""MinerU cloud API (mineru.net, v4 batch upload) client, standard library only.

    python studio/web/mineru_api.py PDF OUTDIR [--model vlm|pipeline]      (key from $MINERU_API_KEY)

parse(pdf, outdir, key) uploads one PDF, waits for the extraction, and unpacks the result into
outdir/markdown.md + outdir/images/ + outdir/content_list.json (the layout the local MinerU produces), so the rest
of the pipeline does not care where the PDF was parsed.  The key is used for this call only: it is never written
to disk or logged (callers pass it per job).
"""
from __future__ import annotations

import http.client
import io
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

API = os.environ.get("MINERU_API_BASE", "https://mineru.net/api/v4")
MAX_ZIP = 400 * 1048576


class MinerUError(Exception):
    def __init__(self, msg, hint=None):
        super().__init__(msg)
        self.msg, self.hint = msg, hint


def _req(method, url, key, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                               headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as f:
            out = json.loads(f.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")[:300]
        if e.code in (401, 403):
            raise MinerUError("MinerU API 拒绝了这个密钥", "请检查 MinerU API Key 是否正确、是否过期（mineru.net → API 管理）")
        raise MinerUError(f"MinerU API 返回 HTTP {e.code}：{txt}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise MinerUError(f"无法连接 MinerU API：{e}", "请检查网络连接后重试")
    if out.get("code") not in (0, "0"):
        msg = str(out.get("msg") or out)[:300]
        hint = "密钥无效或额度不足，请在 mineru.net 检查" if any(s in msg.lower() for s in ("token", "auth", "quota", "额度")) else None
        raise MinerUError(f"MinerU API 错误：{msg}", hint)
    return out.get("data") or {}


def _put(url, data: bytes, timeout=600):
    """PUT to the signed OSS URL with no Content-Type (the signature is computed without one)."""
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPSConnection(u.netloc, timeout=timeout)
    try:
        conn.putrequest("PUT", u.path + ("?" + u.query if u.query else ""), skip_accept_encoding=True)
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders()
        conn.send(data)
        r = conn.getresponse()
        body = r.read()[:300]
        if r.status not in (200, 201):
            raise MinerUError(f"上传 PDF 到 MinerU 失败：HTTP {r.status} {body!r}")
    finally:
        conn.close()


def _get_bytes(url, timeout=300):
    with urllib.request.urlopen(url, timeout=timeout) as f:
        n = int(f.headers.get("Content-Length") or 0)
        if n > MAX_ZIP:
            raise MinerUError("MinerU 结果包过大")
        return f.read(MAX_ZIP + 1)


def _unpack(zdata: bytes, outdir: Path):
    outdir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(zdata)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        md = [n for n in names if n.endswith(".md")]
        if not md:
            raise MinerUError("MinerU 结果包里没有 Markdown")
        main = min(md, key=lambda n: (Path(n).name != "full.md", n.count("/"), len(n)))
        base = str(Path(main).parent)
        base = "" if base == "." else base + "/"
        (outdir / "markdown.md").write_bytes(z.read(main))
        cl = [n for n in names if n.endswith("content_list.json")]
        if cl:
            (outdir / "content_list.json").write_bytes(z.read(cl[0]))
        for n in names:
            if not n.startswith(base + "images/"):
                continue
            rel = Path(n[len(base):])
            if ".." in rel.parts or rel.is_absolute():
                continue
            dst = outdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(z.read(n))


def parse(pdf: Path, outdir: Path, key: str, model="vlm", timeout_s=1800, log=None, poll_s=10):
    """Returns a short detail string; raises MinerUError."""
    log = log or (lambda *_: None)
    if not key:
        raise MinerUError("没有提供 MinerU API Key", "在上传框的「解析设置」里填入你自己的 MinerU API Key")
    pdf = Path(pdf)
    data = pdf.read_bytes()
    t0 = time.time()
    d = _req("POST", f"{API}/file-urls/batch", key,
             {"files": [{"name": pdf.name if pdf.suffix.lower() == ".pdf" else pdf.stem + ".pdf",
                         "data_id": "ai4r_" + uuid.uuid4().hex[:12]}],
              "model_version": model, "enable_formula": True, "enable_table": True})
    bid, urls = d.get("batch_id"), d.get("file_urls") or []
    if not bid or not urls:
        raise MinerUError("MinerU API 没有返回上传地址")
    _put(urls[0], data)
    log(f"PDF 已上传到 MinerU 云端（{len(data) / 1048576:.2f} MB，{model} 模型），等待解析")
    last = None
    while True:
        if time.time() - t0 > timeout_s:
            raise MinerUError("MinerU 云端解析超时", "稍后「从此步重试」；也可以改用服务器上的 MinerU")
        time.sleep(poll_s)
        try:
            r = _req("GET", f"{API}/extract-results/batch/{bid}", key, timeout=30)
        except MinerUError as e:
            if "无法连接" in e.msg:
                continue
            raise
        res = (r.get("extract_result") or [{}])[0]
        state = res.get("state")
        if state != last:
            prog = res.get("extract_progress") or {}
            extra = f"（{prog.get('extracted_pages')}/{prog.get('total_pages')} 页）" if prog.get("total_pages") else ""
            log(f"MinerU 云端状态：{state}{extra}")
            last = state
        if state == "done":
            z = _get_bytes(res["full_zip_url"])
            _unpack(z, outdir)
            return f"MinerU 云端 API 解析完成（{model}，{time.time() - t0:.0f} 秒）"
        if state == "failed":
            raise MinerUError(f"MinerU 云端解析失败：{res.get('err_msg') or '未知原因'}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("outdir")
    ap.add_argument("--model", default="vlm")
    a = ap.parse_args()
    try:
        print(parse(Path(a.pdf), Path(a.outdir), os.environ.get("MINERU_API_KEY", ""), a.model, log=print))
    except MinerUError as e:
        print("ERROR", e.msg, e.hint or "", file=sys.stderr)
        sys.exit(1)
