from shared.render_v7 import TEMPLATES, _background, _lyrics_frame
from shared.templates import CATALOG

def test_all_templates():
    assert len(TEMPLATES)==20
    frames=set()
    for k in TEMPLATES:
        im=_background(k,1.5,.5)
        assert im.size==(1080,1920)
        _lyrics_frame(im,[dict(word='Hello',start=0,end=2)],1,k)
        frames.add(im.tobytes())
    assert len(frames)==20
    assert len({v['category'] for v in CATALOG.values()})==5
