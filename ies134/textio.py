"""Text output shared by the CLI modules: UTF-8 and LF line ends on every platform.

Path.write_text() uses the locale encoding (cp1252/GBK on many Windows hosts) unless one is given, and in text mode
Windows turns every "\\n" into "\\r\\n", so the same run would write different bytes (and sha256) on Linux and
Windows.  Path.write_text(newline=...) needs Python >= 3.10; this helper works on 3.9 too.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def safe_stdio() -> None:
    """Never crash on a character that the stdout/stderr encoding cannot represent (a Windows pipe uses the ANSI
    code page, e.g. cp1252 or GBK; case labels such as A0′ and Chinese plot labels are not in it): such characters
    are written as backslash escapes. UTF-8 streams are left alone."""
    for s in (sys.stdout, sys.stderr):
        enc = (getattr(s, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if s is None or enc in ("utf8", "utf8sig"):
            continue
        try:
            s.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def write_text(path, text: str, *, atomic: bool = False) -> Path:
    """Write `text` as UTF-8 with the line ends exactly as given ("\\n" is never translated)."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp") if atomic else path
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if atomic:
        os.replace(tmp, path)
    return path


def write_json(path, obj, *, atomic: bool = False, **kw) -> Path:
    """json.dumps(obj, indent=1, ensure_ascii=False, **kw) + write_text."""
    kw.setdefault("indent", 1)
    kw.setdefault("ensure_ascii", False)
    return write_text(path, json.dumps(obj, **kw), atomic=atomic)


def read_text(path) -> str:
    """UTF-8 text with universal newlines (CRLF files written on Windows read the same)."""
    return Path(path).read_text(encoding="utf-8")
