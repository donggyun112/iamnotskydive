from pathlib import Path
import json,collections
from conversation import fingerprint
from incremental import record
p=Path('paint-fast-1130')
a=[json.loads(l) for l in (p/'trace.jsonl').open() if l.endswith('}\n')]
d=json.load(open(p/'conversation.json'))
sent={x['step']:x for x in a if x['event']=='sent'}
j=[];future=[];n=0;decision=0;h=[];matched=0;rows=[];states={}
for x in a:
 e=x['event']
 if e=='plan' and x['step'] in sent:
  i=x['step']
  v=json.loads(json.load(open(p/f'input-{i}.json')))
  states[i]=v
  assert v['journal_seq']==len(j) and v['journal']==j,(i,len(j))
  assert v['future_plan']==future,(i,v['future_plan'],future)
  assert [r['step'] for r in v['execution_history']]==list(range(1,len(h)+1)),i
  assert all(r['action']==h[r['step']-1] for r in v['execution_history'])
  rows.append([i,len(h),decision,len(j),len(future)])
 if e=='observation':decision+=1
 if e=='plan_delta':future=future[:x['keep']]+x['append'];n+=1
 if e=='ready' and x['action']['action'] not in ('blocked','done'):h.append(x['action'])
 record(j,x)
for t in d['turns']:
 i=t['metrics']['step']
 assert fingerprint([dict(role='system',content=d['config']['system']),t['user']])==sent[i]['message_digest']
 assert json.loads(t['user']['content'][0]['text'])==states[i]
 matched+=1
print('input snapshots',len(rows),'digest matches',matched,'last snapshot',rows[-1],'updates',n)
print('tokens',[(t['metrics']['step'],t['metrics']['prompt']) for t in d['turns'][-2:]])
print('dispatch',[(x['t'],x['op'],x['point']) for x in a if x['event']=='dispatch'][-6:])
