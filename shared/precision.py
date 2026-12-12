"""Optional high-memory vocal separation and forced alignment pipeline."""
import os, tempfile, subprocess, sys, re
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def transcription_model():
    from faster_whisper import WhisperModel
    device=os.getenv('ALIGN_DEVICE','cpu')
    return WhisperModel(os.getenv('TRANSCRIPTION_MODEL','large-v3'),device=device,compute_type='float16' if device=='cuda' else 'int8')

@lru_cache(maxsize=1)
def alignment_model():
    import stable_whisper
    return stable_whisper.load_model(os.getenv('ALIGN_MODEL','large-v3'),device=os.getenv('ALIGN_DEVICE','cpu'))

def precision_align(path, lyrics, language=None):
    import soundfile as sf
    from shared.alignment_v7 import validate_words
    duration=sf.info(path).duration
    with tempfile.TemporaryDirectory() as tmp:
        try:
            subprocess.run(
                [sys.executable, '-m', 'demucs', '--two-stems', 'vocals',
                 '-n', 'htdemucs', '-d', os.getenv('ALIGN_DEVICE', 'cpu'),
                 '-o', tmp, path],
                check=True, timeout=600, capture_output=True, text=True,
                errors='replace'
            )
        except subprocess.CalledProcessError as e:
            print('DEMUCS EXIT CODE:', e.returncode, flush=True)
            print('DEMUCS STDOUT:', e.stdout, flush=True)
            print('DEMUCS STDERR:', e.stderr, flush=True)
            raise RuntimeError(
                f'Demucs failed with exit code {e.returncode}. Check backend logs.'
            ) from e
        stem=str(Path(tmp)/'htdemucs'/Path(path).stem/'vocals.wav')
        if not lyrics.strip() or not language:
            segments,info=transcription_model().transcribe(stem,language=language or None,vad_filter=False)
            detected=' '.join(s.text.strip() for s in segments)
            language=info.language
            lyrics=lyrics.strip() or detected
        if not lyrics.strip():
            return dict(words=[],detected_language=language,warning='No lyrics detected.',transcript='')
        result=alignment_model().align(stem,lyrics,language=language)
        words=[dict(word=w.word.strip(),start=max(0,w.start),end=min(duration,w.end)) for s in result.segments for w in s.words if w.word.strip() and w.end>w.start]
        words=validate_words(words,duration)
        if ''.join(''.join(w['word'].split()) for w in words) != ''.join(lyrics.split()):
            raise RuntimeError('Forced alignment did not preserve all supplied lyrics; review the text and retry.')
        return dict(words=words,detected_language=language,transcript=lyrics,warning='Forced alignment on separated vocals. Review timing before export.',method='demucs+stable-ts')
