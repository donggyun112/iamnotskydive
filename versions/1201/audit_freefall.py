from pathlib import Path
import json,sys,base64,statistics,numpy as np
from temporal import restore,decode
from conversation import fingerprint
p=Path(sys.argv[1])
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
d=json.loads((p/'conversation.json').read_text())
sent={r['message_digest'] for r in a if r['event']=='sent'}
assert not any(e['event'] in ['packet_receipt','reader_sent'] for e in a)
zoom=0
for t in d['turns']:
    u=t['user']
    m=[dict(role='system',content=d['config']['system']),u]
    assert fingerprint(m) in sent
    c=u['content'];v=json.loads(c[0]['text'])
    assert not {'changes','interval','proposal_history','execution_updates'}.intersection(v)
    imgs=[x['image_url']['url'] for x in c if x['type']=='image_url']
    assert len(imgs)==1+int(bool(v.get('detail_request')))
    zoom+=len(imgs)-1
    n=v['latest_frame']
    jpg=base64.b64decode(imgs[-1].split(',')[1])
    assert jpg==(p/f'frame-{n}.jpg').read_bytes()
    assert np.array_equal(decode(jpg),restore(p/'video-deltas',n))
    assert len(v['execution_history'])<=12+len(v['inputs_unfinished_at_capture'])
    assert len(v['feedback'])+len(v['observed_predictions'])<=6
    assert v['goal']==d['config']['goal']
tokens=[t['metrics']['prompt'] for t in d['turns']]
print(len(tokens),'verified requests, zoom',zoom,'sent',len(sent),'frame count',sum(x['event']=='frame' for x in a))
tokens=[n for n in tokens if n is not None]
if tokens:print('first, last, min, max, median, total',tokens[0],tokens[-1],min(tokens),max(tokens),statistics.median(tokens),sum(tokens))
print('end',a[-1]['t'],[e['status'] for e in a if e['event']=='end'])
if (p/'pointer-evidence.json').exists():
 e=json.loads((p/'pointer-evidence.json').read_text())
 assert len([r for r in e if not r['trusted']])==1
 assert [(r['x'],r['y']) for r in e if r['kind']=='click' and r['trusted']]==[(r['x'],r['y']) for r in json.loads((p/'pointer.json').read_text()) if r['kind']=='mouseup']
 print('trusted clicks verified')
 (p/'events.json').write_text(json.dumps([r for r in a if r['event'] in ('fixture_tool','payload','dispatch','receipt','ready','observation','end','first_delta','sent','stream_end','local_capture_end','context')],ensure_ascii=False,indent=1))
