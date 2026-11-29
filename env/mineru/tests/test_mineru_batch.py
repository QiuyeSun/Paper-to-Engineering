"""Tests of env/mineru/mineru_batch.py (the MinerU batch driver) with fake parse/export functions.

No MinerU, GPU or network is needed: run_batch() takes the two MinerU calls and the VRAM sampler as arguments.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("ai4r_mineru_batch", HERE.parent / "mineru_batch.py")
mb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mb)


class FakeSampler:
    def peak(self, t0, t1=None):
        return {"1": 1234}

    def stop(self):
        pass


def make_pdfs(d: Path, names) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"%PDF-1.4 fake " + n.encode())
    return d


def fake_parse_factory(calls: list, fail: set = frozenset()):
    def parse(pdf, tier, ocr_mode, pages):
        calls.append((pdf.name, tier, pages))
        if pdf.stem in fail:
            raise RuntimeError(f"boom {pdf.stem}")
        return {"stem": pdf.stem, "pages": pages}
    return parse


def fake_export(result, out, stem, keep_zip):
    out = Path(out)
    (out / "markdown.md").write_text(f"# {stem}\n![](images/page_0_image_1.jpg)\n", encoding="utf-8")
    (out / "middle_json.json").write_text("{}", encoding="utf-8")
    (out / "content_list.json").write_text(json.dumps([{"type": "text", "text": stem, "page_idx": 0},
                                                       {"type": "table", "page_idx": 0}]), encoding="utf-8")
    (out / "content_list_v2.json").write_text("[]", encoding="utf-8")
    (out / "images").mkdir(exist_ok=True)
    (out / "images" / "page_0_image_1.jpg").write_bytes(b"jpg")
    if keep_zip:
        (out / f"{stem}.mineru.zip").write_bytes(b"zip")
    return {"parsed_pages": 3, "content_list_types": {"table": 1, "text": 1}, "n_images": 1}


def args(inp, out, *extra):
    return mb.parse_args(["--input", str(inp), "--output", str(out), *extra])


def test_mineru_batch_discover_sorted_filters_and_symlinks(tmp_path):
    d = make_pdfs(tmp_path / "in", ["b.pdf", "a.PDF", ".hidden.pdf", "notes.txt"])
    (d / "sub").mkdir()
    real = make_pdfs(tmp_path / "elsewhere", ["c.pdf"]) / "c.pdf"
    try:  # the pack batch links <id>.pdf -> papers/<id>/paper.pdf
        os.symlink(real, d / "c.pdf")
    except (OSError, NotImplementedError):  # Windows without symlink privilege
        shutil.copyfile(real, d / "c.pdf")
    assert [p.name for p in mb.discover(d)] == ["a.PDF", "b.pdf", "c.pdf"]
    make_pdfs(d, ["A.pdf"])  # a.PDF and A.pdf would write the same folder on a case-insensitive file system
    if len([p for p in d.iterdir() if p.suffix.lower() == ".pdf" and p.stem.lower() == "a"]) == 2:
        with pytest.raises(ValueError, match="stem"):
            mb.discover(d)
    else:  # case-insensitive file system (macOS, Windows): the second name replaced the first
        assert [p.name for p in mb.discover(d)][-1] == "c.pdf"
    with pytest.raises(NotADirectoryError):
        mb.discover(tmp_path / "missing")


def test_mineru_batch_failure_is_isolated_and_recorded(tmp_path):
    inp = make_pdfs(tmp_path / "in", ["p1.pdf", "p2.pdf", "p3.pdf"])
    out = tmp_path / "out"
    calls = []
    rc = mb.run_batch(args(inp, out, "--tier", "standard", "--label", "vlm"), fake_parse_factory(calls, {"p2"}),
                      fake_export, FakeSampler(), env_info=False)
    assert rc == 2
    # warm-up = page 1 of the first PDF, then each PDF once
    assert calls == [("p1.pdf", "standard", "1"), ("p1.pdf", "standard", ""), ("p2.pdf", "standard", ""),
                     ("p3.pdf", "standard", "")]
    b = json.loads((out / "batch_info.json").read_text())
    assert b["schema"] == mb.SCHEMA_BATCH and b["status"] == "incomplete" and b["label"] == "vlm"
    assert b["warmup"]["status"] == "ok"
    assert [r["status"] for r in b["papers"]] == ["ok", "failed", "ok"]
    assert b["totals"]["failed"] == ["p2"] and b["totals"]["ok"] == 2 and b["totals"]["pages_parsed"] == 6
    r1 = json.loads((out / "p1" / "vlm" / "run_info.json").read_text())
    assert r1["status"] == "ok" and r1["engine_already_started"] is True and r1["parsed_pages"] == 3
    assert r1["input_sha256"] == hashlib.sha256((inp / "p1.pdf").read_bytes()).hexdigest()
    assert r1["peak_vram_mib_by_gpu"] == {"1": 1234} and "markdown.md" in r1["files"]
    assert not any(n.endswith(".zip") for n in r1["files"])
    r2 = json.loads((out / "p2" / "vlm" / "run_info.json").read_text())
    assert r2["status"] == "failed" and "boom p2" in r2["error"] and "traceback" in r2


def test_mineru_batch_resume_skips_finished_and_retries_failed(tmp_path):
    inp = make_pdfs(tmp_path / "in", ["p1.pdf", "p2.pdf"])
    out = tmp_path / "out"
    assert mb.run_batch(args(inp, out, "--tier", "basic"), fake_parse_factory([], {"p2"}), fake_export,
                        FakeSampler(), env_info=False) == 2
    first = json.loads((out / "batch_info.json").read_text())
    calls = []
    # p2's folder holds a failed run_info.json only: not finished, but also not empty -> refused without --force
    assert mb.run_batch(args(inp, out, "--tier", "basic"), fake_parse_factory(calls), fake_export, FakeSampler(),
                        env_info=False) == 2
    b = json.loads((out / "batch_info.json").read_text())
    assert [r["status"] for r in b["papers"]] == ["skipped", "refused_nonempty"]
    assert calls == []  # basic tier: no warm-up; p1 skipped; p2 refused
    kept = [p for p in out.glob("batch_info.*.json")]
    assert len(kept) == 1 and json.loads(kept[0].read_text())["started_utc"] == first["started_utc"]
    calls = []
    assert mb.run_batch(args(inp, out, "--tier", "basic", "--force"), fake_parse_factory(calls), fake_export,
                        FakeSampler(), env_info=False) == 0
    assert calls == [("p1.pdf", "basic", ""), ("p2.pdf", "basic", "")]  # --force redoes finished ones too


def test_mineru_batch_page_range_or_tier_change_is_not_done(tmp_path):
    inp = make_pdfs(tmp_path / "in", ["p1.pdf"])
    out = tmp_path / "out"
    assert mb.run_batch(args(inp, out, "--tier", "basic", "--label", "x"), fake_parse_factory([]), fake_export,
                        FakeSampler(), env_info=False) == 0
    folder = out / "p1" / "x"
    sha = hashlib.sha256((inp / "p1.pdf").read_bytes()).hexdigest()
    assert mb.is_done(folder, sha, "basic", "")
    assert not mb.is_done(folder, sha, "basic", "1-2")
    assert not mb.is_done(folder, sha, "standard", "")
    assert not mb.is_done(folder, "0" * 64, "basic", "")
    (inp / "p1.pdf").write_bytes(b"%PDF changed")
    calls = []
    # same folder, new input bytes: not finished and not empty -> refused, never silently overwritten
    assert mb.run_batch(args(inp, out, "--tier", "basic", "--label", "x"), fake_parse_factory(calls), fake_export,
                        FakeSampler(), env_info=False) == 2
    assert calls == []


def test_mineru_batch_force_clears_only_known_files(tmp_path):
    inp = make_pdfs(tmp_path / "in", ["p1.pdf"])
    out = tmp_path / "out"
    folder = out / "p1" / "basic"
    folder.mkdir(parents=True)
    (folder / "markdown.md").write_text("old")
    (folder / "images").mkdir()
    (folder / "images" / "old.jpg").write_bytes(b"x")
    (folder / "p1.mineru.zip").write_bytes(b"z")
    mb.clear_known(folder)
    assert sorted(p.name for p in folder.iterdir()) == []
    (folder / "markdown.md").write_text("old")
    (folder / "my_notes.txt").write_text("keep me")
    calls = []
    assert mb.run_batch(args(inp, out, "--tier", "basic", "--force"), fake_parse_factory(calls), fake_export,
                        FakeSampler(), env_info=False) == 2
    assert calls == [] and (folder / "my_notes.txt").read_text() == "keep me"
    b = json.loads((out / "batch_info.json").read_text())
    assert b["papers"][0]["status"] == "refused_nonempty" and "my_notes.txt" in b["papers"][0]["reason"]


def test_mineru_batch_keep_zip_and_no_warmup(tmp_path):
    inp = make_pdfs(tmp_path / "in", ["p1.pdf", "p2.pdf"])
    out = tmp_path / "out"
    calls = []
    assert mb.run_batch(args(inp, out, "--tier", "standard", "--keep-zip", "--no-warmup"), fake_parse_factory(calls),
                        fake_export, FakeSampler(), env_info=False) == 0
    assert calls[0] == ("p1.pdf", "standard", "")
    r1 = json.loads((out / "p1" / "standard" / "run_info.json").read_text())
    r2 = json.loads((out / "p2" / "standard" / "run_info.json").read_text())
    assert r1["engine_already_started"] is False and r2["engine_already_started"] is True
    assert "p1.mineru.zip" in r1["files"]
    assert json.loads((out / "batch_info.json").read_text())["warmup"] is None


def test_mineru_batch_empty_input_is_usage_error(tmp_path):
    (tmp_path / "in").mkdir()
    assert mb.run_batch(args(tmp_path / "in", tmp_path / "out"), fake_parse_factory([]), fake_export, FakeSampler(),
                        env_info=False) == 1
    assert mb.main(["--input", str(tmp_path / "nope"), "--output", str(tmp_path / "out")]) == 1


@pytest.mark.parametrize("member", ["../evil.txt", "/abs.txt", "a/../../evil.txt", "c:evil.txt",
                                    pytest.param("a\\b.txt", marks=pytest.mark.skipif(
                                        os.sep == "\\", reason="zipfile on Windows stores and reads a backslash as '/' "
                                        "(a/b.txt, inside the folder): the name never reaches safe_extract"))])
def test_mineru_batch_safe_extract_refuses_unsafe_members(tmp_path, member):
    zp = tmp_path / "x.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("ok.md", "fine")
        z.writestr(member, "bad")
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ValueError):
        mb.safe_extract(zp, dest)
    assert list(dest.iterdir()) == []  # nothing is written when any member is unsafe


def test_mineru_batch_safe_extract_refuses_symlinks_and_extracts_tree(tmp_path):
    zp = tmp_path / "s.zip"
    with zipfile.ZipFile(zp, "w") as z:
        info = zipfile.ZipInfo("link")
        info.external_attr = (0o120777 << 16)
        z.writestr(info, "/etc/passwd")
    with pytest.raises(ValueError, match="symlink"):
        mb.safe_extract(zp, tmp_path)
    zp2 = tmp_path / "t.zip"
    with zipfile.ZipFile(zp2, "w") as z:
        z.writestr("markdown.md", "# t")
        z.writestr("images/page_0_table_1.jpg", b"j")
    out = tmp_path / "o"
    out.mkdir()
    assert sorted(mb.safe_extract(zp2, out)) == ["images/page_0_table_1.jpg", "markdown.md"]
    assert (out / "images" / "page_0_table_1.jpg").read_bytes() == b"j"


def test_mineru_batch_model_hash_matches_lock_algorithm(tmp_path):
    base = tmp_path / "models"
    (base / "RepoB" / "sub").mkdir(parents=True)
    (base / "RepoA").mkdir(parents=True)
    (base / "RepoB" / "sub" / "w.bin").write_bytes(b"bbb")
    (base / "RepoB" / "config.json").write_bytes(b"{}")
    (base / "RepoA" / ".mineru_complete").write_bytes(b"")
    got = mb.hash_model_tree(base, [("RepoB", "modelscope:x/B"), ("RepoA", "modelscope:x/A"), ("Absent", "-")])
    # install_mineru.sh step 'lock': repos in name order, files in path order, '<rel> <sha256>\n' into one sha256
    h = hashlib.sha256()
    for rel in ("RepoA/.mineru_complete", "RepoB/config.json", "RepoB/sub/w.bin"):
        h.update(f"{rel} {hashlib.sha256((base / rel).read_bytes()).hexdigest()}\n".encode())
    assert got["model_files_sha256"] == h.hexdigest()
    assert set(got["repos"]) == {"RepoA", "RepoB"} and got["repos"]["RepoB"]["files"] == 2


def test_mineru_batch_block_counts():
    assert mb.block_counts([{"type": "text"}, {"type": "text"}, {"type": "table"}, "junk"]) == \
        {"None": 1, "table": 1, "text": 2}
    assert mb.block_counts(None) == {}
