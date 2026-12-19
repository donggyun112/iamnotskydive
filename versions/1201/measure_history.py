"""Measure input usage for a fixed trajectory. No browser, tools or generated actions executed."""
import json,sys,time,uuid
from pathlib import Path
import httpx
from verify_codec import messages,verify
from history_codec import pack
from conversation import fingerprint,encode
from integrated_stream import format_stream
from operate import api_key

def measure(folder,report):
    data=json.loads((folder/'conversation.json').read_text())
    turns=data['turns']
    raw=messages(data,len(turns))
    assert verify(raw,pack(raw))==turns[-1]['metrics']['frame']
    report=Path(report)
    results=[json.loads(s) for s in report.read_text().splitlines()] if report.exists() else []
    session=results[0]['session'] if results else str(uuid.uuid4())
    with httpx.Client(timeout=90,headers={'Authorization':'Bearer '+api_key(),'content-type':'application/json'}) as client:
        for n in [len(turns),*range(1,len(turns))]:
            packed=pack(messages(data,n))
            digest=fingerprint(packed)
            old=next((r for r in results if r['turn']==n),None)
            if old:
                assert old['digest']==digest
                continue
            meta=json.loads(turns[n-1]['user']['content'][0]['text'])
            full=not meta.get('criterion_names') or bool(meta.get('completion_review') or meta.get('verify_latest'))
            payload=dict(model=data['config']['model'],provider=dict(order=['DeepInfra'],allow_fallbacks=False),
                messages=packed,session_id=session,temperature=0.3,reasoning=dict(enabled=False),max_tokens=1,
                response_format=format_stream(meta.get('gesture_review'),True,full))
            resp=client.post('https://openrouter.ai/api/v1/chat/completions',content=encode(payload))
            if resp.is_error:raise RuntimeError(resp.status_code,resp.text[:300])
            reply=resp.json()
            if not reply.get('usage'):raise RuntimeError(str(reply.get('error'))[:300])
            usage=reply['usage']
            result=dict(session=session,turn=n,model=reply['model'],provider=reply['provider'],digest=digest,
                        before=turns[n-1]['metrics']['prompt'],after=usage['prompt_tokens'],cost=usage.get('cost'),
                        cached=(usage.get('prompt_tokens_details') or {}).get('cached_tokens'),
                        images=sum(c['type']=='image_url' for m in packed if m['role']=='user' for c in m['content']))
            with report.open('a') as f:f.write(json.dumps(result)+'\n')
            print(n,result['before'],result['after'],result['provider'],flush=True)
if __name__=='__main__':measure(Path(sys.argv[1]),sys.argv[2])
