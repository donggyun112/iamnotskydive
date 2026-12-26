"""Render browser audit events outside of the observed context."""
import json,base64,sys
from pathlib import Path

def page():
    return Path(__file__).with_name('trail.html').read_text()

def make(folder):
    events=json.loads((folder/'pointer.json').read_text())
    rows=[json.loads(l) for l in (folder/'trace.jsonl').read_text().splitlines()]
    frames=[]
    for r in rows:
        if r['event'] not in ('frame','end'):continue
        f=folder/('end.jpg' if r['event']=='end' else f"frame-{r['n']}.jpg")
        if f.exists():frames.append([r['t'],'data:image/jpeg;base64,'+base64.b64encode(f.read_bytes()).decode()])
    data=dict(events=events,frames=frames,total=max(rows[-1]['t'],events[-1]['t'])+500)
    html=page()+'<script>replay('+json.dumps(data)+')</script>'
    (folder/'trail.html').write_text(html)
    return data
if __name__=='__main__':make(Path(sys.argv[1]))

async def stream(s,viewer,origin):
    import asyncio
    index=last=0
    while not viewer.is_closed():
        if not s.frames or s.frames[-1].n==last:
            await asyncio.sleep(.025)
            continue
        frame=s.frames[-1]
        last=frame.n
        batch=s.pointer_track[index:]
        index+=len(batch)
        pic='data:image/jpeg;base64,'+frame.pic if frame.delta['pixels'] or index==len(batch) or last==1 else None
        await viewer.evaluate('args=>update(...args)',[round((frame.at-s.started)*1000),pic,batch])
