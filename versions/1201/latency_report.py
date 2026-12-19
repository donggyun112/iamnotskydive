from pathlib import Path
import sys,json,statistics
def measure(n):
 d=Path('paint-fast-'+n)
 a=[json.loads(l) for l in (d/'trace.jsonl').open() if l.endswith('\n')]
 def events(k):return [x for x in a if x['event']==k]
 starts={x['step']:x['t'] for x in events('move_start')}
 ends={x['step']:x['t'] for x in events('receipt')}
 actions=[x for x in events('dispatch') if x['step'] in starts and x['step'] in ends]
 gaps=[starts[y['step']]-ends[x['step']] for x,y in zip(actions,actions[1:])]
 first=events('plan')[0]['t']
 span=a[-1]['t']-first
 delays=[]
 for r in events('review_needed'):
    next_payload=next((x for x in events('payload') if x['frame']>r['frame']),None)
    if next_payload:delays.append(next_payload['t']-r['t'])
 first_minute=[x for x in actions if x['t']<first+60000]
 gaps60=[starts[y['step']]-ends[x['step']] for x,y in zip(first_minute,first_minute[1:])]
 ready={x['step']:x['t'] for x in events('ready')}
 sent_delays=[]
 for r in events('review_needed'):
    ids={x['attempt'] for x in events('payload') if x['frame']>r['frame']}
    nxt=next((x for x in events('sent') if x['attempt'] in ids),None)
    if nxt:sent_delays.append(nxt['t']-r['t'])
 return dict(run=n,first_minute_actions=len(first_minute),first_minute_max_gap=max(gaps60,default=None),
             first_minute_median_gap=statistics.median(gaps60) if gaps60 else None,review_to_sent_ms=sent_delays,
             ready_to_move_median=statistics.median(starts[x['step']]-ready[x['step']] for x in actions),elapsed=a[-1]['t'],from_plan_ms=span,actions=len(actions),per_min=round(len(actions)*60000/span,2),median_gap_ms=statistics.median(gaps) if gaps else None,max_gap_ms=max(gaps,default=None),tail_ms=a[-1]['t']-ends[actions[-1]['step']] if actions else None,review_to_payload_ms=delays,restarts=len(events('invalid_review_restart')),sent=len(events('sent')),completed=len(events('context')),empty=sum(not json.loads(t['assistant']['content'])['decision'].get('commands') and json.loads(t['assistant']['content'])['decision']['status']=='ongoing' for t in json.loads((d/'conversation.json').read_text())['turns']),prompt_tokens=sum(x['prompt'] or 0 for x in events('context')))
if __name__=='__main__':
 result=[measure(n) for n in sys.argv[1:]]
 print(result)
 Path('paint-fast-'+sys.argv[-1]+'/latency.json').write_text(json.dumps(result,indent=2))
