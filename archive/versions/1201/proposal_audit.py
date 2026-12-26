import json,sys
from pathlib import Path
from verify_codec import messages
from history_codec import pack,expand
from conversation import fingerprint

def audit(folder):
    d=json.loads((folder/'conversation.json').read_text())
    traces=[json.loads(l) for l in (folder/'trace.jsonl').open() if l.endswith('\n')]
    proposals=[{k:v for k,v in r.items() if k not in ('event','t')} for r in traces if r['event']=='proposal_result']
    sent={r['message_digest'] for r in traces if r['event']=='sent'}
    assert 'proposal_updates' in d['config']['system']
    last=0
    for i,t in enumerate(d['turns'],1):
        m=pack(messages(d,i),t['patch_group'])
        assert fingerprint(m) in sent
        meta=list(expand(m))[-1][0]
        assert meta==json.loads(t['user']['content'][0]['text'])
        rows=meta['proposal_history']
        assert rows==proposals[:len(rows)] and len(rows)>=last
        assert json.loads(m[-1]['content'][0]['text'])['proposal_updates']==rows[last:]
        assert [r['proposal_id'] for r in meta['execution_history']]==[p['proposal_id'] for p in rows if p['status']=='queued']
        last=len(rows)
    print('verified requests',len(d['turns']),'proposals sent',last,'of',len(proposals),'withheld sent',sum(p['status']=='withheld' for p in proposals[:last]))
if __name__=='__main__':audit(Path(sys.argv[1]))
