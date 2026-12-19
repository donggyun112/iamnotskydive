"""Separate overlap with a new request from execution during its own stream."""
import sys,json,collections
from pathlib import Path

def report(folder):
    e=[json.loads(l) for l in (folder/'trace.jsonl').open() if l.endswith('\n')]
    def rows(key):return [r for r in e if r['event']==key]
    if not rows('end') and (folder/'operator-stop.json').exists():
        stopped=json.loads((folder/'operator-stop.json').read_text())
    else:stopped=None
    starts={r['step']:r['t'] for r in rows('move_start')}
    ends={r['step']:r['t'] for r in rows('released')}
    source={r['step']:r['turn'] for r in rows('ready')}
    cancelled={r['attempt'] for r in rows('cancel')}
    overlaps=[]
    for r in rows('sent'):
        for k,b in ends.items():
            if k in starts and starts[k]<=r['t']<b and source[k]<r['step']:
                overlaps.append(dict(step=k,turn=r['step'],attempt=r['attempt'],start=starts[k],sent=r['t'],end=b,cancelled=r['attempt'] in cancelled))
    gestures=[r['action'] for r in rows('ready') if r['step'] in ends]
    keys=[tuple(a.get(k) for k in ('action','x','y','toX','toY')) for a in gestures]
    status=rows('end')[-1]['status'] if rows('end') else ('operator_stopped' if stopped else 'running')
    result=dict(status=status,seconds=e[-1]['t']/1000,qwen=len(rows('sent'))+len(rows('packet_receipt')),decision_requests=len(rows('sent')),observation_requests=len(rows('packet_receipt')),jev=len(rows('jev_request')),sessions=len({r['session_id'] for r in rows('context')}),gestures=len(ends),overlap=len(overlaps),cancelled_overlap=sum(x['cancelled'] for x in overlaps),cancelled=len(cancelled),duplicates=len(keys)-len(set(keys)),history=collections.Counter(r['status'] for r in rows('receipt')),checkpoints=len(rows('checkpoint')),frames=len(rows('frame')))
    print(folder,result)
    if status!='running':
        (folder/'qwen_audit.json').write_text(json.dumps(dict(summary=result,overlap=overlaps),indent=2))
    elif gestures:print(gestures[-1].get('intent','')[:120])
if __name__=='__main__':
    for n in sys.argv[1:]:report(Path('paint-fast-'+n))
