"""Text normalization, WER/CER, word-timing error and clustered bootstrap.

No external dependencies beyond numpy so the metrics are easy to test and to
reuse from the analysis script. Normalization is language-neutral (Unicode
case-folding plus punctuation/symbol removal) because the evaluation set is
multilingual; English-only normalizers would distort German/French/Spanish WER.
"""
from __future__ import annotations

import unicodedata
from difflib import SequenceMatcher

import numpy as np


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text)).casefold()
    # Drop punctuation and symbols (categories P* and S*), keep letters,
    # digits and combining marks so accented words stay intact.
    kept = [" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in text]
    return " ".join("".join(kept).split())


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def edit_counts(ref: list, hyp: list) -> dict:
    """Levenshtein alignment counts: substitutions, deletions, insertions, hits."""
    n, m = len(ref), len(hyp)
    # dp[i][j] = (cost, S, D, I) for ref[:i] vs hyp[:j]
    prev = [(j, 0, 0, j) for j in range(m + 1)]
    for i in range(1, n + 1):
        cur = [(i, 0, i, 0)] + [None] * m
        for j in range(1, m + 1):
            if ref[i - 1] == hyp[j - 1]:
                cur[j] = prev[j - 1]
                continue
            sub, dele, ins = prev[j - 1], prev[j], cur[j - 1]
            best = min(
                (sub[0] + 1, sub[1] + 1, sub[2], sub[3]),
                (dele[0] + 1, dele[1], dele[2] + 1, dele[3]),
                (ins[0] + 1, ins[1], ins[2], ins[3] + 1),
            )
            cur[j] = best
        prev = cur
    _, s, d, ins = prev[m]
    return {"S": s, "D": d, "I": ins, "N": n, "hits": n - s - d}


def wer_counts(reference: str, hypothesis: str) -> dict | None:
    ref = tokens(reference)
    if not ref:
        return None
    c = edit_counts(ref, tokens(hypothesis))
    c["wer"] = (c["S"] + c["D"] + c["I"]) / c["N"]
    # Character error rate over the normalized strings without spaces.
    rc, hc = list("".join(ref)), list("".join(tokens(hypothesis)))
    cc = edit_counts(rc, hc)
    c["char_errors"] = cc["S"] + cc["D"] + cc["I"]
    c["char_N"] = cc["N"]
    c["cer"] = c["char_errors"] / max(cc["N"], 1)
    return c


def _expand(words: list[dict]) -> list[tuple[str, float, float]]:
    """Normalize timed words; a word that normalizes to several tokens keeps its timing."""
    out = []
    for w in words:
        for tok in tokens(w["word"]):
            out.append((tok, float(w["start"]), float(w["end"])))
    return out


def timing_errors(ref_words: list[dict], hyp_words: list[dict],
                  tolerance: float = 0.3) -> dict:
    """Onset error on reference words that the hypothesis transcribed correctly.

    Words are paired only where the normalized text matches inside the
    SequenceMatcher alignment, so timing is never scored on a wrong word.
    `timed_within_tol` counts reference words that were both recognized and
    placed within `tolerance` seconds: the share of words a user would not
    need to touch in the timing editor.
    """
    ref, hyp = _expand(ref_words), _expand(hyp_words)
    sm = SequenceMatcher(None, [t for t, _, _ in ref], [t for t, _, _ in hyp], autojunk=False)
    errs = []
    for block in sm.get_matching_blocks():
        for k in range(block.size):
            errs.append(abs(hyp[block.b + k][1] - ref[block.a + k][1]))
    errs_arr = np.asarray(errs, dtype=float)
    return {
        "ref_words": len(ref),
        "matched_words": len(errs),
        "onset_abs_err_sum": float(errs_arr.sum()),
        "timed_within_tol": int((errs_arr <= tolerance).sum()),
        "onset_errors": [round(e, 3) for e in errs],
    }


def clustered_bootstrap(df, cluster_col: str, a_err: str, a_n: str, b_err: str, b_n: str,
                        reps: int = 10_000, seed: int = 42) -> dict:
    """Paired, cluster-resampled difference in pooled error rate (A minus B).

    Clips from the same song are correlated (same singer, mix and language),
    exactly like clips from one speaker, so songs are resampled rather than
    clips. Positive difference means B has the lower error.
    """
    rng = np.random.default_rng(seed)
    g = df.groupby(cluster_col)[[a_err, a_n, b_err, b_n]].sum()
    arr = g.to_numpy(dtype=float)
    idx = rng.integers(0, len(arr), size=(reps, len(arr)))
    sums = arr[idx].sum(axis=1)
    diff = sums[:, 0] / sums[:, 1] - sums[:, 2] / sums[:, 3]
    lo, hi = np.quantile(diff, [0.025, 0.975])
    point = arr[:, 0].sum() / arr[:, 1].sum() - arr[:, 2].sum() / arr[:, 3].sum()
    return {"difference": float(point), "ci_2_5": float(lo), "ci_97_5": float(hi),
            "prob_b_better": float((diff > 0).mean()), "clusters": int(len(arr))}
