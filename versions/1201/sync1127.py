import json,statistics,collections
from pathlib import Path
p=Path('paint-fast-1127')
read=lambda name:json.loads((p/(name+'.json')).read_text())
a=[json.loads(l) for l in (p/'trace.jsonl').open()]
def rows(e):return [x for x in a if x['event']==e]
def index(e,key='step'):return {x[key]:x for x in rows(e)}
origin=rows('browser_epoch')[0]['ms']
buttons=[(x['t']-origin,x['kind']=='pointerdown') for x in read('pointer-evidence') if x['trusted'] and x['kind'] in ('pointerdown','pointerup')]
moves=read('pointer')
receipts=rows('receipt')
assert [r['step'] for r in receipts]==list(range(1,len(receipts)+1))
sent=index('sent');obs=index('observation','turn');plan=index('plan');frames=index('frame','n')
from conversation import fingerprint
d=read('conversation')
result=[]
for turn in d['turns']:
 u=turn['user'];v=json.loads(u['content'][0]['text']);i=v['step']
 assert fingerprint([dict(role='system',content=d['config']['system']),u])==sent[i]['message_digest']
 c=v['capture_ms'];l=v['latest'];end=l['after_capture'];now=v['executor_now'];s=sent[i]['t'];t=obs[i]['t'] if i in obs else None
 def held(at):return ([b for tm,b in buttons if tm<=at] or [False])[-1]
 def n(at):return sum(r['t']<=at for r in receipts)
 def dist(at):return min(abs(at-tm) for tm,b in buttons)
 def cursor(at):return [[m['x'],m['y']] for m in moves if m['t']<=at][-1]
 def base(x):return {k:x[k] for k in now}
 def compact(x):return [x[k] for k in ['left_down','running','finished','accepted']]
 assert c<=frames[v['latest_frame']]['t']<=plan[i]['t']<=s
 f=l['finished']
 hist=v['execution_history']
 assert f==v['receipts_before_capture']
 assert all(x['status']==receipts[x['step']-1]['status'] for x in hist if x['step']<=f)
 assert [r['step'] for r in hist if r['step']>f]==v['inputs_unfinished_at_capture']
 result.append(dict(turn=i,frame=v['latest_frame'],capture=c,send=s,obs=t,start=base(l),end=end,now=now,age=s-c,obs_age=t-c if t else None,
 cap_button_error=held(c)!=l['left_down'],cap_near=dist(c)<=5,cap_cursor_error=cursor(c)!=l['cursor'],cap_receipt_error=f!=n(c),plan_receipt_error=now['finished']!=n(plan[i]['t']),plan_button_error=held(plan[i]['t'])!=now['left_down'],
 during_capture=compact(l)!=compact(end),cursor_moved=l['cursor']!=now['cursor'],before_plan=compact(l)!=compact(now),before_send=n(s)!=f,send_button_change=held(s)!=held(c),during_inference=t and n(t)!=n(s),button_inference=t and held(t)!=held(s),path_finished=t and l['running']!=None and l['running']<=n(t) and l['running'] in index('path_start'),feedback_future=any(r.get('step',0)>f for r in v['observed_predictions']),gesture_future=v.get('last_gesture',{}).get('step',0)>f))
for k in list(result[0])[10:]:
 ids=[r['turn'] for r in result if r[k]]
 print(k,len(ids),ids[:20])
for k in ['age','obs_age']:
 vals=[r[k] for r in result if r[k]!=None]
 print(k,min(vals),statistics.median(vals),max(vals))
print('no observation',[r['turn'] for r in result if not r['obs']])
(p/'sync1127.json').write_text(json.dumps(result,indent=1))
for r in result:
 i=r['turn']
 ready=[x for x in rows('ready') if x['turn']==i and x['action']['action']!='done']
 r['commands']=[dict(step=x['step'],op=x['action']['action'],status=index('receipt')[x['step']]['status'],age=x['t']-r['capture']) for x in ready]
 r['receipt_inference']=[x['step'] for x in receipts if r['obs'] and r['send']<x['t']<=r['obs']]
 if r['cap_cursor_error']:
  assert any([m['x'],m['y']]==r['start']['cursor'] for m in [max((m for m in moves if m['t']<r['capture']),key=lambda m:m['t'])])
  assert any(m['t']==r['capture'] for m in moves)
for k in ['during_inference','path_finished','before_send']:
 z=[r for r in result if r[k]]
 print(k,collections.Counter(index('receipt')[s]['status'] for r in z for s in r['receipt_inference']))
 print([(r['turn'],r['receipt_inference'],r['commands']) for r in z if r['commands']])
print('command ages',statistics.median(x['age'] for r in result for x in r['commands']))
(p/'sync1127.json').write_text(json.dumps(result,indent=1))
