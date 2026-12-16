"""Grid search over faster-whisper decoding settings on song clips.

Adapted from the dysarthria project's ASR grid harness: deterministic config
IDs, round-robin sharding across machines, append-only JSONL output and
resume-by-default. Differences for music:

* Every clip goes through the same path as the app (shared.audio.load_audio ->
  clip_audio -> 16-bit WAV -> shared.alignment_v7.transcribe_words), so what is
  measured is what ships.
* Word timestamps are scored too, because they drive the karaoke highlight.
* Optional inputs for stage-2 comparisons: other model sizes (--model_size) and
  Demucs-separated vocals (--input vocals, see eval/separate_vocals.py).

Typical use, from the repo root:

    python -m eval.asr_grid --build_eval_set --data_root data/jamendolyrics
    python -m eval.asr_grid --preset production       # baseline = what ships today
    python -m eval.asr_grid                           # 24-config primary grid
    python -m eval.analyze
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import socket
import sys
import tempfile
import time
from datetime import datetime, timezone
from itertools import product
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.metrics import timing_errors, wer_counts  # noqa: E402

DEFAULT_TEMPERATURES = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]


# Silero VAD is trained on speech; on the smoke run its default threshold
# deleted most sung words. "lenient" checks whether a looser setting still helps
# by trimming instrumental stretches.
VAD_OPTIONS = {
    "off": {"vad_filter": False},
    "default": {"vad_filter": True},
    "lenient": {"vad_filter": True,
                "vad_parameters": {"threshold": 0.2, "min_silence_duration_ms": 1000}},
}


def primary_grid() -> list[dict]:
    """2 x 2 x 3 x 2 = 24 decoding configurations.

    condition_on_previous_text is deliberately absent: app clips are at most
    25 s, i.e. a single 30 s Whisper window, so there is never previous text
    to condition on and the setting cannot change the output.
    """
    grid = []
    for beam, temp, vad, hint in product(
        [1, 5],
        [[0.0], DEFAULT_TEMPERATURES],
        VAD_OPTIONS,
        [False, True],
    ):
        grid.append({"beam_size": beam, "temperature": temp, **VAD_OPTIONS[vad],
                     "language_hint": hint})
    return grid


def decode_id(cfg: dict) -> str:
    """Hash of the decoding settings alone (same across model sizes / inputs)."""
    return hashlib.sha1(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:10]


def config_id(cfg: dict, model_size: str, input_kind: str) -> str:
    payload = {**cfg, "model_size": model_size, "input": input_kind}
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:10]


def select_shard(items: list, shard: int, num_shards: int) -> list:
    if not 0 <= shard < num_shards:
        raise SystemExit(f"--shard must be in [0, {num_shards - 1}]")
    return [x for i, x in enumerate(items) if i % num_shards == shard]


def completed_pairs(path: Path) -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
                if r.get("error") is None:
                    done.add((r["config_id"], r["clip_id"]))
            except (json.JSONDecodeError, KeyError):
                continue
    return done


def decode_kwargs(cfg: dict, language: str) -> dict:
    """Map a grid config onto transcribe_words() arguments."""
    if cfg.get("preset") == "production":
        return {}
    kw = {k: v for k, v in cfg.items() if k != "language_hint"}
    if cfg.get("language_hint") and language:
        kw["language"] = language
    return kw


class SongCache:
    """Decode each song once; clips of one song are processed consecutively."""

    def __init__(self):
        self.key, self.audio = None, None

    def get(self, path: Path):
        from shared.audio import load_audio
        if self.key != path:
            self.key, self.audio = path, load_audio(path.read_bytes(), filename=path.name)
        return self.audio


def make_transcriber(model_size: str):
    from shared.alignment_v7 import transcribe_words
    from shared.audio import clip_audio, wav_bytes

    cache = SongCache()

    def run(audio_path: Path, start: float, duration: float, cfg: dict, language: str):
        y, sr = cache.get(audio_path)
        segment = clip_audio(y, sr, start, duration)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_bytes(segment, sr))
            path = f.name
        try:
            words, info = transcribe_words(path, model_size=model_size, **decode_kwargs(cfg, language))
        finally:
            os.unlink(path)
        return words, {"detected_language": info.language,
                       "language_probability": round(float(info.language_probability), 4)}

    return run


def run_grid(eval_df: pd.DataFrame, grid: list[dict], transcribe, data_root: Path,
             out_dir: Path, model_size: str, input_kind: str, vocals_root: Path | None,
             shard: int, num_shards: int, resume: bool = True) -> Path:
    configs = sorted(((config_id(c, model_size, input_kind), c) for c in grid), key=lambda x: x[0])
    mine = select_shard(configs, shard, num_shards)
    out_dir.mkdir(parents=True, exist_ok=True)
    host = socket.gethostname().replace(" ", "_")
    out_path = out_dir / f"whisper_{model_size}_{input_kind}_shard{shard}of{num_shards}_{host}.jsonl"
    done = completed_pairs(out_path) if resume else set()
    eval_df = eval_df.sort_values(["song_id", "start"])
    todo = sum(1 for cid, _ in mine for c in eval_df.clip_id if (cid, c) not in done)
    print(f"[shard {shard}/{num_shards}] {len(mine)}/{len(configs)} configs x {len(eval_df)} clips"
          f" | {len(done)} done | {todo} to do -> {out_path}")

    started, processed = time.time(), 0
    with out_path.open("a", encoding="utf-8") as fh:
        for ci, (cid, cfg) in enumerate(mine, 1):
            print(f"[{ci}/{len(mine)}] {cid} {cfg}", flush=True)
            for row in eval_df.itertuples(index=False):
                if (cid, row.clip_id) in done:
                    continue
                if input_kind == "vocals":
                    audio_path = vocals_root / f"{row.song_id}.wav"
                else:
                    audio_path = data_root / row.rel_path
                language = row.language if isinstance(row.language, str) else ""
                t0 = time.time()
                try:
                    hyp_words, extra = transcribe(audio_path, float(row.start), float(row.duration), cfg, language)
                    err = None
                except Exception as e:  # keep going; failures are retried on resume
                    hyp_words, extra, err = [], {}, f"{type(e).__name__}: {e}"
                hypothesis = " ".join(w["word"] for w in hyp_words)
                ref_words = json.loads(row.ref_words)
                rec = {
                    "config_id": cid, "decode_id": decode_id(cfg), "config": cfg,
                    "model_size": model_size, "input": input_kind,
                    "clip_id": row.clip_id, "song_id": row.song_id, "language": language,
                    "reference": row.reference, "hypothesis": hypothesis,
                    "hyp_words": hyp_words, **extra,
                    "elapsed_s": round(time.time() - t0, 3),
                    "host": host, "platform": platform.platform(),
                    "ts": datetime.now(timezone.utc).isoformat(), "error": err,
                }
                counts = wer_counts(row.reference, hypothesis)
                if counts:
                    rec.update(counts)
                rec.update(timing_errors(ref_words, hyp_words))
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                processed += 1
                if processed % 10 == 0:
                    rate = processed / max(time.time() - started, 1e-6)
                    print(f"  {processed}/{todo} clips ({rate:.2f} clip/s)", flush=True)
    print(f"[shard {shard}] done: {processed} clips in {time.time() - started:.0f}s")
    return out_path


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data_root", type=Path,
                   default=Path(os.environ.get("JAMENDOLYRICS_ROOT", "data/jamendolyrics")))
    p.add_argument("--eval_set", type=Path, default=Path("eval/eval_set.csv"))
    p.add_argument("--out_dir", type=Path, default=Path("eval/results"))
    p.add_argument("--model_size", default="small", help="faster-whisper model (app uses 'small')")
    p.add_argument("--input", choices=["mix", "vocals"], default="mix")
    p.add_argument("--vocals_root", type=Path, default=Path("data/vocals"))
    p.add_argument("--shard", type=int, default=0)
    p.add_argument("--num_shards", type=int, default=1)
    p.add_argument("--no-resume", dest="resume", action="store_false")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--preset", choices=["production"], help="score the app's current settings only")
    sel.add_argument("--decode_id", help="run one grid config, e.g. the winner with another --model_size")
    p.add_argument("--limit_clips", type=int, help="first N clips only (smoke test)")
    p.add_argument("--build_eval_set", action="store_true")
    p.add_argument("--clip_seconds", type=float, default=20.0)
    p.add_argument("--clips_per_song", type=int, default=2)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args(argv)

    if args.build_eval_set:
        from eval.jamendo import build_eval_set
        build_eval_set(args.data_root, args.eval_set, args.clip_seconds, args.clips_per_song, args.seed)
        return

    if not args.eval_set.exists():
        raise SystemExit(f"{args.eval_set} not found; run with --build_eval_set first")
    eval_df = pd.read_csv(args.eval_set, keep_default_na=False)
    if args.limit_clips:
        eval_df = eval_df.head(args.limit_clips)

    if args.preset == "production":
        grid = [{"preset": "production"}]
    else:
        grid = primary_grid()
        if args.decode_id:
            grid = [c for c in grid if decode_id(c) == args.decode_id]
            if not grid:
                raise SystemExit(f"Unknown --decode_id {args.decode_id}")

    run_grid(eval_df, grid, make_transcriber(args.model_size), args.data_root, args.out_dir,
             args.model_size, args.input, args.vocals_root, args.shard, args.num_shards, args.resume)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted. Re-run the same command to resume.")
        raise SystemExit(130) from None
