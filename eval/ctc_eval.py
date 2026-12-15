"""Score CTC forced alignment (shared/ctc_align.py) on the Whisper eval set.

Three ways of timing words, each scored against the JamendoLyrics word onsets:

* ``uniform``  - the app's old fallback for pasted lyrics: the clip split
  evenly across the words (shared.alignment_v7.approximate_alignment).
* ``lyrics``   - the correct lyrics force-aligned to the audio. This is the
  "user pastes or fixes the lyrics" path; WER is zero by construction, so only
  timing is compared.
* ``whisper``  - Whisper's own transcript (from an existing eval/results run,
  default: large-v3-turbo with production settings) re-timed by the aligner.
  Same words as Whisper, so any change in "timed within 0.3 s" is timing alone.
  This decides shared.alignment_v7.CTC_RETIME_WHISPER.

    python -m eval.ctc_eval [--limit_clips 10]
    python -m eval.ctc_eval --report_only

Results: eval/results_ctc/*.jsonl, summary: eval/analysis/ctc_summary.md.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.asr_grid import SongCache  # noqa: E402
from eval.metrics import clustered_bootstrap, timing_errors, wer_counts  # noqa: E402
from shared.alignment_v7 import CTC_MAX_SHIFT  # noqa: E402

MODES = ("uniform", "lyrics", "whisper")
# large-v3-turbo, beam 5, temperature fallback, VAD off, no language hint:
# identical to what the app runs (PRODUCTION_DECODE).
WHISPER_BASELINE = {"model_size": "large-v3-turbo", "decode_id": "596ad98060"}


def load_whisper_baseline(results_dir: Path, model_size: str, decode_id: str) -> pd.DataFrame:
    rows = []
    for path in sorted(results_dir.glob(f"whisper_{model_size}_mix_*.jsonl")):
        with path.open(encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("decode_id") == decode_id and r.get("error") is None:
                    rows.append(r)
    if not rows:
        raise SystemExit(f"No {model_size} results with decode_id {decode_id} in {results_dir}")
    return pd.DataFrame(rows).drop_duplicates("clip_id", keep="last").set_index("clip_id")


def done_clips(path: Path) -> set[str]:
    if not path.exists():
        return set()
    done = set()
    for line in path.open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("error") is None:
            done.add(r["clip_id"])
    return done


def make_aligner():
    from shared.audio import clip_audio, wav_bytes
    from shared.ctc_align import force_align

    cache = SongCache()

    def run(audio_path: Path, start: float, duration: float, text: str, language: str):
        y, sr = cache.get(audio_path)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_bytes(clip_audio(y, sr, start, duration), sr))
            path = f.name
        try:
            return force_align(path, text, language)
        finally:
            os.unlink(path)

    return run


def run_mode(mode: str, eval_df: pd.DataFrame, data_root: Path, out_dir: Path,
             baseline: pd.DataFrame | None, align=None) -> Path:
    from shared.alignment_v7 import approximate_alignment

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"ctc_{mode}.jsonl"
    done = done_clips(out_path)
    todo = eval_df[~eval_df.clip_id.isin(done)].sort_values(["song_id", "start"])
    print(f"[{mode}] {len(done)} done, {len(todo)} to do -> {out_path}", flush=True)
    started = time.time()
    with out_path.open("a", encoding="utf-8") as fh:
        for n, row in enumerate(todo.itertuples(index=False), 1):
            language = row.language if isinstance(row.language, str) else ""
            text = row.reference
            if mode == "whisper":
                text = baseline.loc[row.clip_id, "hypothesis"] if row.clip_id in baseline.index else ""
            t0, err, words = time.time(), None, []
            try:
                if mode == "uniform":
                    words = approximate_alignment(text, float(row.duration))
                elif text.strip():
                    words = align(data_root / row.rel_path, float(row.start), float(row.duration),
                                  text, language)
            except Exception as e:  # keep going; retried on the next run
                err = f"{type(e).__name__}: {e}"
            hypothesis = " ".join(w["word"] for w in words)
            rec = {"mode": mode, "clip_id": row.clip_id, "song_id": row.song_id,
                   "language": language, "reference": row.reference, "hypothesis": hypothesis,
                   "hyp_words": words, "elapsed_s": round(time.time() - t0, 3), "error": err}
            rec.update(wer_counts(row.reference, hypothesis) or {})
            rec.update(timing_errors(json.loads(row.ref_words), words))
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            if n % 10 == 0:
                print(f"  {n}/{len(todo)} ({n / max(time.time() - started, 1e-6):.2f} clip/s)", flush=True)
    return out_path


def guarded_frame(retimed: pd.DataFrame, baseline: pd.DataFrame, refs: dict) -> pd.DataFrame:
    """Apply the app's per-word shift guard to the re-timed results."""
    from shared.alignment_v7 import guard_retiming

    rows = []
    for row in retimed.to_dict("records"):
        words = guard_retiming(row["hyp_words"], baseline.loc[row["clip_id"], "hyp_words"])
        rows.append({**row, "hyp_words": words, **timing_errors(refs[row["clip_id"]], words)})
    return pd.DataFrame(rows)


def timing_summary(g: pd.DataFrame) -> pd.Series:
    return pd.Series({
        "clips": len(g),
        "timed_within_0.3s": g["timed_within_tol"].sum() / g["ref_words"].sum(),
        "mean_onset_err_s": g["onset_abs_err_sum"].sum() / max(g["matched_words"].sum(), 1),
        "median_onset_err_s": pd.Series([e for errs in g["onset_errors"] for e in errs]).abs().median(),
        "seconds_per_clip": g["elapsed_s"].mean(),
    })


def report(out_dir: Path, analysis_dir: Path, baseline: pd.DataFrame, reps: int, seed: int,
           eval_set: Path = Path("eval/eval_set.csv")) -> str:
    frames = {}
    for mode in MODES:
        path = out_dir / f"ctc_{mode}.jsonl"
        if path.exists():
            df = pd.read_json(path, lines=True)
            frames[mode] = df[df["error"].isna()].drop_duplicates("clip_id", keep="last")
    refs = {r.clip_id: json.loads(r.ref_words)
            for r in pd.read_csv(eval_set, keep_default_na=False).itertuples()}
    if "lyrics" in frames:
        frames["lyrics_guarded"] = guarded_frame(frames["lyrics"], baseline, refs)
    if "whisper" in frames:
        frames["guarded"] = guarded_frame(frames["whisper"], baseline, refs)
    base = baseline.reset_index()
    base = base[[c for c in ["clip_id", "song_id", "language", "timed_within_tol", "ref_words",
                             "onset_abs_err_sum", "matched_words", "onset_errors", "elapsed_s"]]]
    frames = {"whisper_only": base, **frames}
    common = set.intersection(*(set(f.clip_id) for f in frames.values()))
    frames = {k: f[f.clip_id.isin(common)] for k, f in frames.items()}
    labels = {"whisper_only": "Whisper turbo word timestamps (app today)",
              "uniform": "Pasted lyrics, evenly spaced (old fallback)",
              "lyrics": "Pasted lyrics, CTC forced-aligned",
              "lyrics_guarded": f"Pasted lyrics, CTC forced-aligned, ≤{CTC_MAX_SHIFT:g} s from Whisper (app)",
              "whisper": "Whisper turbo transcript, CTC re-timed",
              "guarded": f"Whisper turbo transcript, CTC re-timed, ≤{CTC_MAX_SHIFT:g} s shift (app)"}

    lines = ["# CTC forced alignment", "",
             f"{len(common)} clips from {frames['whisper_only'].song_id.nunique()} songs. "
             "Timed within 0.3 s = share of *reference* words that were output and whose onset "
             "is within 0.3 s of the annotation, so Whisper is also charged for words it missed.", "",
             "| method | timed ≤0.3 s | mean onset err (s) | median onset err (s) | s/clip |",
             "|---|---|---|---|---|"]
    table = {}
    for k, f in frames.items():
        s = timing_summary(f)
        table[k] = s
        lines.append(f"| {labels[k]} | {s['timed_within_0.3s']:.2%} | {s['mean_onset_err_s']:.3f} | "
                     f"{s['median_onset_err_s']:.3f} | {s['seconds_per_clip']:.1f} |")

    lines += ["", "## By language (timed ≤0.3 s)", "",
              "| language | " + " | ".join(labels[k] for k in frames) + " |",
              "|---|" + "---|" * len(frames)]
    for lang in sorted(frames["whisper_only"].language.unique()):
        cells = []
        for f in frames.values():
            g = f[f.language == lang]
            cells.append(f"{g.timed_within_tol.sum() / g.ref_words.sum():.2%}")
        lines.append(f"| {lang} | " + " | ".join(cells) + " |")

    boot = {}
    pairs = [("whisper_only", "lyrics"), ("uniform", "lyrics"), ("whisper_only", "whisper"),
             ("whisper_only", "guarded"), ("whisper", "guarded"), ("lyrics", "lyrics_guarded")]
    lines += ["", "## Paired comparisons (song-clustered bootstrap, 95% CI)", ""]
    for a, b in pairs:
        if a not in frames or b not in frames:
            continue
        cols = ["clip_id", "timed_within_tol", "ref_words"]
        pair = frames[a][cols + ["song_id"]].merge(frames[b][cols], on="clip_id", suffixes=("", "_b"))
        pair["untimed"] = pair.ref_words - pair.timed_within_tol
        pair["untimed_b"] = pair.ref_words_b - pair.timed_within_tol_b
        r = clustered_bootstrap(pair, "song_id", "untimed", "ref_words", "untimed_b", "ref_words_b",
                                reps, seed)
        boot[f"{a}_vs_{b}"] = r
        lines.append(f"- {labels[b]} vs {labels[a]}: {r['difference']:+.2%} points more words timed "
                     f"[{r['ci_2_5']:+.2%}, {r['ci_97_5']:+.2%}], P(better) = {r['prob_b_better']:.3f}")
    tail = {k: np.abs([e for errs in frames[k]["onset_errors"] for e in errs])
            for k in ("whisper_only", "whisper", "guarded", "lyrics", "lyrics_guarded") if k in frames}
    if tail:
        lines += ["", "## Error tail (matched words)", "",
                  "| method | p90 (s) | p99 (s) | onset > 1 s | onset > 2 s |", "|---|---|---|---|---|"]
        for k, e in tail.items():
            lines.append(f"| {labels[k]} | {np.quantile(e, .9):.2f} | {np.quantile(e, .99):.2f} | "
                         f"{(e > 1).mean():.2%} | {(e > 2).mean():.2%} |")
    if "whisper_only_vs_guarded" in boot:
        r = boot["whisper_only_vs_guarded"]
        verdict = ("Guarded CTC re-timing reliably improves Whisper's timings: keep "
                   "CTC_RETIME_WHISPER=True." if r["ci_2_5"] > 0 else
                   "Guarded CTC re-timing is not reliably better than Whisper's own timings: set "
                   "CTC_RETIME_WHISPER=False.")
        lines += ["", "## Verdict", "", verdict,
                  "", f"CTC_MAX_SHIFT={CTC_MAX_SHIFT:g} was chosen on this same eval set "
                  "(from 0.5, 1 and 2 s), so its gain over unguarded re-timing is slightly optimistic. "
                  "It was then applied unchanged to forced-aligned lyrics."]
        if "lyrics_vs_lyrics_guarded" in boot:
            r = boot["lyrics_vs_lyrics_guarded"]
            lines += ["", ("Checking forced-aligned lyrics against Whisper reliably helps: keep "
                           "CTC_GUARD_LYRICS=True." if r["ci_2_5"] > 0 else
                           "Checking forced-aligned lyrics against Whisper is not reliably better: "
                           "set CTC_GUARD_LYRICS=False and skip the extra Whisper run.")]
    analysis_dir.mkdir(parents=True, exist_ok=True)
    json.dump(boot, open(analysis_dir / "ctc_bootstrap.json", "w"), indent=2)
    pd.DataFrame(table).T.to_csv(analysis_dir / "ctc_leaderboard.csv")
    text = "\n".join(lines) + "\n"
    (analysis_dir / "ctc_summary.md").write_text(text, encoding="utf-8")
    return text


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data_root", type=Path,
                   default=Path(os.environ.get("JAMENDOLYRICS_ROOT", "data/jamendolyrics")))
    p.add_argument("--eval_set", type=Path, default=Path("eval/eval_set.csv"))
    p.add_argument("--whisper_results", type=Path, default=Path("eval/results"))
    p.add_argument("--out_dir", type=Path, default=Path("eval/results_ctc"))
    p.add_argument("--analysis_dir", type=Path, default=Path("eval/analysis"))
    p.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    p.add_argument("--limit_clips", type=int)
    p.add_argument("--report_only", action="store_true")
    p.add_argument("--bootstrap_reps", type=int, default=10_000)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args(argv)

    baseline = load_whisper_baseline(args.whisper_results, **WHISPER_BASELINE)
    if not args.report_only:
        eval_df = pd.read_csv(args.eval_set, keep_default_na=False)
        if args.limit_clips:
            eval_df = eval_df.head(args.limit_clips)
        align = make_aligner() if set(args.modes) - {"uniform"} else None
        for mode in args.modes:
            run_mode(mode, eval_df, args.data_root, args.out_dir, baseline, align)
    print(report(args.out_dir, args.analysis_dir, baseline, args.bootstrap_reps, args.seed,
                 args.eval_set))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Re-run the same command to resume.")
        raise SystemExit(130) from None
