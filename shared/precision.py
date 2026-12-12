"""Isolated CPU/INT8 alignment; optional vocal separation, no cached models."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def precision_align(path, lyrics, language=None):
    # A separate process returns all model memory to the OS on exit.
    with tempfile.TemporaryDirectory() as tmp:
        request = Path(tmp) / 'request.json'
        output = Path(tmp) / 'result.json'
        request.write_text(json.dumps(dict(path=str(Path(path).resolve()), lyrics=lyrics, language=language)))
        env = dict(os.environ, OMP_NUM_THREADS='2', MKL_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
        try:
            subprocess.run([sys.executable, '-m', 'shared.precision', str(request), str(output)],
                           check=True, timeout=180, env=env)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('Alignment timed out. Try a shorter clip.') from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f'Alignment worker exited with code {exc.returncode}; check Render logs and memory metrics.') from exc
        return json.loads(output.read_text())


def _worker(path, lyrics, language):
    import soundfile as sf
    from shared.alignment_v7 import validate_words
    duration = sf.info(path).duration
    if not 0 < duration <= 25.05:
        raise ValueError('Alignment requires a selected clip of at most 25 seconds.')
    warnings = []
    with tempfile.TemporaryDirectory() as tmp:
        source = path
        separated = False
        if os.getenv('VOCAL_SEPARATION', '0') == '1':
            try:
                subprocess.run([sys.executable, '-m', 'demucs', '--two-stems', 'vocals', '-n', 'htdemucs', '-d', 'cpu', '--jobs', '1', '-o', tmp, path], check=True, timeout=60)
                stem = Path(tmp) / 'htdemucs' / Path(path).stem / 'vocals.wav'
                if not stem.is_file():
                    raise RuntimeError('Missing vocal stem')
                source = str(stem)
                separated = True
            except (subprocess.SubprocessError, OSError, RuntimeError) as exc:
                print(f'Demucs unavailable: {exc}', flush=True)
                warnings.append('Vocal separation failed; using original mix.')
        import stable_whisper
        # One CTranslate2 model for both transcription and forced alignment.
        model = stable_whisper.load_faster_whisper(os.getenv('ALIGN_MODEL', 'large-v3-turbo'), device='cpu', compute_type='int8', cpu_threads=2, num_workers=1)
        lyrics = lyrics.strip()
        language = language or None
        if not lyrics or not language:
            result = model.transcribe(source, language=language, word_timestamps=True, vad=False)
            language = result.language or language
            if not lyrics:
                lyrics = result.text.strip()
            else:
                result = None
        else:
            result = None
        if not lyrics:
            return dict(words=[], detected_language=language, transcript='', warning='No lyrics detected.')
        if result is None:
            result = model.align(source, lyrics, language=language)
            method = 'forced-alignment'
        else:
            method = 'transcription'
        words = []
        for segment in result.segments:
            for w in segment.words or []:
                start, end = max(0, w.start), min(duration, w.end)
                if w.word.strip() and end > start:
                    words.append(dict(word=w.word.strip(), start=start, end=end))
        words = validate_words(words, duration)
        if method == 'forced-alignment' and ''.join(''.join(w['word'].split()) for w in words) != ''.join(lyrics.split()):
            raise RuntimeError('Forced alignment did not preserve all supplied lyrics; review text and retry.')
        warnings.append(('Separated vocals' if separated else 'Original mix') + ': review word timings before export.')
        return dict(words=words, detected_language=language, transcript=lyrics, warning=' '.join(warnings), method=method)


if __name__ == '__main__':
    request = json.loads(Path(sys.argv[1]).read_text())
    Path(sys.argv[2]).write_text(json.dumps(_worker(**request), ensure_ascii=False))
