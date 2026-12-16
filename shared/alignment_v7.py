import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

def validate_words(words, duration):
    result=[]
    for item in words:
        word=str(item['word']).strip();start=float(item['start']);end=float(item['end'])
        if not word or not 0<=start<end<=duration+0.02: raise ValueError('Word timings must be inside selected clip')
        result.append({'word':word,'start':round(start,3),'end':round(end,3)})
    return sorted(result,key=lambda w:w['start'])

def approximate_alignment(lyrics,duration):
    # Fallback is explicitly NOT accurate alignment; user must review.
    words=re.findall(r'\S+',lyrics,flags=re.UNICODE)
    if not words:return []
    unit=duration/len(words)
    return [{'word':w,'start':round(i*unit,3),'end':round((i+1)*unit,3)} for i,w in enumerate(words)]

MODEL_SIZE='large-v3-turbo'
# Decoder settings used by the app. eval/asr_grid.py scores candidate settings
# with this same transcribe_words() function, so a tuned configuration can be
# copied here and the app runs exactly what was measured.
PRODUCTION_DECODE={'vad_filter':False}

@lru_cache(maxsize=2)
def get_model(model_size=MODEL_SIZE):
    """Load each Whisper model once per process instead of once per request."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError('Install optional faster-whisper dependency for automatic alignment') from exc
    return WhisperModel(model_size,device='cpu',compute_type='int8')

def transcribe_words(wav_path, language=None, model_size=MODEL_SIZE, **decode):
    """Return (words, info) with word timestamps relative to the start of wav_path."""
    options={**PRODUCTION_DECODE,**decode}
    segments, info=get_model(model_size).transcribe(wav_path,language=language or None,word_timestamps=True,**options)
    words=[]
    for segment in segments:
        for w in segment.words or []:
            if w.start is not None and w.end is not None and w.end>w.start:
                words.append({'word':w.word.strip(),'start':round(w.start,3),'end':round(w.end,3)})
    return words, info

# The CTC aligner places words precisely but occasionally drags one far across
# the clip (a misheard word, or a line it cannot hear over the music). Whisper
# gives an independent estimate, so for every word both agree on, keep the
# aligner's timing unless it is more than CTC_MAX_SHIFT seconds from Whisper's.
# CTC_RETIME_WHISPER: re-time Whisper's own transcript when no lyrics are given.
# CTC_GUARD_LYRICS: also check force-aligned user lyrics against Whisper.
# All set from eval/analysis/ctc_summary.md.
CTC_RETIME_WHISPER=True
CTC_GUARD_LYRICS=True
CTC_MAX_SHIFT=2.0

def _norm(word):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',str(word)).casefold())

def guard_retiming(aligned, whisper_words, max_shift=CTC_MAX_SHIFT):
    """Per word, take the aligner's timing unless it strays far from Whisper's.

    Words are matched in order by normalized text, so this works both for a
    re-timed Whisper transcript (identical words) and for user lyrics that
    differ from what Whisper heard. Words Whisper did not hear keep the
    aligner's timing.
    """
    if not whisper_words:
        return aligned
    out=list(aligned)
    sm=SequenceMatcher(None,[_norm(w['word']) for w in aligned],
                       [_norm(w['word']) for w in whisper_words],autojunk=False)
    for tag,i1,i2,j1,j2 in sm.get_opcodes():
        if tag!='equal':
            continue
        for i,j in zip(range(i1,i2),range(j1,j2)):
            if abs(aligned[i]['start']-whisper_words[j]['start'])>max_shift:
                out[i]={'word':aligned[i]['word'],'start':whisper_words[j]['start'],
                        'end':whisper_words[j]['end'],'score':None}
    return out

def _ctc(wav_path, text, language):
    """Forced-align text, or return (None, reason) if the aligner is unavailable or fails."""
    try:
        from shared.ctc_align import force_align
        return force_align(wav_path, text, language), None
    except RuntimeError as exc:  # optional dependency not installed / model missing
        return None, str(exc)
    except ValueError as exc:  # text unalignable for this audio
        return None, str(exc)

def align_clip(wav_path, lyrics, language=None, whisper_words=None):
    """Time words in a clip.

    With lyrics: forced alignment of exactly those words (CTC), checked against
    Whisper's timings (pass whisper_words from an earlier transcription of the
    same clip to skip re-running Whisper), falling back to Whisper if the
    aligner is unavailable. Without lyrics: Whisper transcribes, re-timed by
    the aligner. Responses include the raw Whisper words for later reuse.
    """
    lyrics=(lyrics or '').strip()
    reason=None
    if lyrics:
        words, reason=_ctc(wav_path, lyrics, language)
        if words is not None:
            method='ctc-forced-alignment'
            if CTC_GUARD_LYRICS:
                if not whisper_words:
                    try:
                        whisper_words, _=transcribe_words(wav_path, language)
                    except RuntimeError:
                        whisper_words=None
                if whisper_words:
                    words, method=guard_retiming(words, whisper_words), 'ctc-forced-alignment+whisper-guard'
            return {'words':words,'detected_language':language or None,'provided_lyrics':lyrics,
                    'method':method,'whisper_words':whisper_words or [],
                    'warning':'Lyrics were force-aligned to the audio. Spot-check the timings before rendering.'}
    raw, info=transcribe_words(wav_path, language)
    words, method=raw, 'whisper'
    if not lyrics and CTC_RETIME_WHISPER and raw:
        retimed, reason=_ctc(wav_path, ' '.join(w['word'] for w in raw), language or info.language)
        if retimed is not None:
            words, method=guard_retiming(retimed, raw), 'whisper+ctc'
    warning='Review each word. Timings come from Whisper transcription.'
    if lyrics:
        warning=f'Forced alignment unavailable ({reason}); showing Whisper transcription instead of your lyrics.'
    return {'words':words,'detected_language':info.language,'provided_lyrics':lyrics,
            'method':method,'whisper_words':raw,'warning':warning}


def preserve_alignment_on_edit(old_words, edited_lyrics, duration):
    """Keep timings of unchanged Whisper words; interpolate only changed spans.

    This is an editing convenience, NOT forced alignment. New words must be
    listened to and checked. Original elongated word intervals stay intact.
    """
    tokens=re.findall(r'\S+', edited_lyrics, flags=re.UNICODE)
    if not tokens:return []
    old=validate_words(old_words,duration) if old_words else []
    if not old:return approximate_alignment(edited_lyrics,duration)
    matcher=SequenceMatcher(None,[w['word'].casefold().strip('.,!?') for w in old],
                            [w.casefold().strip('.,!?') for w in tokens],autojunk=False)
    out=[None]*len(tokens)
    for tag,i1,i2,j1,j2 in matcher.get_opcodes():
        if tag=='equal':
            for i,j in zip(range(i1,i2),range(j1,j2)):
                out[j]={'word':tokens[j],'start':old[i]['start'],'end':old[i]['end']}
        elif tag=='replace' and (i2-i1)==(j2-j1):
            # Simple corrections (one misspelling for one word) retain duration.
            for i,j in zip(range(i1,i2),range(j1,j2)):
                out[j]={'word':tokens[j],'start':old[i]['start'],'end':old[i]['end']}
    # Insertions/deletions: estimate only the unmatched interval.
    i=0
    while i<len(out):
        if out[i] is not None:i+=1;continue
        j=i
        while j<len(out) and out[j] is None:j+=1
        left=out[i-1]['end'] if i else 0.0
        right=out[j]['start'] if j<len(out) else float(duration)
        if right<=left:
            # No gap between adjacent anchored words: preserve anchors and
            # give inserted words a small interval near the boundary.
            right=min(float(duration),left+0.05*(j-i))
            left=max(0.0,right-0.05*(j-i))
        step=(right-left)/(j-i)
        for k in range(i,j):
            out[k]={'word':tokens[k],'start':round(left+(k-i)*step,3),
                    'end':round(left+(k-i+1)*step,3)}
        i=j
    return out
