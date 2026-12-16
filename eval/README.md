# Whisper decoding evaluation

Measures transcription accuracy and word-timing accuracy of the app's Whisper
step on real song clips, then searches decoder settings for a better default.
The design follows the dysarthria project's ASR grid: a fixed, committed eval
set; deterministic config IDs; resumable, shardable JSONL runs; corpus WER as
the headline; a cluster bootstrap for the one comparison that matters (best vs
what ships).

## Data

[JamendoLyrics](https://huggingface.co/datasets/jamendolyrics/jamendolyrics):
80 Creative Commons songs in several languages with word-level timestamps.
Put it under `data/jamendolyrics/` (git-ignored) with its usual layout:
`JamendoLyrics.csv`, `annotations/words/`, `lyrics/*.words.txt`, and the audio.
On Hugging Face the top-level `mp3/` files are symlink stubs; the real audio is
in `subsets/<lang>/mp3/` (about 410 MB), which the loader finds automatically:

```python
from huggingface_hub import snapshot_download
snapshot_download("jamendolyrics/jamendolyrics", repo_type="dataset", local_dir="data/jamendolyrics",
                  allow_patterns=["JamendoLyrics.csv", "annotations/words/*", "lyrics/*", "subsets/*/mp3/*.mp3"])
```

## Run (from the repo root)

```bash
python -m eval.asr_grid --build_eval_set          # 2 x 20 s clips per song -> eval/eval_set.csv
python -m eval.asr_grid --preset production       # baseline: today's app settings
python -m eval.asr_grid                           # 24-config grid (resumable)
python -m eval.analyze                            # -> eval/analysis/summary.md
```

Spread the grid over machines with `--shard i --num_shards n`; merge by copying
every `eval/results/*.jsonl` into one folder before `analyze`. Use
`--limit_clips 5` for a smoke test.

Stage 2 (after freezing the stage-1 winner, don't re-tune on these results):

```bash
python -m eval.asr_grid --decode_id <winner> --model_size large-v3-turbo
pip install demucs && python -m eval.separate_vocals
python -m eval.asr_grid --decode_id <winner> --input vocals
```

## What is scored

| Metric | Meaning |
|---|---|
| corpus WER / CER | pooled word / character errors after language-neutral normalization |
| timed ≤0.3 s | share of reference words recognized **and** placed within 0.3 s: words the user won't touch in the timing editor |
| onset err (s) | mean absolute onset error over correctly recognized words |
| s/clip | CPU time per clip, which matters on a small Render instance |

Grid: beam 1/5 × temperature fallback on/off × VAD off/default/lenient
× passing the song language vs auto-detect. `condition_on_previous_text` is
left out: clips are ≤25 s (one Whisper window), so it cannot change output.
On the smoke run, default VAD deleted most sung words (WER 40% → 81%).

The user's own lyrics are never used as an `initial_prompt` here, because the
reference text would leak into the hypothesis.

## Shipping a winner

`summary.md` prints the `PRODUCTION_DECODE` dict to paste into
`shared/alignment_v7.py`. The app and this harness call the same
`transcribe_words()`, so the app then runs exactly the measured settings.

## CTC forced alignment

`shared/ctc_align.py` times *given* lyrics against the audio with MMS-300M
through ctc-forced-aligner. The app uses it when the user applies pasted or
edited lyrics, and, if `CTC_RETIME_WHISPER` is on, to re-time Whisper's own
transcript. Install the optional dependencies first; the ~1.2 GB model
downloads on first use:

    pip install -r requirements-ctc.txt
    python -m eval.ctc_eval                 # uniform, lyrics and whisper modes; resumable
    python -m eval.ctc_eval --report_only   # rebuild eval/analysis/ctc_summary.md

The `whisper` mode reuses the large-v3-turbo transcripts already in
`eval/results` (production settings), so only the timing changes. Results go
to `eval/results_ctc/`; the summary is `eval/analysis/ctc_summary.md`.

The default model's weights are CC-BY-NC-4.0 (non-commercial). Set the
`CTC_MODEL` environment variable to another Hugging Face CTC checkpoint for
commercial use, and re-run this eval with it.

## Caveats

- Clip edges: reference words are kept by midpoint, so a word cut at a clip
  boundary may count as an error. The effect is the same for every config.
- 80 songs is small. Report the bootstrap interval, not just the rank, and
  break results down by language (`by_language.csv`).
