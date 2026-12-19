"""Replay prior turns in order. A packed image is a reversible transport for original pixels."""
from functools import lru_cache
import json
import cv2 as cv
import numpy as np
from frame_stream import pixels,picture

@lru_cache(maxsize=48)
def sheet(urls):
    images=[pixels(dict(image_url=dict(url=u))) for u in urls]
    cols=2 if len(images)>1 else 1
    w=max(i.shape[1] for i in images)
    h=max(i.shape[0] for i in images)
    data=np.zeros((h*((len(images)+cols-1)//cols),w*cols,3),np.uint8)
    boxes=[]
    for n,img in enumerate(images):
        x,y=n%cols*w,n//cols*h
        height,width=img.shape[:2]
        data[y:y+height,x:x+width]=img
        boxes.append([x,y,width,height])
    ok,buf=cv.imencode('.png',data,[cv.IMWRITE_PNG_COMPRESSION,1])
    if not ok:raise ValueError('history PNG')
    result=picture(buf.tobytes(),'png')
    decoded=pixels(result)
    for img,(x,y,w,h) in zip(images,boxes):
        if not np.array_equal(decoded[y:y+h,x:x+w],img):raise ValueError('history pixel mismatch')
    return result,boxes

def replay(entries,group=1):
    for t in entries:
        user=t['user']
        if group>1:
            parts=[]
            block=[]
            def flush():
                if not block:return
                image,boxes=sheet(tuple(c['image_url']['url'] for c in block))
                parts.append(dict(type='text',text='Historical images in reading order. Pixel rectangles [x,y,w,h] in following PNG: '+json.dumps(boxes)))
                parts.append(image)
                block.clear()
            last=max(i for i,c in enumerate(user['content']) if c['type']=='image_url')
            for i,c in enumerate(user['content']):
                if c['type']=='image_url':
                    block.append(c)
                    parts.append(dict(type='text',text=f'Image {len(block)} in following PNG.'))
                    if len(block)==group or i==last:flush()
                else:
                    parts.append(c)
            flush()
            user=dict(role='user',content=parts)
        yield user
        if t['assistant']['content']:yield t['assistant']
