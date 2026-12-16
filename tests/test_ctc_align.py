"""CTC forced-alignment glue, tested without torch or the model."""
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from shared import alignment_v7, ctc_align


def test_iso3():
    assert ctc_align.iso3('en') == 'eng'
    assert ctc_align.iso3(' FR ') == 'fra'
    assert ctc_align.iso3('yue') == 'yue'
    assert ctc_align.iso3('') is None
    assert ctc_align.iso3('xx') is None


def test_keep_known_chars():
    assert ctc_align.keep_known_chars('h e l l o', {'h', 'e', 'l', 'o'}) == 'h e l l o'
    assert ctc_align.keep_known_chars('a 1 b', {'a', 'b'}) == 'a b'
    assert ctc_align.keep_known_chars('', {'a'}) == ''


def test_fill_unaligned_interpolates_and_keeps_order():
    words = ['one', '24/7', 'two', '&']
    timed = {0: {'start': 0.5, 'end': 1.0, 'score': -0.2},
             2: {'start': 2.0, 'end': 2.5, 'score': -1.0}}
    out = ctc_align.fill_unaligned(words, timed, duration=4.0)
    assert [w['word'] for w in out] == words
    assert out[1]['start'] == 1.0 and out[1]['end'] == 2.0 and out[1]['score'] is None
    assert out[3]['start'] == 2.5 and out[3]['end'] == 4.0
    for w in out:
        assert 0 <= w['start'] < w['end'] <= 4.0


def test_fill_unaligned_squeezes_into_tiny_gap():
    out = ctc_align.fill_unaligned(['a', 'b', 'c'], {0: {'start': 0, 'end': 1.0, 'score': 0},
                                                      2: {'start': 1.0, 'end': 2.0, 'score': 0}}, 2.0)
    assert out[1]['end'] > out[1]['start']


def test_fill_unaligned_clamps_to_duration():
    out = ctc_align.fill_unaligned(['a'], {0: {'start': 1.98, 'end': 2.1, 'score': 0}}, 2.0)
    assert out[0]['end'] == 2.0 and out[0]['start'] < out[0]['end']


def test_spans_to_times_uses_stride_and_flat_scores():
    seg = lambda s, e: SimpleNamespace(start=s, end=e)  # noqa: E731
    out = ctc_align.spans_to_times([[seg(10, 12), seg(13, 19)]], 20.0, np.array([[-1.0] * 30]))
    assert out == [{'start': 0.2, 'end': 0.4, 'score': -1.0}]


def test_force_align_maps_words_and_skips_unalignable(monkeypatch, tmp_path):
    """Run force_align against a stub ctc_forced_aligner to check the plumbing."""
    seen = {}

    def preprocess_text(text, romanize, language):
        seen['language'] = language
        toks = []
        for w in text.split():
            toks += ['<star>', ' '.join(c for c in w.lower() if c.isalpha())]
        return toks, None

    def get_alignments(emissions, tokens, tokenizer):
        seen['tokens'] = tokens
        return 'segments', np.zeros(100), '<blank>'

    def get_spans(tokens, segments, blank):
        # one span per token: word k (odd index) spans frames [10k, 10k+5]
        return [[SimpleNamespace(start=10 * i, end=10 * i + 5)] for i in range(len(tokens))]

    fake = types.ModuleType('ctc_forced_aligner')
    fake.preprocess_text = preprocess_text
    fake.get_alignments = get_alignments
    fake.get_spans = get_spans
    fake.generate_emissions = lambda model, wave, batch_size: (np.zeros((100, 5)), 20.0)
    fake_torch = types.ModuleType('torch')
    fake_torch.from_numpy = lambda y: y
    monkeypatch.setitem(sys.modules, 'ctc_forced_aligner', fake)
    monkeypatch.setitem(sys.modules, 'torch', fake_torch)
    monkeypatch.setattr(ctc_align, 'get_aligner', lambda model_path: ('m', 't', set('abcdefghijklmnopqrstuvwxyz')))
    monkeypatch.setattr(ctc_align, 'load_waveform', lambda p: np.zeros(16000 * 3, dtype=np.float32))

    out = ctc_align.force_align('clip.wav', 'Hola 123 mundo', 'es')
    assert seen['language'] == 'spa'
    assert seen['tokens'] == ['<star>', 'h o l a', '<star>', 'm u n d o']
    assert [w['word'] for w in out] == ['Hola', '123', 'mundo']
    assert out[0]['start'] == 0.2 and out[2]['start'] == 0.6
    assert out[1]['score'] is None and out[0]['end'] <= out[1]['start'] < out[1]['end'] <= out[2]['start']


def test_force_align_empty_lyrics():
    assert ctc_align.force_align('x.wav', '   ') == []


def _fake_whisper(monkeypatch, words=None):
    words = words or [{'word': 'hi', 'start': 0.1, 'end': 0.4}]
    monkeypatch.setattr(alignment_v7, 'transcribe_words',
                        lambda path, language=None: (list(words), SimpleNamespace(language='en')))


def test_align_clip_uses_ctc_for_supplied_lyrics(monkeypatch):
    _fake_whisper(monkeypatch)
    aligned = [{'word': 'my', 'start': 0.0, 'end': 0.2, 'score': -0.1}]
    monkeypatch.setattr(alignment_v7, '_ctc', lambda p, text, lang: (aligned, None))
    monkeypatch.setattr(alignment_v7, 'CTC_GUARD_LYRICS', False)
    out = alignment_v7.align_clip('x.wav', 'my', 'en')
    assert out['method'] == 'ctc-forced-alignment' and out['words'] == aligned


def test_align_clip_falls_back_to_whisper_when_ctc_missing(monkeypatch):
    _fake_whisper(monkeypatch)
    monkeypatch.setattr(alignment_v7, '_ctc', lambda p, text, lang: (None, 'not installed'))
    out = alignment_v7.align_clip('x.wav', 'my lyrics')
    assert out['method'] == 'whisper' and 'not installed' in out['warning']


def test_align_clip_without_lyrics_is_whisper(monkeypatch):
    _fake_whisper(monkeypatch)
    monkeypatch.setattr(alignment_v7, '_ctc', lambda *a: pytest.fail('CTC should not run'))
    monkeypatch.setattr(alignment_v7, 'CTC_RETIME_WHISPER', False)
    out = alignment_v7.align_clip('x.wav', '')
    assert out['method'] == 'whisper' and out['detected_language'] == 'en'


def test_align_clip_retimes_whisper_when_enabled(monkeypatch):
    _fake_whisper(monkeypatch)
    retimed = [{'word': 'hi', 'start': 0.15, 'end': 0.35, 'score': -0.3}]
    monkeypatch.setattr(alignment_v7, '_ctc', lambda p, text, lang: (retimed, None))
    monkeypatch.setattr(alignment_v7, 'CTC_RETIME_WHISPER', True)
    out = alignment_v7.align_clip('x.wav', '')
    assert out['method'] == 'whisper+ctc' and out['words'] == retimed


def test_ctc_helper_reports_missing_dependency(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('Install requirements-ctc.txt for forced alignment')
    monkeypatch.setattr(ctc_align, 'force_align', boom)
    assert alignment_v7._ctc('x.wav', 'a', None) == (None, 'Install requirements-ctc.txt for forced alignment')


def test_guard_retiming_keeps_whisper_for_large_shifts():
    whisper = [{'word': 'a', 'start': 1.0, 'end': 1.2}, {'word': 'b', 'start': 2.0, 'end': 2.2}]
    ctc = [{'word': 'a', 'start': 1.1, 'end': 1.3, 'score': -0.1},
           {'word': 'b', 'start': 9.0, 'end': 9.2, 'score': -3.0}]
    out = alignment_v7.guard_retiming(ctc, whisper, 2.0)
    assert out[0] == ctc[0]
    assert out[1] == {'word': 'b', 'start': 2.0, 'end': 2.2, 'score': None}
    assert alignment_v7.guard_retiming(ctc, [], 2.0) == ctc


def test_guard_retiming_matches_lyrics_that_differ_from_whisper():
    """User lyrics keep their own spelling; only words Whisper also heard are checked."""
    lyrics = [{'word': 'Hello,', 'start': 9.0, 'end': 9.3, 'score': -2.0},
              {'word': 'darkness', 'start': 1.0, 'end': 1.4, 'score': -0.2},
              {'word': 'friend', 'start': 8.0, 'end': 8.4, 'score': -2.5}]
    whisper = [{'word': 'hello', 'start': 0.2, 'end': 0.5},
               {'word': 'dark', 'start': 0.9, 'end': 1.3},
               {'word': 'friend', 'start': 2.0, 'end': 2.4}]
    out = alignment_v7.guard_retiming(lyrics, whisper, 2.0)
    assert [w['word'] for w in out] == ['Hello,', 'darkness', 'friend']
    assert out[0]['start'] == 0.2 and out[1] == lyrics[1] and out[2]['start'] == 2.0


def test_align_clip_guards_lyrics_with_supplied_whisper_words(monkeypatch):
    monkeypatch.setattr(alignment_v7, 'transcribe_words', lambda *a, **k: pytest.fail('Whisper should not rerun'))
    aligned = [{'word': 'my', 'start': 9.0, 'end': 9.2, 'score': -3.0}]
    monkeypatch.setattr(alignment_v7, '_ctc', lambda p, text, lang: (aligned, None))
    monkeypatch.setattr(alignment_v7, 'CTC_GUARD_LYRICS', True)
    prior = [{'word': 'my', 'start': 0.5, 'end': 0.7}]
    out = alignment_v7.align_clip('x.wav', 'my', 'en', whisper_words=prior)
    assert out['method'] == 'ctc-forced-alignment+whisper-guard'
    assert out['words'][0]['start'] == 0.5


def test_align_clip_runs_whisper_for_guard_when_not_supplied(monkeypatch):
    _fake_whisper(monkeypatch, [{'word': 'my', 'start': 0.5, 'end': 0.7}])
    monkeypatch.setattr(alignment_v7, '_ctc', lambda p, text, lang: ([{'word': 'my', 'start': 0.6, 'end': 0.8, 'score': -0.1}], None))
    monkeypatch.setattr(alignment_v7, 'CTC_GUARD_LYRICS', True)
    out = alignment_v7.align_clip('x.wav', 'my')
    assert out['words'][0]['start'] == 0.6 and out['whisper_words'][0]['start'] == 0.5
