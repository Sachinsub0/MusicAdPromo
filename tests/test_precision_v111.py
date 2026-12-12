import sys
from types import SimpleNamespace as NS
from shared.precision import _worker


def test_single_model_for_supplied_lyrics(monkeypatch):
    calls = []
    monkeypatch.setenv('VOCAL_SEPARATION', '0')
    monkeypatch.setenv('ALIGN_MODEL', 'large-v3-turbo')
    monkeypatch.setitem(sys.modules, 'soundfile', NS(info=lambda p: NS(duration=10)))
    result = NS(language='en', text='hello', segments=[NS(words=[NS(word='hello', start=1, end=2)])])
    model = NS(transcribe=lambda *a, **k: result, align=lambda *a, **k: result)
    def load(*a, **k):
        calls.append(k)
        return model
    monkeypatch.setitem(sys.modules, 'stable_whisper', NS(load_faster_whisper=load))
    response = _worker('clip.wav', 'hello', None)
    assert response['method'] == 'forced-alignment'
    assert response['words'][0]['start'] == 1
    assert len(calls) == 1 and calls[0]['compute_type'] == 'int8'


def test_transcription_and_optional_demucs_failure(monkeypatch):
    import subprocess
    monkeypatch.setenv('VOCAL_SEPARATION', '1')
    monkeypatch.setitem(sys.modules, 'soundfile', NS(info=lambda p: NS(duration=10)))
    def fail(*a, **k):
        raise subprocess.CalledProcessError(1, 'demucs')
    monkeypatch.setattr(subprocess, 'run', fail)
    result = NS(language='en', text='hello', segments=[NS(words=[NS(word='hello', start=1, end=2)])])
    def transcribe(source, **kwargs):
        assert source == 'clip.wav'
        return result
    monkeypatch.setitem(sys.modules, 'stable_whisper', NS(load_faster_whisper=lambda *a, **k: NS(transcribe=transcribe)))
    response = _worker('clip.wav', '', None)
    assert response['method'] == 'transcription'
    assert 'Vocal separation failed' in response['warning']
