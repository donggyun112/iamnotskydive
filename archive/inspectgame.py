from pathlib import Path
import json,statistics as st,collections
from PIL import Image
def rows(f):return [json.loads(l) for l in f.open() if l.endswith('\n')]
for g in ['pulse','sudoku']:
 p=Path('runs',g,g+'-fast-1202')
 log=rows(p/'grade.jsonl');xs=rows(p/'trace.jsonl')
 first=next(x['t']for x in log if x['event']=='sent')
 print(g,[(k,sum(x['event']==k for x in xs))for k in ['sent','replace_inference','format_error','frame','pressed','released']],round(sum(x.get('cost') or 0 for x in xs),5))
 print('time',round(log[-1]['t']-first,2),log[-1]['event'])
 if g=='pulse':
  stamps=[x['ms'] for x in log if x.get('kind') in ['start','attempt']]
  gaps=[b-a for a,b in zip(stamps,stamps[1:])]
  print(len(gaps),st.mean(gaps),st.median(gaps),max(gaps))
 else:print([(x['selected'],x['n'],x['score'])for x in log if x.get('kind')=='entry'][-12:])
 pic=Image.open(p/('end.jpg' if (p/'end.jpg').exists() else 'fixture.png'))
 pic.thumbnail((370,370));pic.save(g+'-mini.png')
