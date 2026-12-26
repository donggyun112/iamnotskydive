"""Compare accepted input times with independently observed frames and request contents."""
import json,sys,statistics
from pathlib import Path

def check(folder):
    events=list(map(json.loads,(folder/'trace.jsonl').open()))
    index=lambda kind:{r['step']:r for r in events if r['event']==kind}
    receipts=index('receipt')
    releases=index('released')
    evidence=index('gesture_evidence')
    order={(r['event'],r['step']):i for i,r in enumerate(events) if 'step' in r}
    intervals=[]
    for step,item in evidence.items():
        assert order['released',step]<order['receipt',step]<order['gesture_evidence',step]
        intervals.append(dict(step=step,delivery_ms=receipts[step]['t']-releases[step]['t'],
                              observation_ms=item['t']-receipts[step]['t']))
    data=json.loads((folder/'conversation.json').read_text())
    for turn in data['turns']:
        meta=json.loads(turn['user']['content'][0]['text'])
        now=meta['executor_now']
        assert meta['goal']==data['config']['goal']
        assert len(meta['execution_history'])==now['accepted']
        for r in meta['execution_history'][:now['finished']]:
            assert r['status']==receipts[r['step']]['status']
        if meta.get('full_history'):
            assert meta['execution_history']==turn['history']
            for r in meta['execution_history']:
                assert r['action']==index('ready')[r['step']]['action']
        else:assert all('intent' not in r['action'] for r in meta['execution_history'])
    full=any(t.get('full_history') for t in data['turns'])
    counts=[]
    for r in events:
        if r['event']!='payload':continue
        count=sum(bool(t['assistant']['content']) for t in data['turns'][:r['step']-1]) if full else 0
        assert r['prior_decisions']==count
        counts.append(count)
    report=dict(requests=sum(r['event'] in ('sent','packet_receipt') for r in events),turns=len(data['turns']),
                gestures=intervals,prior_model_replies=max(counts,default=0))
    print(folder,len(intervals),'gesture samples',len(data['turns']),'verified turns')
    (folder/'separation_report.json').write_text(json.dumps(report,indent=2))
if __name__=='__main__':
    for name in sys.argv[1:]:check(Path(name))
