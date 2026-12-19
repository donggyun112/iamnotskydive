"""Trace each gesture to the stream that produced it and its browser acknowledgements."""
import json,sys,collections
from pathlib import Path

def audit(folder):
    events=[json.loads(l) for l in (folder/'trace.jsonl').open() if l.endswith('\n')]
    def rows(name):return [r for r in events if r['event']==name]
    endings={r['step']:r['t'] for r in rows('stream_end') if r['complete']}
    last={r['step']:r['t'] for r in rows('delta')}
    timing={name:{r['step']:r['t'] for r in reversed(rows(name))} for name in ('move_start','move_ack','pressed','released','dispatch')}
    timings=[]
    for r in rows('ready'):
        k=r['step'];turn=r['turn']
        if r['action']['action'] not in ('click','drag','move') or turn not in endings:continue
        t=dict(turn=turn,step=k,op=r['action']['action'],ready=r['t'],last_delta=last[turn],end=endings[turn])
        t.update({key:idx.get(k) for key,idx in timing.items()})
        if t['released'] is not None:timings.append(t)
    def before(field,marker):
        return sum(t[field] is not None and t[field]<t[marker] for t in timings)
    result=dict(complete_stream_gestures=len(timings),before_last_delta={key:before(key,'last_delta') for key in ('ready','move_ack','pressed','released')},before_end={key:before(key,'end') for key in ('ready','move_ack','pressed','released')})
    receipts={r['step']:r for r in rows('receipt')}
    ready=rows('ready')
    result['early_ack']=[]
    for first,second in zip(ready,ready[1:]):
        turn=first['turn']
        ack=receipts.get(first['step'])
        if (turn==second['turn'] and turn in endings and ack and ack['status']=='ACK'
                and ack['t']<second['t'] and ack['t']<last[turn]):
            result['early_ack'].append(dict(turn=turn,action=first['action']['action'],
                next_action=second['action']['action'],first_ready=first['t'],ack=ack['t'],
                next_ready=second['t'],last_delta=last[turn],stream_end=endings[turn]))
    if rows('payload'):
        p=rows('payload')[-1]
        result.update(prior_decisions=p.get('prior_decisions'),checkpoint=p.get('history_before_checkpoint'))
    print(result)
    print('sample',sorted(timings,key=lambda r:r['last_delta']-(r['move_ack'] or r['end']),reverse=True)[:1])
    if (folder/'audit.json').exists():
        raw=[x for x in json.loads((folder/'audit.json').read_text()) if x['kind']!='click']
        cursor=json.loads((folder/'pointer.json').read_text())
        assert len(raw)==len(cursor)
        assert all(x['kind']==y['kind'] and all(abs(x[k]-y[k])<=1 for k in ('x','y')) for x,y in zip(raw,cursor))
        origin=rows('browser_epoch')[0]['ms']
        marks=[r for r in events if r['event'] in ('pressed','released')]
        dom=[(i,r) for i,r in enumerate(raw) if r['kind'] in ('mousedown','mouseup')]
        assert len(dom)==len(marks)
        lastup=0
        for (i,r),mark in zip(dom,marks):
            assert (mark['event']=='pressed')==(r['kind']=='mousedown')
            t=next((t for t in timings if t['step']==mark['step']),None)
            if t:
                t['dom_'+r['kind']]=round(r['t']-origin,2)
                if r['kind']=='mousedown':
                    m=next((v for v in raw[lastup+1:i] if v['kind']=='mousemove' and v['t']-origin>=t['move_start']-2),None)
                    if m:t['dom_first_move']=round(m['t']-origin,2)
            if r['kind']=='mouseup':lastup=i
        result['mouse_events']=len(raw)
        print('DOM',sum(t.get('dom_first_move',1e30)<t['last_delta'] for t in timings),'moves before last delta')
        (folder/'stream_report.json').write_text(json.dumps(dict(summary=result,gestures=timings),indent=2))
if __name__=='__main__':
    for arg in sys.argv[1:]:audit(Path('paint-fast-'+arg))
