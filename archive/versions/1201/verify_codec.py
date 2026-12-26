import json,sys
from pathlib import Path
import numpy as np
from history_codec import pack,expand
from frame_stream import unpack,pixels

def messages(data,n):
    result=[dict(role='system',content=data['config']['system'])]
    for i,t in enumerate(data['turns'][:n]):
        result.append(t['user'])
        if i<n-1 and t['assistant']['content']:result.append(t['assistant'])
    return result

def verify(raw,packed):
    assert raw[0]==packed[0] and len(raw)==len(packed)
    restored=iter(expand(packed))
    current=None
    count=0
    for original,msg in zip(raw[1:],packed[1:]):
        if original['role']=='assistant':
            assert original==msg
            continue
        meta,instructions=next(restored)
        src=original['content']
        assert meta==json.loads(src[0]['text'])
        last=max(i for i,c in enumerate(src) if c['type']=='image_url')
        assert instructions==[c['text'] for c in src[last+1:]]
        info=meta['interval']
        pages=[pixels(c) for c in msg['content'] if c['type']=='image_url'][:info['pages']]
        for row,ref in unpack(src):
            rec=meta['changes'][count-info['after']]
            assert rec==row
            if 'patch' in rec:
                for p,u,v,x,y,w,h in [rec['patch'],*rec.get('more',[])]:
                    tile=pages[p][v:v+h,u:u+w]
                    if rec.get('reset'):current=tile.copy()
                    else:current[y:y+h,x:x+w]=tile
            count+=1
            assert count==row['frame'] and np.array_equal(current,ref)
    assert np.array_equal(current,pixels(packed[-1]['content'][-1]))
    return count
if __name__=='__main__':
    data=json.loads(Path(sys.argv[1]).read_text())
    raw=messages(data,len(data['turns']))
    print('exact frames:',verify(raw,pack(raw)))
