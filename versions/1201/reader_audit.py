import sys,json,base64,statistics
from pathlib import Path
from screen_reader import request
from conversation import fingerprint
from proposal_audit import audit
p=Path(sys.argv[1])
audit(p)
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
sent={r['frame']:r for r in a if r['event']=='reader_sent'}
results={r['frame']:r for r in a if r['event']=='reader_result'}
dur=[]
report=[]
for n,r in sent.items():
    path=p/f'reader-{n}.jpg'
    if not path.exists():path=p/f'frame-{n}.jpg'
    assert r['digest']==fingerprint(request(base64.b64encode(path.read_bytes()).decode()))
    if n in results:
        assert results[n]['digest']==r['digest']
        dur.append(results[n]['t']-r['t'])
latest=None
for r in a:
    if r['event']=='reader_result':latest=r['frame']
    if r['event']=='reader_attached':
        assert r['frame']==(latest if latest is not None and latest<=r['latest'] else None)
for i,t in enumerate(json.loads((p/'conversation.json').read_text())['turns'],1):
    meta=json.loads(t['user']['content'][0]['text'])
    n=meta['latest_frame']
    info=meta.get('screen_reading')
    attach=next(x for x in a if x['event']=='reader_attached' and x['latest']==n and x['step']==i)
    src=attach['frame']
    if src is None:assert not info
    else:
        assert src<=n and info['frame']==src and info['facts']==results[src]['facts']
        if 'age_ms' in attach:assert info['age_ms']==attach['age_ms'] and info['frame_gap']==n-src
    report.append(dict(turn=i,frame=n,reader=info,decision=json.loads(t['assistant']['content'])))
for name,rows in [('readings',report),('fixture',[r for r in a if r['event']=='fixture_tool'])]:
    (p/(name+'.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2))
decisions=[r for r in a if r['event']=='sent']
overlap=0
for d in decisions:
    end=next((r['t'] for r in a if r['event']=='stream_end' and r['step']==d['step'] and r['t']>=d['t']),a[-1]['t'])
    overlap+=any(r['t']<end and results[n]['t']>d['t'] for n,r in sent.items() if n in results)
print('read',len(results),'of',len(sent),'median ms',statistics.median(dur) if dur else None,'overlap',overlap,'of',len(decisions))
