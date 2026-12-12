from shared.precision import reconcile_lyrics

def w(t,i): return dict(word=t,start=i,end=i+1)
def test_case_punctuation():
    out,missing=reconcile_lyrics('Hello, WORLD!',[w('hello',0),w('world',1)])
    assert not missing and [x['word'] for x in out]==['Hello,','WORLD!']
def test_split_contraction():
    out,missing=reconcile_lyrics("I'm here",[w('I',0),w("'m",1),w('here',2)])
    assert not missing and out[0]['end']==2
def test_missing():
    out,missing=reconcile_lyrics('hello missing world',[w('hello',0),w('world',2)])
    assert missing==[1] and len(out)==2
def test_merged():
    out,missing=reconcile_lyrics('a lot',[w('alot',0)])
    assert missing==[0,1] and not out
