"""Start the FastAPI app in-process and exercise each route that needs no model.

Catches a backend that would fail to boot or reject requests (bad import,
missing package in requirements.txt, broken route) before Render deploys it.
"""
import io
import json

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app)


def wav_upload(seconds=30.0, sr=22050):
    """A synthetic song: a tone with a pulsing envelope, so hook detection has onsets."""
    t = np.arange(int(seconds * sr)) / sr
    y = 0.3 * np.sin(2 * np.pi * 440 * t) * (0.5 + 0.5 * (np.sin(2 * np.pi * 2 * t) > 0))
    buf = io.BytesIO()
    sf.write(buf, y.astype(np.float32), sr, format='WAV')
    return {'audio': ('song.wav', buf.getvalue(), 'audio/wav')}


def test_health():
    r = client.get('/health')
    assert r.status_code == 200 and r.json()['status'] == 'ok'


def test_templates():
    r = client.get('/v7/templates')
    assert r.status_code == 200 and len(r.json()['templates']) >= 20


def test_validate_timings():
    ok = client.post('/v7/validate-timings', json={'duration': 5, 'words': [
        {'word': 'b', 'start': 2, 'end': 3}, {'word': 'a', 'start': 0, 'end': 1}]})
    assert ok.status_code == 200 and [w['word'] for w in ok.json()['words']] == ['a', 'b']
    bad = client.post('/v7/validate-timings', json={'duration': 5, 'words': [
        {'word': 'a', 'start': 4, 'end': 9}]})
    assert bad.status_code == 422


def test_hooks_and_preview():
    r = client.post('/v7/hooks', files=wav_upload(), data={'duration': 15})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['duration'] == 30.0 and body['hooks']
    p = client.post('/v7/preview', files=wav_upload(), data={'start': 5, 'duration': 15})
    assert p.status_code == 200 and p.headers['content-type'] == 'audio/wav'
    assert sf.info(io.BytesIO(p.content)).duration == 15


def test_undecodable_upload_is_rejected():
    r = client.post('/v7/hooks', files={'audio': ('x.mp3', b'not audio', 'audio/mpeg')},
                    data={'duration': 15})
    assert r.status_code == 422


def test_align_passes_prior_whisper_words(monkeypatch):
    seen = {}

    def fake_align(path, lyrics, language, prior):
        seen.update(lyrics=lyrics, language=language, prior=prior)
        return {'words': [], 'method': 'stub'}

    monkeypatch.setattr(main, 'align_clip', fake_align)
    prior = [{'word': 'hi', 'start': 0.1, 'end': 0.3}, {'junk': True}]
    r = client.post('/v7/align', files=wav_upload(), data={
        'start': 0, 'duration': 15, 'lyrics': 'hi', 'language': 'en',
        'whisper_words': json.dumps(prior)})
    assert r.status_code == 200
    assert seen == {'lyrics': 'hi', 'language': 'en', 'prior': prior[:1]}
    client.post('/v7/align', files=wav_upload(), data={
        'start': 0, 'duration': 15, 'lyrics': 'hi', 'whisper_words': 'not json'})
    assert seen['prior'] is None


def test_align_reports_missing_model_as_503(monkeypatch):
    def unavailable(*a):
        raise RuntimeError('Install optional faster-whisper dependency')
    monkeypatch.setattr(main, 'align_clip', unavailable)
    r = client.post('/v7/align', files=wav_upload(), data={'start': 0, 'duration': 15})
    assert r.status_code == 503
