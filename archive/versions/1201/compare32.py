import json,statistics as st,collections,csv
from pathlib import Path
data={}
for no,p in [(1130,Path('../incr1130/paint-fast-1130')),(1132,Path('paint-fast-1132'))]:
 a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
 r=lambda e:[x for x in a if x['event']==e]
 data[no]={x['step']:x for x in r('context') if x.get('prompt')!=None and x.get('cached')!=None}
 print(no,a[-1]['t'],len(r('sent')),len(data[no]),'dispatch',collections.Counter(x['op'] for x in r('dispatch')),'switch',len([x for x in r('fixture_tool') if x['kind']=='switch']),'end',r('end'))
def stats(rows):
 s=lambda k:sum(x[k] or 0 for x in rows)
 return [len(rows),s('prompt'),s('cached'),round(100*s('cached')/s('prompt'),2),s('prompt')-s('cached'),round(s('cost'),7),round(st.median(x['received']-x['sent'] for x in rows),3),max(x['cached'] for x in rows)]
ids=sorted(set(data[1130])&set(data[1132]))
for no,d in data.items():
 if ids:print(no,'same',stats([d[i] for i in ids]),'all',stats(list(d.values())))
with open('usage32.csv','w') as out:
 w=csv.writer(out);w.writerow(['run','request','prompt','cached','completion','cost_usd','api_s'])
 for no,d in data.items():
  for i,x in sorted(d.items()):w.writerow([no,i,x['prompt'],x['cached'],x['completion_tokens'],x['cost'],round(x['received']-x['sent'],4)])
