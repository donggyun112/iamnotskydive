"""Compare every worker mouse event to dispatched coordinates and explicit test inputs."""
import json
import sys
from pathlib import Path

def verify(folder):
    planned=json.loads((folder/'pointer.json').read_text())
    browser=json.loads((folder/'audit.json').read_text())
    fixture=[]
    with (folder/'trace.jsonl').open() as trace:
        for r in map(json.loads,trace):
            if r['event']=='fixture_input':
                x,y=r['point']
                fixture.append(dict(t=r['t'],kind=r['kind'],x=x,y=y))
    expected=sorted(planned+fixture,key=lambda e:e['t'])
    raw=[e for e in browser if e['kind']!='click']
    def matches(a,b):
        return a['kind']==b['kind'] and max(abs(a[k]-b[k]) for k in ['x','y'])<=1
    errors=[i for i,(a,b) in enumerate(zip(expected,raw)) if not matches(a,b)]
    clicks=[(a['x'],a['y']) for a in browser if a['kind']=='click']
    ups=[(a['x'],a['y']) for a in raw if a['kind']=='mouseup']
    result=dict(executor=len(planned),fixture=len(fixture),observed=len(raw),clicks=len(clicks),
                mismatches=len(errors)+abs(len(expected)-len(raw)),clicks_match_release=clicks==ups)
    print(folder,result)
    if errors:print('first mismatch',expected[errors[0]],raw[errors[0]])
    return result

if __name__=='__main__':
    for folder in sys.argv[1:]:
        r=verify(Path(folder))
        if r['mismatches'] or not r['clicks_match_release']:sys.exit(1)
