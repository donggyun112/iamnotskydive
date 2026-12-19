"""Verify submitted payloads, independent on-disk keyframes and reversible XOR chains."""
import json,sys,zlib
from pathlib import Path
import cv2 as cv
import numpy as np
from frame_stream import unpack
from conversation import fingerprint

def verify(folder):
    folder=Path(folder)
    root=folder/'video-deltas'
    with (root/'index.jsonl').open() as f:original=list(map(json.loads,f))
    with (folder/'trace.jsonl').open() as f:trace=list(map(json.loads,f))
    sent={r['digest'] for r in trace if r['event'] in ('packet_sent','packet_receipt')}
    chat=json.loads((folder/'conversation.json').read_text())
    packets=[t['user']['content'] for t in chat['turns']]
    checked=set()
    for n,t in enumerate(chat['turns'],1):
        if not t.get('patch_group'):continue
        from history_codec import pack
        from verify_codec import messages
        wire=pack(messages(chat,n),t['patch_group'])
        assert fingerprint(wire[-1]['content']) in sent
        digest=fingerprint(wire)
        assert any(r['event']=='sent' and r['step']==n and r['message_digest']==digest for r in trace)
        from history_codec import expand
        assert list(expand(wire))[-1][0]==json.loads(t['user']['content'][0]['text'])
        checked.add(fingerprint(t['user']['content']))
    for f in folder.glob('packet-receipt-*.json'):
        record=json.loads(f.read_text())
        assert record['session']==chat['session_id']
        packets.append(record['content'])
    packets.sort(key=lambda c:json.loads(c[0]['text'])['interval']['after'])
    previous=None
    count=repeat=0
    ranges=[]
    for content in packets:
        meta=json.loads(content[0]['text'])
        assert fingerprint(content) in sent|checked
        assert meta['interval']['after']==count
        before=count
        for row,image in unpack(content):
            entry=original[count]
            count+=1
            assert entry['frame']==count==row['frame'] and entry['ms']==row['ms']
            if entry['bytes']:
                buf=zlib.decompress((root/f'{count}.z').read_bytes())
                rgb=np.frombuffer(buf,np.uint8).reshape(entry['shape'])
                previous=rgb if entry['key'] else cv.bitwise_xor(previous,rgb)
            if 'patch' not in row:repeat+=1
            if not np.array_equal(previous,image):raise ValueError(f'pixel mismatch at {count}')
        ranges.append([before+1,count])
    assert count==len(original)==sum(e['event']=='frame' for e in trace)
    result=dict(captures=count,repeats=repeat,patches=count-repeat,requests=len(ranges),
                missing=0,pixel_mismatches=0,frame_ranges=ranges)
    (folder/'frame-report.json').write_text(json.dumps(result,indent=2))
    print(folder,{k:v for k,v in result.items() if k!='frame_ranges'})
    return result
if __name__=='__main__':verify(sys.argv[1])
