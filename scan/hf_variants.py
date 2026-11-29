"""heat_failures: apply a named numerical / model-handling variant to the MAIN.m of a DERIVED-LEGACY-INJECT
scratch copy (built by build_entry_cli.py, which asserts MAIN.m == legacy before this runs).

usage: python -I hf_variants.py <scratch MAIN.m> <variant> <MOD_NOTE.txt>

Every edit is an exact regex replacement that must match exactly once (else abort). MOD_NOTE.txt records the
variant label, the derived-case classification and a unified diff. Variants (comma-free names):
  a      none                         unmodified engine (DERIVED-LEGACY-INJECT only)
  ai     INSTR_H                      instrumentation only (records; must be bitwise-neutral)
  b      INSTR_H + REV                N04 reversal-consistency patch (audit/demo N04 MOD_NOTE, L163)  numerical_change
  bt     INSTR_H + REV + TIGHT_H      as b, heat tol 1e-9, cap 1000                                    numerical_change
  at     INSTR_H + TIGHT_H            unpatched, heat tol 1e-9, cap 1000                               numerical_change
  zg     INSTR_H + REV + ZG           as b + zero-flow guard (|m|<1e-3 t/h treated as stagnant)      numerical_change + model_handling
  zgt    INSTR_H + REV + ZG + TIGHT_H                                                                 numerical_change + model_handling
REV is byte-identical to the N04 edit in audit/demo/experiments/runs/make_variants.py (REV_FIX).
ZG (model handling for zero-flow pipes, given powers untouched): where |m| < 1e-3 t/h the conductance uses
m = 1e-3 (finite G instead of 1/(S*0)) and the temperature factor uses m = 1e-3 (Fai = exp(-c/(2.78e-4)) ~ 0,
the m -> 0+ limit: stagnant water carries no enthalpy). For |m| >= 1e-3 both expressions are unchanged.
"""
import difflib
import re
import sys

M_INSTR_H = [
    (r"(?m)^(    Y_H=AR_H\*G_H\*AR_H';)$",
     r"\1 rc_YH(Iter_H)=rcond(Y_H); nrevH(Iter_H)=sum(Rfn_H~=fn_H); minG_H(Iter_H)=min(diag(G_H)); nnegm_H(Iter_H)=sum(m_pipeH<0);"),
    (r"(?m)^(    dts_H=Cs_H\\dTs_H;)$", r"\1 rc_Cs(Iter_H)=rcond(Cs_H); rc_Cr(Iter_H)=rcond(Cr_H);"),
    (r"(?m)^(    MAX_mERROR_H=max\(dm_H\);)$", r"\1 hist_dmH(Iter_H)=MAX_mERROR_H; maxFai_H(Iter_H)=max(Fai_H);"),
]
M_REV = [(r"(?m)^(            Rtn_H\(i\) = Nfn_H\(i\);)$",
          r"\1 m_pipeH(i) = -m_pipeH(i); m0_H(i) = -m0_H(i); % [AUDIT-MOD] express flow in new orientation")]
M_TIGHT_H = [(r"(?m)^Tol_ERROR_H=0\.01;", "Tol_ERROR_H=1e-9;"),
             (r"(?m)^for Iter_H=1:100$", "for Iter_H=1:1000")]
M_ZG = [
    (r"(?m)^(        )G_H\(i,i\)=1/\(S_H\(i, 1\)\*\(m_pipeH\(i,1\)\)\);",
     r"\1G_H(i,i)=1/(S_H(i, 1)*(m_pipeH(i,1)+(abs(m_pipeH(i,1))<1e-3)*(1e-3-m_pipeH(i,1)))); % [HF-MOD ZG] zero-flow guard"),
    (r"(?m)^(        )fai_H\(i\)=-U_H\(i\)\*pi\*D_H\(i\)/1000\*L_H\(i\)/\(cp\*1000\)/\(m_pipeH\(i\)\*0\.278\);",
     r"\1fai_H(i)=-U_H(i)*pi*D_H(i)/1000*L_H(i)/(cp*1000)/((m_pipeH(i)+(abs(m_pipeH(i))<1e-3)*(1e-3-m_pipeH(i)))*0.278); % [HF-MOD ZG]"),
]
# ZG2 = ZG + stagnant pipes (|m| < 1e-3 t/h) keep their orientation (no flip on roundoff-signed ~0 flows) and get
# zero weight in the supply/return mixing rows (stagnant water carries no enthalpy). All-stagnant mixing rows then
# fall into MAIN.m's own non-mix branch (Cs/Cr(i,i)==0 -> 1, -Fai), i.e. T -> Ta. Six weight sites edited.
M_ZG2 = M_ZG + [
    (r"(?m)^(        )if m_pipeH\(i\)<0$", r"\1if m_pipeH(i)<-1e-3 % [HF-MOD ZG2] stagnant pipes keep orientation"),
    (r"(?m)^(        Fai_H\(i\)=exp\(fai_H\(i\)\);)%$", r"\1 mw_H(i)=m_pipeH(i)*(abs(m_pipeH(i))>=1e-3); % [HF-MOD ZG2] mixing weight"),
]
M_ZG2_WEIGHTS = (r"m_pipeH\(k\)\*0\.278", "mw_H(k)*0.278", 6)
# ZG3 = ZG2 with |m| as mixing weight (iterates whose flow is negative in the not-yet-updated orientation no longer
# cancel inside a pass-through "mixing" row; at a fixed point no current-orientation flow is negative, so the
# fixed point is unchanged). Applied by replacing the ZG2 weight definition.
M_ZG3 = [(p, r.replace("mw_H(i)=m_pipeH(i)*", "mw_H(i)=abs(m_pipeH(i))*").replace("ZG2] mixing weight", "ZG3] |m| mixing weight"))
         if "mw_H" in r else (p, r) for p, r in M_ZG2]
VARIANTS = {
    "zg2": (M_INSTR_H + M_REV + M_ZG2, "DERIVED-LEGACY-INJECT + N04 + zero-flow guard v2 (derived: numerical_change + model_handling)"),
    "zg2t": (M_INSTR_H + M_REV + M_ZG2 + M_TIGHT_H,
             "DERIVED-LEGACY-INJECT + N04 + zero-flow guard v2 + heat tol 1e-9 (derived: numerical_change + model_handling)"),
    "zg3": (M_INSTR_H + M_REV + M_ZG3, "DERIVED-LEGACY-INJECT + N04 + zero-flow guard v3 (derived: numerical_change + model_handling)"),
    "zg3t": (M_INSTR_H + M_REV + M_ZG3 + M_TIGHT_H,
             "DERIVED-LEGACY-INJECT + N04 + zero-flow guard v3 + heat tol 1e-9 (derived: numerical_change + model_handling)"),
    "a": ([], "DERIVED-LEGACY-INJECT (unmodified engine)"),
    "ai": (M_INSTR_H, "DERIVED-LEGACY-INJECT + instrumentation only (derived: instrumentation)"),
    "b": (M_INSTR_H + M_REV, "DERIVED-LEGACY-INJECT + N04 reversal patch (derived: numerical_change)"),
    "bt": (M_INSTR_H + M_REV + M_TIGHT_H, "DERIVED-LEGACY-INJECT + N04 + heat tol 1e-9 (derived: numerical_change)"),
    "at": (M_INSTR_H + M_TIGHT_H, "DERIVED-LEGACY-INJECT + heat tol 1e-9, unpatched (derived: numerical_change)"),
    "zg": (M_INSTR_H + M_REV + M_ZG, "DERIVED-LEGACY-INJECT + N04 + zero-flow guard (derived: numerical_change + model_handling)"),
    "zgt": (M_INSTR_H + M_REV + M_ZG + M_TIGHT_H,
            "DERIVED-LEGACY-INJECT + N04 + zero-flow guard + heat tol 1e-9 (derived: numerical_change + model_handling)"),
}


def main():
    path, var, note = sys.argv[1:4]
    mods, label = VARIANTS[var]
    old = open(path, encoding="utf-8", errors="surrogateescape").read()
    new = old
    for pat, rep in mods:
        new, n = re.subn(pat, rep, new)
        if n != 1:
            sys.exit(f"variant {var}: pattern {pat!r} matched {n} times")
    if var.startswith("zg2") or var.startswith("zg3"):
        pat, rep, cnt = M_ZG2_WEIGHTS
        new, n = re.subn(pat, rep, new)
        if n != cnt:
            sys.exit(f"variant {var}: weight pattern matched {n} times, expected {cnt}")
    if new != old:
        open(path, "w", encoding="utf-8", errors="surrogateescape").write(new)
    lines = [f"variant {var}: {label}",
             "STATUS: " + ("UNMODIFIED engine (injected inputs only)" if not mods else "MODIFIED COPY - derived case, not the legacy case"),
             "given powers / inputs: unchanged (only MAIN.m numerics edited)"]
    lines += list(difflib.unified_diff(old.splitlines(), new.splitlines(), "a/MAIN.m", "b/MAIN.m", n=0, lineterm=""))
    open(note, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("variant", var, "edits", len(mods))


if __name__ == "__main__":
    main()
