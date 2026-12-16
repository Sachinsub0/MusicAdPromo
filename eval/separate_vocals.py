"""Optional: write Demucs vocal stems for the songs in the eval set.

    pip install demucs
    python -m eval.separate_vocals --data_root data/jamendolyrics --out data/vocals
    python -m eval.asr_grid --input vocals --decode_id <winner>

Stems are written as <out>/<song_id>.wav so clip start times stay identical
to the mixed-audio runs.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data_root", type=Path, default=Path("data/jamendolyrics"))
    p.add_argument("--eval_set", type=Path, default=Path("eval/eval_set.csv"))
    p.add_argument("--out", type=Path, default=Path("data/vocals"))
    p.add_argument("--model", default="htdemucs")
    args = p.parse_args(argv)

    songs = pd.read_csv(args.eval_set, keep_default_na=False).drop_duplicates("song_id")
    args.out.mkdir(parents=True, exist_ok=True)
    for row in songs.itertuples(index=False):
        target = args.out / f"{row.song_id}.wav"
        if target.exists():
            continue
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-m", "demucs", "--two-stems", "vocals", "-n", args.model,
                            "-o", tmp, str(args.data_root / row.rel_path)], check=True)
            stem = next(Path(tmp).rglob("vocals.wav"))
            shutil.move(str(stem), target)
        print(f"wrote {target}")


if __name__ == "__main__":
    main()
