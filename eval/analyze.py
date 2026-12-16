"""Summarize ASR grid results: leaderboard, per-language breakdown and a
song-clustered bootstrap of the best configuration against production.

    python -m eval.analyze [--in_dir eval/results] [--out_dir eval/analysis]

Ranking uses corpus WER (pooled errors / pooled reference words), with the
share of reference words both recognized and timed within 0.3 s reported
alongside, since that is what decides how much a user edits by hand. Only
configurations that scored every clip are ranked, so partial runs cannot win
on an easier subset.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.metrics import clustered_bootstrap  # noqa: E402


def load_results(in_dir: Path) -> pd.DataFrame:
    rows = []
    for path in sorted(in_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            for n, line in enumerate(f):
                if line.strip():
                    r = json.loads(line)
                    r["_order"] = (path.name, n)
                    rows.append(r)
    if not rows:
        raise SystemExit(f"No results in {in_dir}")
    df = pd.DataFrame(rows)
    df = df[df["error"].isna() & df["N"].notna()]
    # A clip retried after a failure appears twice; keep the latest success.
    df = df.sort_values("_order").drop_duplicates(["config_id", "clip_id"], keep="last")
    df["word_errors"] = df["S"] + df["D"] + df["I"]
    df["untimed"] = df["ref_words"] - df["timed_within_tol"]
    return df


def summarize(g: pd.DataFrame) -> pd.Series:
    return pd.Series({
        "clips": len(g),
        "songs": g["song_id"].nunique(),
        "corpus_wer": g["word_errors"].sum() / g["N"].sum(),
        "corpus_cer": g["char_errors"].sum() / g["char_N"].sum(),
        "mean_clip_wer": g["wer"].mean(),
        "timed_within_0.3s": g["timed_within_tol"].sum() / g["ref_words"].sum(),
        "mean_onset_err_s": g["onset_abs_err_sum"].sum() / max(g["matched_words"].sum(), 1),
        "S": int(g["S"].sum()), "D": int(g["D"].sum()), "I": int(g["I"].sum()),
        "ref_words": int(g["N"].sum()),
        "seconds_per_clip": g["elapsed_s"].mean(),
    })


def label(df: pd.DataFrame, cid: str) -> str:
    r = df[df.config_id == cid].iloc[0]
    cfg = r["config"]
    if cfg.get("preset"):
        desc = cfg["preset"]
    else:
        t = "fallback" if len(cfg["temperature"]) > 1 else "greedy-T0"
        vad = "lenient" if cfg.get("vad_parameters") else ("default" if cfg["vad_filter"] else "off")
        desc = f"beam={cfg['beam_size']} temp={t} vad={vad} lang_hint={cfg['language_hint']}"
    return f"{r['model_size']}/{r['input']} {desc}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--in_dir", type=Path, default=Path("eval/results"))
    p.add_argument("--out_dir", type=Path, default=Path("eval/analysis"))
    p.add_argument("--bootstrap_reps", type=int, default=10_000)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args(argv)

    df = load_results(args.in_dir)
    n_clips = df["clip_id"].nunique()
    board = df.groupby("config_id").apply(summarize, include_groups=False)
    board["complete"] = board["clips"] == n_clips
    board["setting"] = [label(df, c) for c in board.index]
    # decode_id is what `asr_grid --decode_id` takes for stage-2 runs.
    board["decode_id"] = [df[df.config_id == c].iloc[0].get("decode_id") for c in board.index]
    board = board.sort_values(["complete", "corpus_wer"], ascending=[False, True])
    board.insert(0, "rank", range(1, len(board) + 1))
    args.out_dir.mkdir(parents=True, exist_ok=True)
    board.to_csv(args.out_dir / "leaderboard.csv")

    complete = board[board["complete"]]
    if complete.empty:
        raise SystemExit("No configuration has scored every clip yet")
    best = complete.index[0]
    prod = [c for c in board.index if df[df.config_id == c].iloc[0]["config"].get("preset") == "production"]
    prod = prod[0] if prod else None

    compare = [c for c in dict.fromkeys([best, prod]) if c]
    by_lang = (df[df.config_id.isin(compare)]
               .groupby(["config_id", "language"]).apply(summarize, include_groups=False)
               .reset_index())
    by_lang["setting"] = by_lang["config_id"].map(lambda c: label(df, c))
    by_lang.to_csv(args.out_dir / "by_language.csv", index=False)

    lines = ["# Whisper decoding grid", "",
             f"{n_clips} clips from {df['song_id'].nunique()} songs; "
             f"{len(complete)} of {len(board)} configurations complete.", "",
             "| rank | setting | decode_id | corpus WER | CER | timed ≤0.3 s | onset err (s) | s/clip |",
             "|---|---|---|---|---|---|---|---|"]
    for cid, r in board.head(10).iterrows():
        lines.append(f"| {r['rank']} | {r['setting']}{'' if r['complete'] else ' (partial)'} | {r['decode_id']} | "
                     f"{r['corpus_wer']:.2%} | {r['corpus_cer']:.2%} | {r['timed_within_0.3s']:.2%} | "
                     f"{r['mean_onset_err_s']:.3f} | {r['seconds_per_clip']:.1f} |")
    wer = None
    if prod and prod != best and board.loc[prod, "complete"]:
        cols = ["clip_id", "word_errors", "N", "untimed", "ref_words"]
        pair = df.loc[df.config_id == prod, cols + ["song_id"]].merge(
            df.loc[df.config_id == best, cols], on="clip_id", suffixes=("", "_best"))
        wer = clustered_bootstrap(pair, "song_id", "word_errors", "N", "word_errors_best", "N_best",
                                  args.bootstrap_reps, args.seed)
        tim = clustered_bootstrap(pair, "song_id", "untimed", "ref_words", "untimed_best", "ref_words_best",
                                  args.bootstrap_reps, args.seed)
        clip_better = int((pair["word_errors_best"] / pair["N_best"] < pair["word_errors"] / pair["N"]).sum())
        clip_worse = int((pair["word_errors_best"] / pair["N_best"] > pair["word_errors"] / pair["N"]).sum())
        lines += ["", "## Best vs production (song-clustered paired bootstrap, 95% CI)", "",
                  f"- WER reduction: {wer['difference']:.2%} points "
                  f"[{wer['ci_2_5']:.2%}, {wer['ci_97_5']:.2%}], P(best better) = {wer['prob_b_better']:.3f}, "
                  f"{wer['clusters']} songs",
                  f"- Untimed-word reduction: {tim['difference']:.2%} points "
                  f"[{tim['ci_2_5']:.2%}, {tim['ci_97_5']:.2%}], P(best better) = {tim['prob_b_better']:.3f}",
                  f"- Clips: best better on {clip_better}, worse on {clip_worse}, "
                  f"tied on {len(pair) - clip_better - clip_worse}"]
        json.dump({"wer": wer, "untimed": tim}, open(args.out_dir / "bootstrap.json", "w"), indent=2)
    cfg = dict(df[df.config_id == best].iloc[0]["config"])
    hint = cfg.pop("language_hint", None)
    significant = wer is not None and wer["ci_2_5"] > 0
    if cfg.get("preset") == "production":
        lines += ["", "Production settings are already the best complete configuration; "
                  "nothing to change."]
    elif not significant:
        lines += ["", "## Verdict", "",
                  "The top configuration is not reliably better than production (the 95% CI of the "
                  "WER difference includes zero). Keep the current settings; look for gains "
                  "elsewhere (model size, vocal separation).",
                  "", f"Top configuration, for reference: `{cfg!r}`, language hint: {bool(hint)}"]
    else:
        model_size = df[df.config_id == best].iloc[0]["model_size"]
        lines += ["", "## To ship the winner", "",
                  "Set in `shared/alignment_v7.py`:", "", "```python",
                  f"MODEL_SIZE={model_size!r}",
                  f"PRODUCTION_DECODE={cfg!r}", "```"]
        if hint:
            lines.append("\nThe winner passes the song language to Whisper: make the language "
                         "field more prominent in the app.")
    (args.out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
