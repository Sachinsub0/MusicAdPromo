import json

import numpy as np
import pandas as pd
import soundfile as sf

from eval import analyze, asr_grid
from eval.jamendo import build_eval_set, candidate_clips
from eval.metrics import clustered_bootstrap, edit_counts, normalize, timing_errors, wer_counts


def test_normalize_is_language_neutral():
    assert normalize("Ça VA, très bien!") == "ça va très bien"
    assert normalize("Straße — ¿Qué?") == "strasse qué"


def test_edit_counts():
    c = edit_counts("a b c d".split(), "a x c d e".split())
    assert (c["S"], c["D"], c["I"], c["hits"]) == (1, 0, 1, 3)
    c = edit_counts("a b c".split(), [])
    assert (c["S"], c["D"], c["I"]) == (0, 3, 0)


def test_wer_counts_ignores_case_and_punctuation():
    c = wer_counts("Hello, World!", "hello world")
    assert c["wer"] == 0 and c["cer"] == 0
    assert wer_counts("", "anything") is None


def test_timing_only_scored_on_matching_words():
    ref = [{"word": "I", "start": 0.0, "end": 0.3}, {"word": "love", "start": 0.3, "end": 2.8},
           {"word": "you", "start": 2.8, "end": 3.2}]
    hyp = [{"word": "I", "start": 0.1, "end": 0.3}, {"word": "glove", "start": 0.3, "end": 2.8},
           {"word": "you", "start": 3.5, "end": 3.9}]
    t = timing_errors(ref, hyp)
    assert t["matched_words"] == 2
    assert t["timed_within_tol"] == 1  # 'I' is 0.1 s off, 'you' 0.7 s off
    assert abs(t["onset_abs_err_sum"] - 0.8) < 1e-9


def test_clustered_bootstrap_direction():
    df = pd.DataFrame({"song": list("aabbcc"), "ea": [5] * 6, "na": [10] * 6,
                       "eb": [1] * 6, "nb": [10] * 6})
    r = clustered_bootstrap(df, "song", "ea", "na", "eb", "nb", reps=200)
    assert abs(r["difference"] - 0.4) < 1e-9 and r["prob_b_better"] == 1.0 and r["clusters"] == 3


def test_candidate_clips_relative_times():
    words = [{"word": f"w{i}", "start": 10 + i, "end": 10.5 + i, "line_end": i % 4 == 3} for i in range(30)]
    clips = candidate_clips(words, song_seconds=60, duration=20, min_words=8)
    first = clips[0]
    assert first["start"] == 9.7
    assert first["words"][0]["start"] == 0.3
    assert all(0 <= w["start"] < w["end"] <= 20 for c in clips for w in c["words"])


def _fake_jamendo(root):
    (root / "mp3").mkdir(parents=True)
    (root / "annotations" / "words").mkdir(parents=True)
    (root / "lyrics").mkdir()
    sr = 16000
    rows = []
    for k, lang in enumerate(["English", "German"]):
        stem = f"Artist{k}_-_Song{k}"
        sf.write(root / "mp3" / f"{stem}.mp3", np.zeros(sr * 70, dtype=np.float32), sr)
        n = 40
        starts = [5 + i * 1.5 for i in range(n)]
        pd.DataFrame({"word_start": starts, "word_end": [s + 1 for s in starts],
                      "line_end": [s + 1 if i % 5 == 4 else np.nan for i, s in enumerate(starts)]}
                     ).to_csv(root / "annotations" / "words" / f"{stem}.csv", index=False)
        (root / "lyrics" / f"{stem}.words.txt").write_text("\n".join(f"word{i}" for i in range(n)))
        rows.append({"Filepath": f"{stem}.mp3", "Language": lang})
    pd.DataFrame(rows).to_csv(root / "JamendoLyrics.csv", index=False)


def test_end_to_end_with_fake_transcriber(tmp_path):
    root = tmp_path / "jl"
    _fake_jamendo(root)
    eval_csv = tmp_path / "eval_set.csv"
    df = build_eval_set(root, eval_csv, duration=20, clips_per_song=2)
    assert len(df) == 4 and set(df.language) == {"en", "de"}

    def fake(audio_path, start, duration, cfg, language):
        assert audio_path.exists() and duration == 20
        row = df[(df.rel_path == str(audio_path.relative_to(root))) & (df.start == start)].iloc[0]
        words = json.loads(row.ref_words)
        if cfg.get("preset") != "production" and cfg["beam_size"] == 5:
            return words, {"detected_language": language}  # perfect
        return words[:-2], {"detected_language": language}  # drops two words

    out = tmp_path / "results"
    grid = asr_grid.primary_grid()[:4] + [cfg for cfg in asr_grid.primary_grid() if cfg["beam_size"] == 5][:1]
    asr_grid.run_grid(df, grid + [{"preset": "production"}], fake, root, out,
                      "small", "mix", None, shard=0, num_shards=1)
    # Resume: nothing is re-run.
    path = asr_grid.run_grid(df, grid, fake, root, out, "small", "mix", None, 0, 1)
    assert sum(1 for _ in open(path)) == 4 * 6

    analyze.main(["--in_dir", str(out), "--out_dir", str(tmp_path / "an"), "--bootstrap_reps", "200"])
    board = pd.read_csv(tmp_path / "an" / "leaderboard.csv")
    assert board.iloc[0]["corpus_wer"] == 0 and "beam=5" in board.iloc[0]["setting"]
    summary = (tmp_path / "an" / "summary.md").read_text()
    assert "Best vs production" in summary and "PRODUCTION_DECODE=" in summary


def test_decode_kwargs():
    cfg = {"beam_size": 5, "temperature": [0.0],
           "vad_filter": True, "language_hint": True}
    kw = asr_grid.decode_kwargs(cfg, "de")
    assert kw["language"] == "de" and "language_hint" not in kw
    assert "language" not in asr_grid.decode_kwargs({**cfg, "language_hint": False}, "de")
    assert asr_grid.decode_kwargs({"preset": "production"}, "de") == {}
    assert len({asr_grid.decode_id(c) for c in asr_grid.primary_grid()}) == 24
