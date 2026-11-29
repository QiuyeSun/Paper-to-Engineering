"""Load a legacy workspace and the global N-label tables of the Demo (e_text/g_text/h_text/c_text)."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.io as sio

LABEL_BLOCKS = {
    # key: (file, MATLAB variable)
    "ebus": ("e_text.m", "Ebus_num_text"),
    "ebranch": ("e_text.m", "Ebranch_num_text"),
    "egenload": ("e_text.m", "GEN_load_num_tex"),
    "gnode": ("g_text.m", "Gnode_text"),
    "gsload": ("g_text.m", "gs_load_tex"),
    "gpipe": ("g_text.m", "gpipe_tex"),
    "hnode": ("h_text.m", "Hnode_text"),
    "hsload": ("h_text.m", "HS_load_text"),
    "hpipe": ("h_text.m", "Hpipe_text"),
    "cnode": ("c_text.m", "Cnode_text"),
    "cload": ("c_text.m", "cchp_load_text"),
    "cpipe": ("c_text.m", "Cpipe_text"),
}


def parse_label_block(text: str, name: str) -> list[str]:
    """Return the strings of a MATLAB string-array block `name = [ "N1" "N2" ... ];`."""
    m = re.search(rf"^{re.escape(name)}\s*=\s*\[(.*?)\]\s*;", text, flags=re.S | re.M)
    if not m:
        raise KeyError(f"label block {name} not found")
    return re.findall(r'"([^"]*)"', m.group(1))


def load_labels(demo_dir: str | Path) -> dict[str, list[str]]:
    demo_dir = Path(demo_dir)
    cache: dict[str, str] = {}
    out = {}
    for key, (fname, var) in LABEL_BLOCKS.items():
        if fname not in cache:
            cache[fname] = (demo_dir / fname).read_bytes().decode("utf-8", errors="replace")
        out[key] = parse_label_block(cache[fname], var)
    return out


def _clean(v):
    """scipy.io.loadmat value -> numpy array / dict / str."""
    if isinstance(v, np.ndarray) and v.dtype.names:  # struct (1x1)
        rec = v.ravel()[0]
        return {n: _clean(rec[n]) for n in v.dtype.names}
    if isinstance(v, np.ndarray) and v.dtype.kind == "U":
        return "".join(v.ravel().tolist())
    if isinstance(v, np.ndarray) and v.dtype == object:
        if v.size == 1:
            return _clean(v.ravel()[0])
        return [_clean(x) for x in v.ravel()]
    return v


@dataclass
class Workspace:
    path: Path
    raw: dict
    sha256: str
    labels: dict = field(default_factory=dict)

    def __getitem__(self, key):
        return self.raw[key]

    def col(self, key) -> np.ndarray:
        """Variable as a 1-D float vector."""
        return np.asarray(self.raw[key], dtype=float).ravel()

    def mat(self, key) -> np.ndarray:
        a = np.asarray(self.raw[key], dtype=float)
        return a if a.ndim == 2 else a.reshape(1, -1)

    def scalar(self, key) -> float:
        return float(np.asarray(self.raw[key], dtype=float).ravel()[0])

    def n(self, key) -> int:
        return int(round(self.scalar(key)))


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_workspace(path: str | Path, demo_dir: str | Path | None = None) -> Workspace:
    path = Path(path)
    d = sio.loadmat(str(path), squeeze_me=False, struct_as_record=True)
    raw = {k: _clean(v) for k, v in d.items() if not k.startswith("__")}
    ws = Workspace(path=path, raw=raw, sha256=sha256_file(path))
    if demo_dir is not None:
        ws.labels = load_labels(demo_dir)
    return ws
