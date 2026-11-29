"""Frozen session prompts of S9 (card, fills, impl, repair; card_repair), pinned by prompts.sha256.

    load(name) -> str                       the template (refused when it differs from prompts.sha256)
    placeholders(name) -> [name]            the {{name}} fields the runner must supply
    render(name, values, forbidden_numbers=()) -> str
    template_for(stage, round_k) -> name    the template a session renders (card_repair for a card round k >= 1)
    check_frozen() / frozen() / sha256(name)

Templates (TEMPLATES: the four stages plus card_repair) and their placeholders:
    card         paper_id, time_budget
    card_repair  paper_id, time_budget, round, feedback_file, card_task_file   (session --stage card --round k: the
                 reviewer rejected the card; feedback/card_r<k>.json holds the trusted check's findings and the
                 reviewer's notes, s9_design R3)
    fills        paper_id, time_budget, validator
    impl         paper_id, time_budget, components, card_sha256
    repair       paper_id, time_budget, round, feedback_file, impl_task_file
The templates hold no paper numbers (tests: no numeric token other than '0').  render() refuses missing or unknown
values, and with forbidden_numbers (e.g. the paper's printed results) refuses a rendered prompt that contains one
of them.  Changing a template needs a new prompts.sha256 and a new pin in tests/test_repro_schema.py.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, Mapping

HERE = Path(__file__).resolve().parent
STAGES = ("card", "fills", "impl", "repair")
TEMPLATES = STAGES + ("card_repair",)         # card_repair: a card session of round k >= 1 (template_for)
SHA_FILE = HERE / "prompts.sha256"
_PH = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_NUM = re.compile(r"(?<![A-Za-z_\d.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


class PromptNotFrozen(RuntimeError):
    pass


def path(stage: str) -> Path:
    if stage not in TEMPLATES:
        raise KeyError(f"unknown prompt {stage!r}; templates {TEMPLATES}")
    return HERE / f"{stage}.txt"


def template_for(stage: str, round_k=None) -> str:
    """The template a session of `stage` renders: card_repair for a card repair round (round_k >= 1), else the
    stage's own template (a repair round of the implementation has its own stage, repair)."""
    if stage not in STAGES:
        raise KeyError(f"unknown stage {stage!r}; stages {STAGES}")
    return "card_repair" if stage == "card" and round_k else stage


def sha256(stage: str) -> str:
    return hashlib.sha256(path(stage).read_bytes()).hexdigest()


def frozen() -> dict:
    """{file name: sha256} from prompts.sha256."""
    out = {}
    for line in SHA_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, _, name = line.partition("  ")
            out[name.strip()] = h.strip()
    return out


def check_frozen() -> dict:
    fz = frozen()
    for st in TEMPLATES:
        name = f"{st}.txt"
        if fz.get(name) != sha256(st):
            raise PromptNotFrozen(f"prompt {name} is not frozen (prompts.sha256 differs)")
    return fz


def load(stage: str) -> str:
    fz = frozen()
    if fz.get(f"{stage}.txt") != sha256(stage):
        raise PromptNotFrozen(f"prompt {stage}.txt is not frozen (prompts.sha256 differs)")
    return path(stage).read_text(encoding="utf-8")


def placeholders(stage: str) -> list:
    return sorted(set(_PH.findall(path(stage).read_text(encoding="utf-8"))))


def numbers_in(text: str) -> list:
    return [m.group(0) for m in _NUM.finditer(text)]


def render(stage: str, values: Mapping, forbidden_numbers: Iterable = ()) -> str:
    text = load(stage)
    need = set(_PH.findall(text))
    got = set(values)
    if need - got or got - need:
        raise KeyError(f"{stage}: missing values {sorted(need - got)}, unknown values {sorted(got - need)}")
    out = _PH.sub(lambda m: str(values[m.group(1)]), text)
    bad = []
    forb = [float(v) for v in forbidden_numbers]
    if forb:
        for tok in numbers_in(out):
            try:
                v = abs(float(tok))
            except ValueError:
                continue
            if any(abs(v - abs(f)) <= 1e-9 * max(abs(f), 1e-300) for f in forb):
                bad.append(tok)
    if bad:
        raise ValueError(f"{stage}: the rendered prompt contains printed values {sorted(set(bad))}")
    return out
