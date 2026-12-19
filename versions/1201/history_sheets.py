"""Pack prior visual patches across turns. Keep the newest observation separate."""
from functools import lru_cache
import cv2 as cv
import numpy as np
from frame_stream import picture,pixels

@lru_cache(maxsize=128)
def size(url):
    return pixels(dict(image_url=dict(url=url))).shape[:2]

@lru_cache(maxsize=64)
def stack(urls):
    images=[pixels(dict(image_url=dict(url=u))) for u in urls]
    h=sum(i.shape[0] for i in images)
    w=max(i.shape[1] for i in images)
    canvas=np.zeros((h,w,3),np.uint8)
    y=0
    for img in images:
        height,width=img.shape[:2]
        canvas[y:y+height,:width]=img
        y+=height
    ok,buf=cv.imencode('.png',canvas,[cv.IMWRITE_PNG_COMPRESSION,1])
    if not ok:raise ValueError('history image encode')
    result=picture(buf.tobytes(),'png')
    if not np.array_equal(pixels(result),canvas):raise ValueError('history pixel mismatch')
    return result

def bundle(messages,group):
    out=list(messages)
    block=[]
    height=0
    seq=1
    def flush():
        nonlocal seq,height
        if not block:return
        idx,slot,url=block[-1]
        if len(block)==1:
            out[idx]['content'][slot]=dict(type='image_url',image_url=dict(url=url))
        else:
            out[idx]['content'][slot:slot+1]=[out[idx]['content'][slot],
                dict(type='text',text=f'History sheet {seq} in chronological order.'),
                stack(tuple(row[2] for row in block))]
            seq+=1
        height=0
        block.clear()
    for idx,m in enumerate(messages[:-1]):
        if m['role']!='user':continue
        parts=[]
        out[idx]=dict(m,content=parts)
        for c in m['content']:
            if c['type']!='image_url':
                parts.append(c)
                continue
            url=c['image_url']['url']
            h,w=size(url)
            if len(block)>=group or height+h>2048:flush()
            block.append((idx,len(parts),url))
            parts.append(dict(type='text',text=f'Image in history sheet {seq} below, pixel rectangle [0,{height},{w},{h}].'))
            height+=h
    flush()
    return out
