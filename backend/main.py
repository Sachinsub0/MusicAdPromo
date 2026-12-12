import os,tempfile,asyncio
from starlette.concurrency import run_in_threadpool
from fastapi import FastAPI,UploadFile,File,Form,HTTPException
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
import json
from shared.render_v7 import render_mp4,TEMPLATES
from pydantic import BaseModel
from shared.audio import load_audio,propose_hooks,clip_audio,wav_bytes
from shared.alignment_v7 import align_clip,validate_words

app=FastAPI(title='MusicAdPromo V12 API')
heavy_lock=asyncio.Lock()

@app.middleware('http')
async def serialize_heavy_requests(request, call_next):
    if request.url.path in {'/v7/hooks','/v7/preview','/v7/align','/v7/render'}:
        if heavy_lock.locked():
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail':'Backend busy; retry shortly.'}, status_code=503)
        async with heavy_lock:
            return await call_next(request)
    return await call_next(request)
origins = [origin.strip() for origin in os.getenv('CORS_ORIGINS', 'https://musicpromo.studio,https://www.musicpromo.studio,https://music-ad-promo-three.vercel.app,http://localhost:3000').split(',') if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=['*'], allow_headers=['*'], expose_headers=['Content-Disposition'])
MAX_BYTES=200*1024*1024

async def receive(audio):
    # UploadFile is a SpooledTemporaryFile: check its size without reading
    # an oversized upload into another large bytes object.
    await audio.seek(0)
    audio.file.seek(0, os.SEEK_END)
    size=audio.file.tell()
    await audio.seek(0)
    if size>MAX_BYTES:
        raise HTTPException(413,f'Audio file exceeds 200 MB ({size/1024/1024:.1f} MB received)')
    data=await audio.read()
    try:return load_audio(data, filename=audio.filename or "upload.mp3")
    except Exception as e:raise HTTPException(422,f'Unable to decode audio: {e}')

@app.get('/health')
def health():return {'status':'ok','version':'12-pixabay'}

@app.post('/v7/hooks')
async def hooks(audio:UploadFile=File(...),duration:int=Form(15)):
    if not 10<=duration<=25:raise HTTPException(422,'Duration must be 10–25 seconds')
    y,sr=await receive(audio)
    try:choices=propose_hooks(y,sr,duration)
    except ValueError as e:raise HTTPException(422,str(e))
    return {'duration':round(len(y)/sr,2),'hooks':choices,'method':'RMS + onset heuristic'}

@app.post('/v7/preview')
async def preview(audio:UploadFile=File(...),start:float=Form(...),duration:int=Form(15)):
    y,sr=await receive(audio)
    try:segment=clip_audio(y,sr,start,duration)
    except ValueError as e:raise HTTPException(422,str(e))
    return Response(wav_bytes(segment,sr),media_type='audio/wav')

@app.post('/v7/align')
async def align(audio:UploadFile=File(...),start:float=Form(...),duration:int=Form(15),lyrics:str=Form(''),language:str=Form('')):
    y,sr=await receive(audio)
    try:segment=clip_audio(y,sr,start,duration)
    except ValueError as e:raise HTTPException(422,str(e))
    with tempfile.NamedTemporaryFile(suffix='.wav',delete=False) as f:
        f.write(wav_bytes(segment,sr));path=f.name
    try:return await run_in_threadpool(align_clip,path,lyrics,language)
    except RuntimeError as e:raise HTTPException(503,str(e))
    finally:os.unlink(path)

class TimingPayload(BaseModel):
    duration:float
    words:list[dict]

@app.post('/v7/validate-timings')
def validate_timings(payload:TimingPayload):
    try:return {'words':validate_words(payload.words,payload.duration)}
    except (ValueError,KeyError,TypeError) as e:raise HTTPException(422,str(e))

@app.get('/v7/templates')
def templates():
    return {'templates':TEMPLATES}

@app.get('/v12/footage/{template}')
def footage(template:str):
    from shared.pixabay import options
    try:return {'clips':[{k:v for k,v in c.items() if k!='url'} for c in options(template)]}
    except ValueError as e:raise HTTPException(422,str(e))
    except RuntimeError as e:raise HTTPException(503,str(e))

@app.post('/v7/render')
async def render(audio:UploadFile=File(...),start:float=Form(...),duration:int=Form(15),template:str=Form('skyline'),words_json:str=Form('[]'),clip_id:int=Form(0)):
    if not 10<=duration<=25:raise HTTPException(422,'Duration must be 10–25 seconds')
    if template not in TEMPLATES:raise HTTPException(422,'Invalid scene template')
    try:
        words=json.loads(words_json)
        if not isinstance(words,list):raise ValueError('words_json must be a list')
        words=validate_words(words,duration)
    except (ValueError,TypeError,KeyError) as exc:raise HTTPException(422,f'Invalid lyric timings: {exc}')
    y,sr=await receive(audio)
    try:
        segment=clip_audio(y,sr,start,duration)
        data=await run_in_threadpool(render_mp4,segment,sr,template,words,clip_id)
    except ValueError as exc:raise HTTPException(422,str(exc))
    except Exception as exc:raise HTTPException(500,f'Video rendering failed: {exc}')
    return Response(content=data,media_type='video/mp4',headers={'Content-Disposition':'attachment; filename="musicadpromo-v12.mp4"'})

@app.post('/v9/edit-lyrics')
def edit_lyrics(payload: dict):
    from shared.alignment_v7 import preserve_alignment_on_edit
    try:
        old_words = payload.get('old_words', payload.get('words', payload.get('original_words')))
        edited_lyrics = payload.get('edited_lyrics', payload.get('lyrics', payload.get('editedLyrics')))
        duration = float(payload['duration'])
        if not isinstance(old_words, list) or not isinstance(edited_lyrics, str):
            raise ValueError('Expected old_words (or words), edited_lyrics (or lyrics), and duration')
        if not 10 <= duration <= 25:
            raise ValueError('Duration must be 10–25 seconds')
        words = preserve_alignment_on_edit(old_words, edited_lyrics, duration)
        words = validate_words(words, duration)
        return {'words': words, 'lyrics': edited_lyrics, 'duration': duration}
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, f'Invalid edited lyrics: {exc}')
