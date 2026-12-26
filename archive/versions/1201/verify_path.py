import json,sys,cv2 as cv
from pathlib import Path
from pointer_path import samples
p=Path(sys.argv[1])
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
e=json.loads((p/'audit.json').read_text())
offset=0
for r in a:
 if r['event']!='proposal_result' or r['status']!='queued' or r['action']['action']!='path':continue
 if not any(x['event']=='pressed' and x['step']==r['input_step'] for x in a):continue
 act=r['action']
 planned=samples(act,(1000,1000))
 i=next(i for i,row in enumerate(e) if i>=offset and row['kind']=='mousedown' and (row['x'],row['y'])==planned[0])
 j=next(n for n in range(i+1,len(e)) if e[n]['kind']=='mouseup')
 actual=[(row['x'],row['y']) for row in e[i:j+1] if row['kind'] in ('mousedown','mousemove')]
 offset=j+1
 assert actual==planned
 print(r['proposal_id'],len(act['points']),len(actual)-1,round(e[j]['t']-e[i]['t'],1),'ms',actual[0],actual[-1])
 print('captures during stroke',sum(e['event']=='frame' and next(x['t'] for x in a if x['event']=='pressed' and x['step']==r['input_step'])<e['t']<next(x['t'] for x in a if x['event']=='released' and x['step']==r['input_step']) for e in a))
cv.imwrite(str(p/'eight.png'),cv.imread(str(p/'end.jpg'))[39:418,146:825])
