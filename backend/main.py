import atexit
import json
import logging
import os,tempfile
from contextlib import asynccontextmanager

from fastapi import FastAPI,UploadFile,File,Form,HTTPException
from fastapi.responses import Response
from posthog import Posthog
from pydantic import BaseModel
from shared.render_v7 import render_mp4,TEMPLATES
from shared.audio import load_audio,propose_hooks,clip_audio,wav_bytes
from shared.alignment_v7 import align_clip,validate_words

try:
    from posthog.integrations.asgi import PosthogASGIMiddleware
except ImportError:
    PosthogASGIMiddleware = None

try:
    from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
    from opentelemetry.logs import SeverityNumber
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
except ImportError:
    OTLPLogExporter = SeverityNumber = LoggerProvider = BatchLogRecordProcessor = None

logger = logging.getLogger(__name__)
_posthog_token = os.getenv("POSTHOG_PROJECT_TOKEN", "").strip()
_posthog_host = os.getenv("POSTHOG_HOST", "").strip()
posthog_client = None
posthog_log_provider = None
posthog_log = None

if _posthog_token and _posthog_host and LoggerProvider is not None:
    try:
        posthog_log_provider = LoggerProvider(shutdown_on_exit=False)
        posthog_log_exporter = OTLPLogExporter(
            endpoint=f"{_posthog_host.rstrip('/')}/i/v1/logs",
            headers={"Authorization": f"Bearer {_posthog_token}"},
            timeout=3,
        )
        posthog_log_provider.add_log_record_processor(
            BatchLogRecordProcessor(posthog_log_exporter)
        )
        posthog_log = posthog_log_provider.get_logger("musicadpromo.posthog_logs")
    except Exception:
        posthog_log_provider = None
        logger.warning("PostHog log capture could not be configured")


def emit_posthog_log(event, **attributes):
    if posthog_log is None:
        return
    try:
        posthog_log.emit(
            body=event,
            attributes={"event": event, **attributes},
            severity_number=SeverityNumber.INFO,
            severity_text="INFO",
        )
    except Exception:
        pass


if _posthog_token:
    posthog_options = {
        "enable_exception_autocapture": True,
        "max_retries": 0,
        "timeout": 3,
    }
    if _posthog_host:
        posthog_options["host"] = _posthog_host
    posthog_client = Posthog(_posthog_token, **posthog_options)
    atexit.register(posthog_client.shutdown)
elif os.getenv("APP_ENV", "development").lower() != "production":
    logger.warning(
        "POSTHOG_PROJECT_TOKEN variable required by PostHog is missing or un-configured, "
        "this causes events to be silently missed. This error stops appearing once "
        "POSTHOG_PROJECT_TOKEN is configured"
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if posthog_client is not None:
        try:
            posthog_client.flush(timeout_seconds=3)
        except Exception:
            logger.exception("Unable to flush PostHog events during shutdown")
    if posthog_log_provider is not None:
        try:
            posthog_log_provider.force_flush(timeout_millis=3000)
        except Exception:
            logger.exception("Unable to flush PostHog logs during shutdown")
        finally:
            posthog_log_provider.shutdown(timeout_millis=3000)


app=FastAPI(title='MusicAdPromo v8 API', lifespan=lifespan)
app.state.posthog = posthog_client
if posthog_client is not None and PosthogASGIMiddleware is not None:
    app.add_middleware(PosthogASGIMiddleware, client=posthog_client)
elif posthog_client is not None:
    @app.exception_handler(Exception)
    async def capture_unhandled_exception(_, exc: Exception):
        posthog_client.capture_exception(exc)
        raise exc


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
def health():return {'status':'ok','version':'8-creative'}

@app.post('/v7/hooks')
async def hooks(audio:UploadFile=File(...),duration:int=Form(15)):
    if not 10<=duration<=25:raise HTTPException(422,'Duration must be 10–25 seconds')
    y,sr=await receive(audio)
    try:choices=propose_hooks(y,sr,duration)
    except ValueError as e:raise HTTPException(422,str(e))
    emit_posthog_log(
        "audio_hook_suggestions_generated",
        duration_seconds=duration,
        suggestion_count=len(choices),
    )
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
    try:return align_clip(path,lyrics,language)
    except RuntimeError as e:raise HTTPException(503,str(e))
    finally:os.unlink(path)

class TimingPayload(BaseModel):
    duration:float
    words:list[dict]

@app.post('/v7/validate-timings')
def validate_timings(payload:TimingPayload):
    try:
        validated_words=validate_words(payload.words,payload.duration)
    except (ValueError,KeyError,TypeError) as e:raise HTTPException(422,str(e))
    emit_posthog_log(
        "timing_validation_completed",
        duration_seconds=payload.duration,
        word_count=len(validated_words),
    )
    return {'words':validated_words}

@app.get('/v7/templates')
def templates():
    return {'templates':TEMPLATES}

@app.post('/v7/render')
async def render(audio:UploadFile=File(...),start:float=Form(...),duration:int=Form(15),template:str=Form('skyline'),words_json:str=Form('[]')):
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
        data=render_mp4(segment,sr,template,words)
    except ValueError as exc:raise HTTPException(422,str(exc))
    except Exception as exc:raise HTTPException(500,f'Video rendering failed: {exc}')
    emit_posthog_log(
        "video_render_completed",
        duration_seconds=duration,
        template=template,
        word_count=len(words),
    )
    return Response(content=data,media_type='video/mp4',headers={'Content-Disposition':'attachment; filename="musicadpromo-v8.mp4"'})
