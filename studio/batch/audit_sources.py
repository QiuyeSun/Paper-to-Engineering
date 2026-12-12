"""Independent source audit of refined reproductions: is every result curve computed by the code, or drawn after the original?

  python studio/batch/audit_sources.py --raw <collected folders> --out <batch_runs>/curation_v2/provenance [--jobs 5] [KEY ...]

One read-only Codex session per paper judges the code, not the notes.  Papers whose accepted charts all have a verdict are
skipped as long as the code and the accepted data are the ones that were judged (fingerprints in the verdict file).
tools/collect_refined.py shows no chart without a valid verdict and none that is traced or fitted with many free numbers."""
import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROMPT = '''You are an adversarial auditor. The folder holds one reproduction of a published paper: `code/` (entry `code/run.py`), `best/best.json` (accepted charts, `map` gives the chart id, its series and the claimed source of each), `figures/*.csv`, `NOTES.md`. The public rule: every plotted RESULT curve must come out of a simulation in this code. Tracing or digitising the published result curves is forbidden. Using values printed in the paper as inputs is allowed (parameters, load profiles, boundary conditions), also when an INPUT profile was read off an input chart, if declared. Calibrating a few physical parameters is allowed if declared.
Read all the code. For each accepted chart decide:
- "simulation": the result series follow from solving the model;
- "calibrated": solved by the model, but with parameters tuned so that the curve matches the published one; say how many free numbers were tuned;
- "input_only": the chart only shows inputs;
- "traced": some result series is hard-coded, read from a table of published results, or produced by an ad-hoc function (added sine, residual correction, per-point offsets, interpolation through read-off result points, noise shaped after the original, so many tuned weights that the result is in effect a fit of the published curve) rather than by the model.
Look for: long literal arrays, small JSON/CSV data tables, `interp` over read-off points, offsets or gains applied after solving, per-curve correction factors, seeds selected by comparing with the original, text such as "digitised", "read from figure". Judge the code, not the claims in NOTES.md. An input profile derived backwards from a published RESULT curve counts as "traced" for that result.
Answer with JSON only: {"charts":[{"id":"","verdict":"simulation|calibrated|input_only|traced","free":0,"evidence":"file:line and one sentence"}],"summary":"one sentence"}'''
VERDICTS = ("simulation", "calibrated", "input_only", "traced")
MAX_FREE = 20  # tuned numbers behind one chart; above this the chart is in effect a fit of the published curve


def sha(*parts):
    h = hashlib.sha256()
    for b in parts:
        h.update(len(b).to_bytes(8, "big") + b)
    return h.hexdigest()


def code_sha(d):
    """Fingerprint of code/ without checks.py, which the later evaluation step adds."""
    fs = [f for f in sorted((d / "code").rglob("*")) if f.is_file() and "__pycache__" not in f.parts and f.name not in ("checks.py", ".DS_Store")]
    return sha(*[x for f in fs for x in (f.relative_to(d / "code").as_posix().encode(), f.read_bytes())])


def data_sha(d, chart_map):
    f = d / "best/figures" / Path(str(chart_map.get("data"))).name
    return sha(f.read_bytes()) if f.is_file() else None


def valid(c):
    """A verdict that can be relied on: a known kind and a whole number of tuned parameters."""
    n = c.get("free") if isinstance(c, dict) else None
    return isinstance(c, dict) and c.get("verdict") in VERDICTS and isinstance(n, int) and not isinstance(n, bool) and n >= 0


def shown(c):
    """Verdicts under which a chart may be published (input_only is kept but not counted as a reproduced chart)."""
    return valid(c) and c["verdict"] != "traced" and c["free"] <= MAX_FREE


def verdicts(file, d):
    """{chart id: verdict} of a paper, only those given for exactly this code and this accepted data."""
    try:
        j = json.loads(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(j, dict) or j.get("code") != code_sha(d):
        return {}
    maps = {v["map"]["id"]: v["map"] for v in best(d).values()}
    return {c["id"]: c for c in j.get("charts") or [] if valid(c) and c.get("id") in maps and c.get("data") == data_sha(d, maps[c["id"]])}


def best(d):
    return {o: v for o, v in json.loads((d / "best/best.json").read_text(encoding="utf-8")).items() if v.get("pass")}


def publish(f, text):
    t = f.with_name(f.name + ".tmp")
    t.write_text(text, encoding="utf-8")
    os.replace(t, f)


def accepted(d):
    return {v["map"]["id"] for v in best(d).values()}


def audit(d, out, effort):
    ids, o = accepted(d), out / f"{d.name}.json"
    if ids <= set(verdicts(o, d)):
        return
    code, maps = code_sha(d), {v["map"]["id"]: v["map"] for v in best(d).values()}
    data = {i: data_sha(d, m) for i, m in maps.items()}
    reply = out / f"{d.name}.reply.txt"
    reply.unlink(missing_ok=True)
    try:
        with open(out / f"{d.name}.log", "w") as log:
            rc = run(d, ids, reply, effort, log)
    except subprocess.TimeoutExpired:
        rc = "timeout"
    if rc != 0:
        print(d.name, "no verdict, exit", rc, flush=True)
        return
    s = reply.read_text() if reply.is_file() else ""
    try:
        j = json.loads(s[s.index("{"):s.rindex("}") + 1])
        j["charts"] = [dict(c, data=data[c["id"]]) for c in j["charts"] if valid(c) and c.get("id") in ids]
    except (ValueError, KeyError, TypeError):
        print(d.name, "no verdict", flush=True)
        return
    if code != code_sha(d):
        print(d.name, "no verdict, the code changed meanwhile", flush=True)
        return
    publish(o, json.dumps(dict(j, code=code), ensure_ascii=False, indent=1))
    print(d.name, dict(Counter(c["verdict"] for c in j["charts"])), "missing:", sorted(ids - {c["id"] for c in j["charts"]}), flush=True)


def run(d, ids, reply, effort, log):
    return subprocess.run(["codex", "exec", "-m", "gpt-6.3-astra", "-c", f'model_reasoning_effort="{effort}"', "-s", "read-only", "--skip-git-repo-check",
                        "-C", str(d), "-o", str(reply), PROMPT + "\nCharts: " + ", ".join(sorted(ids))], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=2400).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--jobs", type=int, default=5)
    ap.add_argument("--effort", default="medium")
    ap.add_argument("keys", nargs="*")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    ds = [p.parents[1] for p in sorted(a.raw.glob("*/*/best/best.json")) if not a.keys or p.parents[1].name in a.keys]
    ds = [d for d in ds if (d / "refine_status.json").is_file() and json.loads((d / "refine_status.json").read_text()).get("state") == "done" and accepted(d)]
    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(lambda d: audit(d, a.out, a.effort), ds))


if __name__ == "__main__":
    main()
