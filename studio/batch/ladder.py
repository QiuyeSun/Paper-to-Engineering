"""Shared rule for which ladder round is a paper's result."""


def pick_best(rounds):
    """Best round from re-scored rounds [(history_entry, score_dict), ...] in ladder order.
    Same rule as stage_reproduce: the first round that passes is the result (the ladder stops there),
    so after a re-score the earliest passing round wins; with no pass, the highest score (ties: earliest)."""
    best = None
    for h, sc in rounds:
        cand = {"tag": h["tag"], "tier": h["tier"], "score": sc["score"], "verdict": sc["verdict"],
                "n_ok": sc["n_ok"], "n": sc["n_targets"]}
        if sc["verdict"] == "reproduced":
            return cand
        if best is None or sc["score"] > best["score"]:
            best = cand
    return best
