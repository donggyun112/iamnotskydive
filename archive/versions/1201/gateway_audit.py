"""Validate ingress ordering and HTTP request provenance from two process logs."""
import sys,json,statistics
from pathlib import Path

def check(d):
    def read(file):return [json.loads(r) for r in (d/file).read_text().splitlines()]
    local=read('trace.jsonl')
    remote=read('gateway.jsonl')
    frames=[r for r in remote if r['kind']=='frame']
    captured=[r for r in local if r['event']=='frame']
    assert [r['n'] for r in captured]==[r['n'] for r in frames]==list(range(1,len(frames)+1))
    start=next(r for r in local if r['event']=='gateway_started')
    base=start['clock']-start['t']/1000
    latency=[round(1000*(b['at']-base)-a['t'],2) for a,b in zip(captured,frames)]
    controls={r['attempt']:r for r in local if r['event']=='control'}
    assert all(r['images']==0 for r in controls.values())
    bound={r['attempt']:r for r in remote if r['kind']=='bound'}
    for i,r in bound.items():
        assert r['digest']==controls[i]['digest']
        assert frames[r['n']-1]['at']<=r['at']
    sent={r['attempt'] for r in remote if r['kind']=='sent'}
    assert sent<=bound.keys()
    cancels={r['attempt']:r for r in local if r['event']=='cancel'}
    resets=[]
    for idx,r in enumerate(remote):
        if r['kind']!='error':continue
        prior=remote[idx-1]
        assert r['error']=='ConnectionResetError' and prior['kind']=='closed'
        attempt=prior['attempt']
        assert abs((r['at']-base)*1000-cancels[attempt]['t'])<100
        resets.append(attempt)
    first=next(r['t'] for r in local if r['event']=='first_delta')
    report=dict(resets_near_cancel=resets,sent_cancelled=len(sent&cancels.keys()),frames=len(frames),during_http=sum(bool(r['busy']) for r in frames),
        changed_during_http=sum(bool(r['busy']) and a['pixels']>0 for a,r in zip(captured,frames)),
        first_request_before_output=sum(1 in r['busy'] and (r['at']-base)*1000<first for r in frames),
        median_publish_to_receive_ms=statistics.median(latency),max_publish_to_receive_ms=max(latency),
        control_count=len(controls),control_image_bytes=0,feed_bytes=sum(r['size'] for r in frames),
        bound=len(bound),sent=len(sent),cancelled=sum(r['event']=='cancel' for r in local),
        completed=sum(r['event']=='context' for r in local),final_observe=sum(r['event']=='packet_receipt' for r in local))
    (d/'gateway-report.json').write_text(json.dumps(report,indent=2))
    print(report)
if __name__=='__main__':check(Path(sys.argv[1]))
