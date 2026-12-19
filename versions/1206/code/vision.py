"""Match the image around a model-selected point. No page state or game metadata."""
import base64
import cv2 as cv
import numpy as np

cv.setNumThreads(1)


def image(frame):
    if not hasattr(frame,'small'):
        raw=np.frombuffer(base64.b64decode(frame.pic),dtype=np.uint8)
        frame.small=cv.imdecode(raw,cv.IMREAD_REDUCED_COLOR_4)
    return frame.small


class Patch:
    def __init__(self,frame,point):
        img=image(frame)
        x,y=(round(v/4) for v in point)
        left=max(0,x-16)
        top=max(0,y-16)
        self.ref=img[top:y+16,left:x+16].copy()
        self.offset=(point[0]-left*4,point[1]-top*4)
        if self.ref.std(axis=(0,1)).max()<10:
            raise ValueError('not enough visual detail')
        self.last=None
        self.n=None
        self.locate(frame)

    def locate(self,frame):
        if frame.n==self.n:return self.last
        img=image(frame)
        scores=cv.matchTemplate(img,self.ref,cv.TM_SQDIFF_NORMED)
        best,_,(x,y),_=cv.minMaxLoc(scores)
        h,w=self.ref.shape[:2]
        scores[max(y-h//2,0):y+h//2+1,max(x-w//2,0):x+w//2+1]=1
        if best>.12 or scores.min()-best<.025:
            raise ValueError('lost or ambiguous visual match')
        self.n=frame.n
        self.last=(x*4+self.offset[0],y*4+self.offset[1])
        return self.last
