import re,json,sys
from verify_codec import messages
from history_codec import pack,expand
from frame_stream import pixels
import numpy as np
def verify(d,group=8):
    raw=messages(d,len(d['turns']))
    before=pack(raw)
    after=pack(raw,group)
    assert before[-1]==after[-1]
    assert list(expand(before))==list(expand(after))
    def images(msgs):
        return [pixels(c) for m in msgs if m['role']=='user' for c in m['content'] if c['type']=='image_url']
    sheets={}
    for m in after[:-1]:
        if m['role']!='user':continue
        for i,c in enumerate(m['content']):
            label=re.match(r'History sheet (\d+)',c.get('text',''))
            if label:sheets[label[1]]=pixels(m['content'][i+1])
    for a,b in zip(before[:-1],after[:-1],strict=True):
        if a['role']!='user':
            assert a==b
            continue
        restored=[]
        for i,c in enumerate(b['content']):
            ref=re.match(r'Image in history sheet (\d+) below, pixel rectangle (\[.*\])',c.get('text',''))
            if ref:
                x,y,w,h=json.loads(ref[2])
                restored.append(sheets[ref[1]][y:y+h,x:x+w])
            elif c['type']=='image_url' and not b['content'][i-1].get('text','').startswith('History sheet '):
                restored.append(pixels(c))
        for x,y in zip(images([a]),restored,strict=True):assert np.array_equal(x,y)
    print(len(d['turns']),'turns',len(images(before)),'->',len(images(after)),'images, all pixel crops and history equal')
if __name__=='__main__':verify(json.load(open(sys.argv[1])))
