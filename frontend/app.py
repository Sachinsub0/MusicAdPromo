import logging
import os,sys,io,json,requests,streamlit as st
from posthog import Posthog
import pandas as pd
sys.path.insert(0,os.path.dirname(os.path.dirname(__file__)))
from shared.alignment_v7 import approximate_alignment, preserve_alignment_on_edit

st.set_page_config(page_title='MusicAdPromo v8',page_icon='🎵',layout='wide')
st.title('🎵 MusicAdPromo v8')
st.caption('Choose the hook. Correct the lyrics. Create your promo.')
# Anonymous product analytics. No audio, lyrics, filenames, or user identity is sent.
@st.cache_resource
def get_posthog(project_token, host):
    return Posthog(project_api_key=project_token, host=host)

try:
    _ph_key = st.secrets.get('POSTHOG_PROJECT_TOKEN', os.getenv('POSTHOG_PROJECT_TOKEN', '')).strip()
    _ph_host = st.secrets.get('POSTHOG_HOST', os.getenv('POSTHOG_HOST', '')).strip()
except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
    _ph_key = os.getenv('POSTHOG_PROJECT_TOKEN', '').strip()
    _ph_host = os.getenv('POSTHOG_HOST', '').strip()

if os.getenv('APP_ENV', 'development').lower() != 'production':
    for variable, value in (
        ('POSTHOG_PROJECT_TOKEN', _ph_key),
        ('POSTHOG_HOST', _ph_host),
    ):
        if not value:
            logging.getLogger(__name__).warning(
                f'{variable} variable required by PostHog is missing or un-configured, '
                f'this causes events to be silently missed. This error stops appearing once {variable} is configured'
            )

def track(event, **properties):
    if not _ph_key or not _ph_host:
        return
    try:
        get_posthog(_ph_key, _ph_host).capture(
            event=event,
            properties={'app_version': 'v8', **properties},
        )
    except Exception:
        pass

BASE=os.environ.get('BACKEND_URL','http://127.0.0.1:8000').rstrip('/')
audio=st.file_uploader('Upload your song (up to 200 MB)',type=['mp3','wav','m4a'])
duration=st.slider('Promo duration (seconds)',10,25,15)
if not audio:st.stop()
if audio.size>200*1024*1024:
    st.error(f'Song is {audio.size/1024/1024:.1f} MB; maximum is 200 MB.')
    st.stop()
raw=audio.getvalue();name=audio.name
key=(name,len(raw),duration)
if st.session_state.get('song_key')!=key:
    st.session_state.song_key=key
    st.session_state.pop('hooks',None)
    st.session_state.pop('timings',None)
    st.session_state.pop('selection',None)
    st.session_state.pop('rendered_mp4',None)
    st.session_state.pop('lyric_text',None)
    st.session_state.pop('timings_lyrics',None)
    track('song_uploaded', size_mb=round(len(raw)/(1024*1024), 2), duration_seconds=duration)

def send(path,fields):
    try:
        r=requests.post(BASE+path,files={'audio':(name,raw,'application/octet-stream')},data=fields,timeout=180)
        if not r.ok:
            try:
                detail=r.json().get('detail',r.text)
            except ValueError:
                detail=r.text[:800]
            track('backend_request_failed', endpoint=path, status_code=r.status_code)
            st.error(f'Backend rejected the request (HTTP {r.status_code}): {detail}')
            return None
        return r
    except requests.RequestException as exc:
        track('backend_request_failed', endpoint=path, error_type=type(exc).__name__)
        st.error(f'Backend connection error: {exc}');return None

if st.button('Find five recommended sections'):
    track('hook_analysis_started', duration_seconds=duration)
    with st.spinner('Analyzing song energy and onsets...'):
        r=send('/v7/hooks',{'duration':duration})
        if r is not None:
            st.session_state.hooks=r.json()
            st.session_state.selection=None
            track('hook_analysis_completed', duration_seconds=duration)

hooks=st.session_state.get('hooks')
if hooks:
    song_duration=hooks['duration']
    st.caption('Suggestions are ranked by energy and onset activity, not lyrical catchiness.')
    options=[f"#{i+1} · {h['start']:.1f}s–{h['end']:.1f}s" for i,h in enumerate(hooks['hooks'])]
    choice=st.radio('Select a recommended hook or your own section',options+['Custom section'])
    if choice=='Custom section':
        start=st.slider('Start time (seconds)',0.0,max(0.0,float(song_duration-duration)),0.0,step=0.1)
    else:start=float(hooks['hooks'][options.index(choice)]['start'])
    st.info(f'Selected: {start:.1f}s–{start+duration:.1f}s')
    if st.button('Preview selected audio'):
        track('audio_preview_requested', duration_seconds=duration)
        r=send('/v7/preview',{'start':start,'duration':duration})
        if r is not None:st.audio(r.content,format='audio/wav')
    st.subheader('Transcribed lyrics — editable')
    st.caption('Transcribe first, then fix any missed or incorrect words directly in the box. You can also paste your own lyrics.')
    language=st.text_input('Language code (optional, e.g. es, hi, en)',value='')
    if st.button('Transcribe selected clip with word timestamps'):
        track('transcription_started')
        with st.spinner('Running Whisper...'):
            r=send('/v7/align',{'start':start,'duration':duration,'lyrics':'','language':language})
            if r is not None:
                result=r.json()
                words=result.get('words',[])
                st.session_state.timings=words
                track('transcription_completed', word_count=len(words))
                transcribed=' '.join(w['word'] for w in words)
                st.session_state.lyric_text=transcribed
                st.session_state.timings_lyrics=transcribed
                st.session_state.pop('rendered_mp4',None)
                st.warning(result.get('warning','Review the transcription and timings.'))
                st.caption('Detected language: '+str(result.get('detected_language','unknown')))
                st.rerun()
    lyrics=st.text_area('Lyrics for selected section',key='lyric_text',height=180,
                        placeholder='Transcribed lyrics appear here. Edit them freely, or paste your own.',
                        help='You can edit any words, including non-English lyrics. Apply changes to refresh timing rows.')
    if st.button('Apply edited lyrics to timing rows',disabled=not lyrics.strip()):
        # Edits to words cannot be assumed to preserve exact timestamps. Generate
        # an explicitly approximate draft for manual correction, never silently
        # retain timings for words that no longer match the text box.
        existing=st.session_state.get('timings',[])
        new_tokens=lyrics.split()
        old_tokens=[w['word'] for w in existing]
        if new_tokens==old_tokens:
            st.info('Lyrics already match the timing rows.')
        else:
            st.session_state.timings=preserve_alignment_on_edit(existing,lyrics,duration)
            track('lyrics_edited')
            st.session_state.timings_lyrics=lyrics
            st.session_state.pop('rendered_mp4',None)
            st.warning('Text changes applied. Existing word timings were preserved where possible; newly inserted words have estimated timings. Review them before rendering.')
            st.rerun()
    if 'timings' in st.session_state:
        st.subheader('Review and edit word timing')
        df=pd.DataFrame(st.session_state.timings,columns=['word','start','end'])
        edited=st.data_editor(df,num_rows='dynamic',hide_index=True,key='editor')
        if lyrics.split()!=[str(w) for w in edited['word'].tolist()]:
            st.warning('The lyrics text box and timing rows differ. Click “Apply edited lyrics to timing rows” before rendering.')
        if st.button('Validate and export timing JSON'):
            try:
                rows=edited.to_dict('records')
                track('timing_validation_requested', word_count=len(rows))
                response=requests.post(BASE+'/v7/validate-timings',json={'duration':duration,'words':rows},timeout=30)
                response.raise_for_status()
                st.download_button('Download corrected timings',data=response.text,file_name='lyric_timings.json',mime='application/json',on_click=lambda: track('timing_download_clicked', word_count=len(rows)))
            except Exception as e:st.error(f'Invalid timings: {e}')
    st.divider()
    st.subheader('Create your lyric promo')
    from shared.templates import CATALOG, TEMPLATES
    from pathlib import Path
    try:
        response=requests.get(BASE+'/v7/templates',timeout=15)
        response.raise_for_status()
        supported=response.json()['templates']
    except Exception as exc:
        st.error(f'Cannot verify backend templates: {exc}')
        st.stop()
    category=st.radio('Style category',['All','Energy','Emotional','Nature','Dreamy','Experimental'],horizontal=True)
    available=[k for k,v in CATALOG.items() if k in supported and (category=='All' or v['category']==category)]
    if not available:
        st.warning('No supported templates in this category. Deploy the V8 backend.')
        st.stop()
    if len(supported)<20: st.warning('Backend has fewer than 20 templates. Deploy V8 to unlock all styles.')
    if st.session_state.get('chosen_template') not in available: st.session_state.chosen_template=available[0]
    cols=st.columns(4)
    for i,k in enumerate(available):
        with cols[i%4]:
            st.image(str(Path(__file__).parent.parent/'assets'/'thumbnails'/f'{k}.jpg'),use_column_width=True)
            if st.button(TEMPLATES[k],key=f'template_{k}'):
                st.session_state.chosen_template=k
                track('template_selected', template=k)
    template=st.session_state.chosen_template
    st.info('Selected: '+TEMPLATES[template])
    if st.button('Generate MP4 video',type='primary'):
        track('video_generation_started', template=template, duration_seconds=duration)
        words=[]
        if 'timings' in st.session_state:
            words=edited.to_dict('records')
            if lyrics.split()!=[str(w['word']) for w in words]:
                st.error('Apply your edited lyrics to timing rows before rendering, so the MP4 uses the correct text.')
                st.stop()
        with st.spinner('Rendering your MP4 clip (may take a minute)...'):
            r=send('/v7/render',{'start':start,'duration':duration,'template':template,'words_json':json.dumps(words)})
            if r is not None:
                st.session_state.rendered_mp4=r.content
                st.session_state.rendered_key=(name,len(raw),duration,start,template)
                track('video_generated', template=template, duration_seconds=duration)
    if st.session_state.get('rendered_mp4') and st.session_state.get('rendered_key')==(name,len(raw),duration,start,template):
        st.video(st.session_state.rendered_mp4)
        st.download_button('Download MP4',data=st.session_state.rendered_mp4,file_name='MusicAdPromo-v8.mp4',mime='video/mp4',on_click=lambda: track('download_clicked',template=template))
else:st.caption('Click Find five recommended sections to begin.')

