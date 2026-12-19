"""Offline integrity cross-check of captured OpenRouter usage against every replay."""
import csv,json,sys
from pathlib import Path
from conversation import fingerprint
from chronological import replay
from history_codec import pack
from verify_codec import verify
def check(folder,usage):
    data=json.loads((folder/'conversation.json').read_text())
    with usage.open() as f:rows=sorted(map(json.loads,f),key=lambda r:r['turn'])
    assert [r['turn'] for r in rows]==list(range(1,len(data['turns'])+1))
    with usage.with_suffix('.csv').open('w') as f:
        out=csv.writer(f)
        out.writerow(['turn','original_prompt_tokens','dedup_prompt_tokens','reduction_percent','images','frames'])
        for row in rows:
            n=row['turn']
            t=data['turns'][n-1]
            assert row['before']==t['metrics']['prompt']
            assert row['provider']==t['metrics']['provider'] and row['model']==data['config']['model']
            raw=[dict(role='system',content=data['config']['system']),*replay(data['turns'][:n-1]),t['user']]
            wire=pack(raw)
            assert fingerprint(wire)==row['digest'],n
            assert verify(raw,wire)==t['metrics']['frame']
            out.writerow([n,row['before'],row['after'],round(100*(1-row['after']/row['before']),2),row['images'],t['metrics']['frame']])
    print('verified',len(rows),'requests')
if __name__=='__main__':check(Path(sys.argv[1]),Path(sys.argv[2]))
