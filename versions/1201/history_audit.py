"""Rebuild each accepted HTTP message prefix and compare with the sent prefix fingerprint."""
import json,sys,collections
from pathlib import Path
from integrated_stream import decision_messages,frame_history,execution_facts
from conversation import fingerprint

def check(folder):
    data=json.loads((folder/'conversation.json').read_text())
    with (folder/'trace.jsonl').open() as f:e=[json.loads(line) for line in f if line.endswith('\n')]
    plans={r['step']:r for r in e if r['event']=='payload'}
    sent=collections.defaultdict(list)
    fragments=collections.defaultdict(list)
    for r in e:
        if r['event']=='delta':fragments[r['attempt']].append(r['fragment'])
        if r['event']=='sent':sent[r['step']].append(r)
    counts=[]
    for n,item in enumerate(data['turns']):
        checkpoint=plans[n+1]['history_before_checkpoint']
        prefix=[dict(role='system',content=data['config']['system'])]
        meta=json.loads(item['user']['content'][0]['text'])
        if meta.get('full_history'):
            from chronological import replay
            prefix.extend(replay(data['turns'][:n],item['sheet_size']))
            assert meta['execution_history']==item['history']
            assert not checkpoint
            wire=prefix+[item['user']]
            if item.get('patch_group'):
                from history_codec import pack
                wire=pack(wire,item['patch_group'])
            digest=fingerprint(wire)
            attempt=next(r['attempt'] for r in reversed(sent[n+1]) if r['message_digest']==digest)
            assert item['assistant']['content']==''.join(fragments[attempt]),n
            assert meta['step']==n+1 and meta['latest_frame']==item['metrics']['frame']
            assert [r['step'] for r in meta['execution_history']]==list(range(1,len(item['history'])+1))
            if n:assert meta['latest_frame']>data['turns'][n-1]['metrics']['frame']
        elif meta.get('fact_history'):
            prefix.extend(frame_history(data['turns'][:n],checkpoint))
            assert meta['execution_history']==execution_facts(item['history'])
            assert 'last_model_review' not in meta
        else:prefix.extend(decision_messages(data['turns'][:n],checkpoint,'decision.status' in data['config']['system']))
        assert fingerprint(prefix)==item['metrics']['prefix'],n
        prior=[]
        for m in prefix:
            if m['role']=='assistant':
                try:prior.append(json.loads(m['content']))
                except json.JSONDecodeError:prior.append({})
        assert len(prior)==plans[n+1]['prior_decisions']
        counts.append(dict(turn=n+1,checkpoint=checkpoint,decisions=len(prior),
                           reviews=sum('gesture_review' in d.get('observation',{}) for d in prior)))
    print('verified prefixes',len(counts),'final',counts[-1] if counts else {})
    (folder/'history_report.json').write_text(json.dumps(counts,indent=2))
if __name__=='__main__':
    for arg in sys.argv[1:]:check(Path('paint-fast-'+arg))
