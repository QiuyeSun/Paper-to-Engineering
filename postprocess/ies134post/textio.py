"""UTF-8 text output with LF line ends on every platform (Path.write_text(newline=) needs Python >= 3.10), so the
sha256 that results_manifest.json records for .json/.md outputs is the same on Linux and Windows."""
from __future__ import annotations

from pathlib import Path


def write_text(path, text: str) -> Path:
    path = Path(path)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path
