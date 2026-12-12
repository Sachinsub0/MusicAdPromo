import os,time,threading,requests
from urllib.parse import urlparse
from shared.templates import TEMPLATES
QUERIES=dict(zip(TEMPLATES, ['sports car night','city skyline night','concert lights','ocean sunset','rain water','night sky stars','graffiti street','fire flames','sunset clouds','vintage street','rainforest','black white city','gold jewelry','desert dunes','underwater ocean','computer lights','misty forest','train window','snow mountains','colorful liquid']))
cache={}; lock=threading.Lock()
def trusted(url):
    p=urlparse(url);return p.scheme=='https' and p.hostname=='cdn.pixabay.com'
def options(template):
    if template not in QUERIES:raise ValueError('Unknown template')
    with lock:
        if template in cache and time.monotonic()-cache[template][0]<86400:return cache[template][1]
        key=os.getenv('PIXABAY_API_KEY')
        if not key:raise RuntimeError('Set PIXABAY_API_KEY on Render')
        try:
            r=requests.get('https://pixabay.com/api/videos/',params=dict(key=key,q=QUERIES[template],video_type='film',safesearch='true',per_page=50),timeout=15);r.raise_for_status();hits=r.json()['hits']
        except (requests.RequestException,ValueError,KeyError):raise RuntimeError('Pixabay search failed; check API key or retry') from None
        clips=[]
        for h in hits:
            if h.get('duration',0)<25:continue
            for v in sorted(h.get('videos',{}).values(),key=lambda v:v.get('size',0)):
                if min(v.get('width',0),v.get('height',0))<1080 or not trusted(v.get('url','')) or not 0<v.get('size',0)<=150*1024**2:continue
                clips.append(dict(id=h['id'],url=v['url'],thumbnail=v.get('thumbnail',''),width=v['width'],height=v['height'],duration=h['duration'],author=h.get('user',''),page=h.get('pageURL','')));break
        clips.sort(key=lambda c:c['height']>c['width'],reverse=True);clips=clips[:3];cache[template]=(time.monotonic(),clips);return clips

def download(template,clip_id,path):
    clips=options(template);c=next((c for c in clips if c['id']==clip_id),None) if clip_id else next(iter(clips),None)
    if not c:raise RuntimeError('No qualifying footage; choose another template')
    try:
        with requests.get(c['url'],stream=True,timeout=(10,30),allow_redirects=False) as r:
            if r.status_code!=200:raise RuntimeError('Footage unavailable')
            total=0;deadline=time.monotonic()+90
            with open(path,'wb') as f:
                for chunk in r.iter_content(1024*1024):
                    total+=len(chunk)
                    if total>150*1024**2 or time.monotonic()>deadline:raise RuntimeError('Footage download exceeded limits')
                    f.write(chunk)
    except requests.RequestException:raise RuntimeError('Footage download failed') from None
