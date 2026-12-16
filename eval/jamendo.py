"""Build a fixed clip-level evaluation set from JamendoLyrics.

JamendoLyrics ships full songs with word-level timestamps
(`annotations/words/<song>.csv`: word_start,word_end,line_end) whose text lives
in `lyrics/<song>.words.txt`, one word per line, matched by row order.

The app never transcribes whole songs: it transcribes the 10-25 s clip a user
picked. So the eval set cuts clips of the same length, starting just before a
lyric line, and stores reference words with times relative to the clip start.
The CSV is deterministic for a given seed and should be committed so every
machine scores identical clips.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

import pandas as pd

LANGUAGE_CODES = {
    "english": "en", "german": "de", "french": "fr", "spanish": "es",
    "italian": "it", "portuguese": "pt", "dutch": "nl", "russian": "ru",
    "japanese": "ja", "korean": "ko", "chinese": "zh", "hindi": "hi",
}


def language_code(value) -> str:
    v = str(value).strip().lower()
    if len(v) == 2:
        return v
    return LANGUAGE_CODES.get(v, "")


def _find(root: Path, sub: str, filename: str) -> Path | None:
    direct = root / sub / filename
    if direct.exists():
        return direct
    # Compare names literally: song titles contain glob characters like '[' .
    hits = sorted(p for p in root.rglob("*" + Path(filename).suffix) if p.name == filename)
    return hits[0] if hits else None


def _audio_duration(path: Path) -> float:
    try:
        import soundfile as sf
        return float(sf.info(str(path)).duration)
    except Exception:
        import librosa
        return float(librosa.get_duration(path=str(path)))


def load_song_words(words_csv: Path, words_txt: Path) -> list[dict]:
    times = pd.read_csv(words_csv)
    text = [w for w in words_txt.read_text(encoding="utf-8").split("\n") if w.strip()]
    if len(text) != len(times):
        raise ValueError(f"{words_csv.name}: {len(times)} timings but {len(text)} words")
    return [
        {"word": w.strip(), "start": float(r.word_start), "end": float(r.word_end),
         "line_end": not pd.isna(r.line_end)}
        for w, r in zip(text, times.itertuples(index=False))
    ]


def candidate_clips(words: list[dict], song_seconds: float, duration: float,
                    lead_in: float = 0.3, min_words: int = 8) -> list[dict]:
    """Clips starting just before each lyric line; words kept by midpoint."""
    line_starts = [0] + [i + 1 for i, w in enumerate(words[:-1]) if w["line_end"]]
    out = []
    for i in line_starts:
        start = max(0.0, words[i]["start"] - lead_in)
        end = start + duration
        if end > song_seconds:
            continue
        inside = [w for w in words if start <= (w["start"] + w["end"]) / 2 < end]
        if len(inside) < min_words:
            continue
        rel = [{"word": w["word"],
                "start": round(max(0.0, w["start"] - start), 3),
                "end": round(min(duration, w["end"] - start), 3)} for w in inside]
        out.append({"start": round(start, 3), "words": rel})
    return out


def build_eval_set(root: Path, out: Path, duration: float = 20.0, clips_per_song: int = 2,
                   seed: int = 42, min_words: int = 8) -> pd.DataFrame:
    root = Path(root)
    meta_path = _find(root, "", "JamendoLyrics.csv")
    if meta_path is None:
        raise SystemExit(f"JamendoLyrics.csv not found under {root}")
    meta = pd.read_csv(meta_path)
    rng = random.Random(seed)
    rows, skipped = [], []
    for rec in meta.itertuples(index=False):
        stem = Path(str(rec.Filepath)).stem
        audio = _find(root, "mp3", f"{stem}.mp3")
        words_csv = _find(root, "annotations/words", f"{stem}.csv")
        words_txt = _find(root, "lyrics", f"{stem}.words.txt")
        if not (audio and words_csv and words_txt):
            skipped.append((stem, "missing audio or annotation"))
            continue
        try:
            words = load_song_words(words_csv, words_txt)
        except ValueError as e:
            skipped.append((stem, str(e)))
            continue
        cands = candidate_clips(words, _audio_duration(audio), duration, min_words=min_words)
        rng.shuffle(cands)
        chosen = []
        for c in cands:
            if all(abs(c["start"] - p["start"]) >= duration for p in chosen):
                chosen.append(c)
            if len(chosen) == clips_per_song:
                break
        if not chosen:
            skipped.append((stem, "no clip with enough words"))
        for c in chosen:
            rel_path = str(audio.resolve().relative_to(root.resolve()))
            rows.append({
                "clip_id": hashlib.sha1(f"{rel_path}@{c['start']}".encode()).hexdigest()[:12],
                "song_id": stem,
                "language": language_code(getattr(rec, "Language", "")),
                "rel_path": rel_path,
                "start": c["start"],
                "duration": duration,
                "reference": " ".join(w["word"] for w in c["words"]),
                "ref_words": json.dumps(c["words"], ensure_ascii=False),
            })
    if not rows:
        raise SystemExit("Eval set would be empty; check the JamendoLyrics layout under --data_root")
    df = pd.DataFrame(rows).sort_values("clip_id").reset_index(drop=True)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False, encoding="utf-8")
    print(f"[eval-set] wrote {out}: {len(df)} clips from {df.song_id.nunique()} songs")
    print(f"[eval-set] languages: {df.language.value_counts().to_dict()}")
    for stem, why in skipped:
        print(f"[eval-set] skipped {stem}: {why}")
    return df
