import json,collections
from pathlib import Path
p=Path('paint-fast-1130')
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
print(a[-1]['t'],collections.Counter(x['event'] for x in a if x['event'] in ('ready','receipt','dependent_replan','sent','end','transport_retry')))
for x in [r for r in a if r['event'] in ('fixture_tool','observation','dependent_replan','end','transport_retry','replan','stream_draining','ready')][-9:]:
 print(x['t'],x['event'],str(x.get('goal',{}).get('visible',x.get('action',x)))[:155])
