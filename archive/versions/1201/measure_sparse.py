import json,sys,tempfile
from pathlib import Path
import cv2 as cv,numpy as np
from frame_stream import patch,packet,unpack
def compare(folder):
    old=new=frames=0
    previous=None
    with tempfile.TemporaryDirectory() as tmp:
        for t in json.loads((folder/'conversation.json').read_bytes())['turns']:
            content=t['user']['content']
            meta=json.loads(content[0]['text'])
            info=meta['interval']
            items=[]
            for row,im in unpack(content):
                frames+=1
                part=None
                if 'patch' in row:
                    part=patch(previous,im,True)
                    if row.get('reset'):restored=part[1].copy()
                    else:
                        restored=previous.copy()
                        for (x,y,w,h),tile in part if isinstance(part,list) else [part]:
                            restored[y:y+h,x:x+w]=tile
                    assert np.array_equal(restored,im)
                    previous=restored
                items.append((dict(row,reset=row.get('reset',False)),part))
            alt,_=packet(Path(tmp),items,info['after'],info['through'])
            def area(root,pages):
                return sum(cv.imread(str(root/f)).size//3 for f in pages['files'])
            old+=area(folder,info)
            new+=area(Path(tmp),alt)
    print(dict(frames=frames,old=old,new=new,saved_percent=round(100*(1-new/old),2)))
if __name__=='__main__':compare(Path(sys.argv[1]))
