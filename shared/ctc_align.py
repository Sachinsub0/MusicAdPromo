"""Forced alignment of known lyrics to audio with a CTC acoustic model.

Whisper *transcribes*: its word times belong to whatever words it heard, so
when the user corrects the text, the corrected words have no real timing.
Forced alignment does the opposite: it is given the exact lyrics and finds
where each one is sung, using MMS (wav2vec2, 1,100+ languages) through
ctc-forced-aligner (https://github.com/MahmoudAshraf97/ctc-forced-aligner).

Optional dependency, installed with ``pip install -r requirements-ctc.txt``.
When it is missing, callers fall back to Whisper timings.

The default model's weights are CC-BY-NC-4.0 (non-commercial). Point
CTC_MODEL at another Hugging Face CTC checkpoint for commercial use.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

import numpy as np

CTC_MODEL = os.environ.get('CTC_MODEL', 'MahmoudAshraf/mms-300m-1130-forced-aligner')
SAMPLE_RATE = 16000
STAR = '<star>'

# ctc-forced-aligner wants ISO 639-3; the app and Whisper use ISO 639-1.
ISO3 = {
    'en': 'eng', 'de': 'deu', 'es': 'spa', 'fr': 'fra', 'it': 'ita', 'pt': 'por',
    'nl': 'nld', 'sv': 'swe', 'da': 'dan', 'no': 'nor', 'fi': 'fin', 'pl': 'pol',
    'cs': 'ces', 'ro': 'ron', 'hu': 'hun', 'tr': 'tur', 'ru': 'rus', 'uk': 'ukr',
    'el': 'ell', 'ar': 'ara', 'he': 'heb', 'fa': 'fas', 'hi': 'hin', 'bn': 'ben',
    'ta': 'tam', 'te': 'tel', 'ur': 'urd', 'pa': 'pan', 'mr': 'mar', 'gu': 'guj',
    'ja': 'jpn', 'zh': 'chi', 'ko': 'kor', 'vi': 'vie', 'th': 'tha', 'id': 'ind',
    'ms': 'msa', 'tl': 'tgl', 'sw': 'swa', 'yo': 'yor',
}


def iso3(language: str | None) -> str | None:
    if not language:
        return None
    language = language.strip().lower()
    return ISO3.get(language, language if len(language) == 3 else None)


def lyric_words(lyrics: str) -> list[str]:
    return re.findall(r'\S+', lyrics or '', flags=re.UNICODE)


@lru_cache(maxsize=1)
def get_aligner(model_path: str = CTC_MODEL):
    """Load the CTC model once per process. Returns (model, tokenizer, vocab)."""
    try:
        import torch
        from ctc_forced_aligner import load_alignment_model
    except ImportError as exc:
        raise RuntimeError('Install requirements-ctc.txt for forced alignment') from exc
    model, tokenizer = load_alignment_model('cpu', model_path=model_path, dtype=torch.float32)
    vocab = {k.lower() for k in tokenizer.get_vocab()}
    return model, tokenizer, vocab


def load_waveform(wav_path: str) -> np.ndarray:
    """Mono float32 at 16 kHz, read in-process (no ffmpeg subprocess)."""
    import librosa
    y, _ = librosa.load(wav_path, sr=SAMPLE_RATE, mono=True)
    return y.astype(np.float32)


def keep_known_chars(token: str, vocab: set[str]) -> str:
    """Drop romanized characters the model cannot emit, so spans stay in step."""
    return ' '.join(c for c in token.split(' ') if c in vocab)


def spans_to_times(spans, stride_ms: float, scores) -> list[dict]:
    scores = np.asarray(scores, dtype=np.float64).reshape(-1)
    out = []
    for span in spans:
        first, last = span[0].start, span[-1].end + 1
        out.append({'start': first * stride_ms / 1000, 'end': last * stride_ms / 1000,
                    'score': float(np.mean(scores[first:last])) if last > first else float('-inf')})
    return out


def fill_unaligned(words: list[str], timed: dict[int, dict], duration: float) -> list[dict]:
    """Assemble the final word list; words the model could not align (numbers,
    symbols, scripts it lacks) share the gap between their aligned neighbours."""
    out = [None] * len(words)
    for i, t in timed.items():
        out[i] = {'word': words[i], 'start': t['start'], 'end': t['end'], 'score': t['score']}
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        left = out[i - 1]['end'] if i else 0.0
        right = out[j]['start'] if j < len(out) else duration
        if right - left < 0.05 * (j - i):
            right = min(duration, left + 0.05 * (j - i))
            left = max(0.0, right - 0.05 * (j - i))
        step = (right - left) / (j - i)
        for k in range(i, j):
            out[k] = {'word': words[k], 'start': left + (k - i) * step,
                      'end': left + (k - i + 1) * step, 'score': None}
        i = j
    for w in out:
        w['start'] = round(min(max(w['start'], 0.0), duration), 3)
        w['end'] = round(min(max(w['end'], w['start'] + 0.01), duration), 3)
        if w['end'] <= w['start']:
            w['start'] = round(max(0.0, w['end'] - 0.01), 3)
        if w['score'] is not None:
            w['score'] = round(w['score'], 4)
    return out


def force_align(wav_path: str, lyrics: str, language: str | None = None,
                model_path: str = CTC_MODEL) -> list[dict]:
    """Time every word of `lyrics` (split on whitespace, kept verbatim) in wav_path.

    Returns [{'word', 'start', 'end', 'score'}], one entry per input word, in
    order. `score` is the mean CTC log-probability over the word's frames
    (closer to 0 is more confident; None for words that were interpolated).
    """
    words = lyric_words(lyrics)
    if not words:
        return []
    import torch
    from ctc_forced_aligner import generate_emissions, get_alignments, get_spans, preprocess_text

    model, tokenizer, vocab = get_aligner(model_path)
    y = load_waveform(wav_path)
    duration = len(y) / SAMPLE_RATE
    if duration <= 0:
        raise ValueError('Empty audio')
    emissions, stride = generate_emissions(model, torch.from_numpy(y), batch_size=1)

    tokens_starred, _ = preprocess_text(' '.join(words), romanize=True, language=iso3(language))
    word_tokens = [keep_known_chars(t, vocab) for t in tokens_starred[1::2]]
    assert len(word_tokens) == len(words)
    kept = [i for i, t in enumerate(word_tokens) if t]
    if not kept:
        raise ValueError('No alignable characters in lyrics for this language')
    tokens = [x for i in kept for x in (STAR, word_tokens[i])]
    n_targets = sum(len(t.split(' ')) for t in tokens)
    if n_targets > emissions.shape[0]:
        raise ValueError('Lyrics are too long for this clip')

    try:
        segments, scores, blank = get_alignments(emissions, tokens, tokenizer)
    except (RuntimeError, ValueError, AssertionError) as exc:
        raise ValueError(f'Forced alignment failed: {exc}') from exc
    spans = get_spans(tokens, segments, blank)
    times = spans_to_times(spans[1::2], stride, scores)
    return fill_unaligned(words, dict(zip(kept, times)), duration)
