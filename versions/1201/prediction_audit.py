"""Check the observation batches in reconstructed requests against delivery receipts."""
import json,sys
from pathlib import Path
from proposal_audit import audit
p=Path(sys.argv[1])
audit(p)
turns=json.loads((p/'conversation.json').read_text())['turns']
events=[json.loads(l) for l in (p/'trace.jsonl').read_text().splitlines() if l.endswith('}')]
receipts={r['step']:r for r in events if r['event']=='receipt'}
blocked={'prediction_review','verification_requested','review_needed','invalid_review_restart','gesture_reviewed'}
assert not any(r['event'] in blocked for r in events)
last=0
seen=set()
for i,t in enumerate(turns,1):
    state=json.loads(t['user']['content'][0]['text'])
    assert not {'verify_latest','compare_now','gesture_review'} & state.keys()
    assert not {'comparisons','gesture_review'} & json.loads(t['assistant']['content'])['observation'].keys()
    end=state['receipts_before_capture']
    rows=state['observed_predictions']
    expected=[r for r in state['execution_history'][last:end] if r['status']!='superseded' and r['action'].get('prediction')]
    for item,r in zip(rows,expected,strict=True):
        k=item['proposal_id']
        assert k==r['proposal_id'] and k not in seen
        assert item['prediction']==r['action']['prediction']
        assert item['input_step']==r['step'] and item['delivery']==receipts[r['step']]['status']
        assert receipts[r['step']]['t']<=state['capture_ms']+1
        assert item['observed_frame']==state['latest_frame']
        seen.add(k)
    if rows:print('turn',i,'frame',state['latest_frame'],'batch',[r['proposal_id'] for r in rows])
    last=end
print('delivered to observations',len(seen),'review gates',0)
