"""Measure only observable screen differences. No application or DOM access."""
import base64
import cv2 as cv
import numpy as np
from temporal import decode
from mouse import xy

def rectangle(points,r,w,h):
    xs,ys=zip(*points)
    return max(0,min(xs)-r),max(0,min(ys)-r),min(w,max(xs)+r+1),min(h,max(ys)+r+1)

def compare(a,b,box):
    l,t,r,d=box
    before=a[t:d,l:r]
    after=b[t:d,l:r]
    mask=cv.absdiff(before,after).max(2)>36
    return int(mask.sum()),before,after

class Effects:
    def __init__(self):
        self.pending={}
        self.done=0
        self.last_click=None
        self.changes=[]
        self.revision=0

    def begin(self,step,frame):
        self.pending[step]=frame

    def update(self,frame,history):
        if not frame.finished:return
        if self.done==frame.finished and not self.last_click:return
        now=decode(base64.b64decode(frame.pic))
        h,w=now.shape[:2]
        while self.done<frame.finished:
            self.done+=1
            rec=history[self.done-1]
            source=self.pending.pop(self.done,None)
            act=rec['action']
            if source is None or act['action'] not in ('click','drag','move','path'):continue
            old=decode(base64.b64decode(source.pic))
            if old.shape!=now.shape:continue
            if act['action']=='path':
                from pointer_path import samples
                points=samples(act,(w,h))
            else:
                point=xy(act,('x','y'),(w,h))
                points=[point]
            if act['action']=='drag':points.append(rec.get('resolved_end') or xy(act,('toX','toY'),(w,h)))
            box=rectangle(points,12,w,h)
            count,_,_=compare(old,now,box)
            change=dict(step=self.done,op=act['action'],before=source.n,after=frame.n,
                        local_changed_pixels=count,box_ltrb=box)
            if count==0:change['observation']='No visible change at the target between these frames.'
            self.changes.append(change)
            if act['action']=='click':
                self.last_click=(self.done,act,point,now,frame.n)
                self.revision=0
        if self.last_click:
            step,act,point,ref,index=self.last_click
            if ref.shape!=now.shape:
                self.last_click=None
                return
            count,_,_=compare(ref,now,rectangle([point],12,w,h))
            self.revision=count
        frame.effects=self.snapshot()

    def snapshot(self):
        facts=dict(recent=self.changes[-6:],unresolved_click_change=None)
        if self.last_click and self.revision>=48:
            step,act,point,ref,index=self.last_click
            facts['unresolved_click_change']=dict(step=step,command=act,reference_frame=index,
                changed_pixels=self.revision,observation='The area around the previous click changed since that click. Its effect may no longer be active.')
        return facts

