"""Use captured pixels for target continuity and completed gesture evidence."""
from collections import deque
import base64
import os
import cv2 as cv
import numpy as np
from temporal import decode
from evidence import rectangle,compare
from mouse import xy


def pixels(frame):
    return decode(base64.b64decode(frame.pic))


def changed_target(before, after, point):
    if before.shape != after.shape:
        return True
    h,w=before.shape[:2]
    box=rectangle([point],22,w,h)
    count,a,b=compare(before,after,box)
    if count < 0.08*a.shape[0]*a.shape[1]:
        return False
    # Highlighted controls can change background and invert text in place.
    x,y=point
    def gradient(img):
        band=img[max(0,y-9):y+10,max(0,x-32):x+33]
        gray=cv.cvtColor(band,cv.COLOR_BGR2GRAY)
        return cv.magnitude(cv.Sobel(gray,cv.CV_32F,1,0),cv.Sobel(gray,cv.CV_32F,0,1))
    old,new=gradient(before),gradient(after)
    if min(old.std(),new.std())>20 and cv.matchTemplate(old,new,cv.TM_CCOEFF_NORMED)[0,0]>.9:
        return False
    # A small pointer sprite can overlap a solid control.
    return count>=.30*a.shape[0]*a.shape[1] or old.std()>20


def gesture_result(before, after, points, record):
    a,b=pixels(before),pixels(after)
    if a.shape!=b.shape:
        return None
    h,w=a.shape[:2]
    box=rectangle(points,12,w,h)
    count,old,new=compare(a,b,box)
    bounds=None
    if count:
        x,y,width,height=cv.boundingRect((cv.absdiff(old,new).max(2)>36).astype('uint8'))
        bounds=[box[0]+x,box[1]+y,box[0]+x+width,box[1]+y+height]
    expected=record['action'].get('expected_effect','other')
    outside=None
    if expected in ('along_path','beyond_path') and len(points)==2:
        x0,y0=box[:2]
        corridor=np.zeros(old.shape[:2],np.uint8)
        cv.line(corridor,*(tuple((x-x0,y-y0)) for x,y in points),255,9)
        delta=(cv.absdiff(old,new).max(2)>36)
        outside=int((delta & (corridor==0)).sum())
    background=np.median(old[::2,::2],axis=(0,1))
    delta=np.max(np.abs(new-background),axis=2)-np.max(np.abs(old-background),axis=2)
    pointer_only=False
    if count and getattr(before,'obs',{}).get('cursor') and getattr(after,'obs',{}).get('cursor'):
        u,v=xy(dict(zip(('x','y'),before.obs['cursor'])),('x','y'),(w,h))
        X,Y=xy(dict(zip(('x','y'),after.obs['cursor'])),('x','y'),(w,h))
        if max(abs(X-u),abs(Y-v))>=4:
            diff=(cv.absdiff(a,b).max(2)>36).astype('uint8')
            regions=[rectangle([pt],15,w,h) for pt in ((u,v),(X,Y))]
            both=all(diff[t:b1,l:r].any() for l,t,r,b1 in regions)
            for l,t,r,b1 in regions:diff[t:b1,l:r]=0
            pointer_only=bool(both and not diff.any())
    return dict(change_confined_to_pointer_regions=pointer_only,closer_to_local_color=int((delta < -36).sum()),farther_from_local_color=int((delta > 36).sum()),expected=expected,off_path_pixels=outside,step=record['step'],intent=record['action'].get('intent',''),
                before=before.n,after=after.n,box_ltrb=box,changed_pixels=count,observed_ltrb=bounds)


def needs_review(result):
    """Check prediction consistency only. The task outcome remains unknown."""
    count=result['changed_pixels']
    outside=result['off_path_pixels']
    if count==0:return True
    if outside is None:return False
    if result['expected']=='beyond_path':return outside<min(8,count)
    return result['expected']=='along_path' and outside>max(12,count*.40)


def review_reason(result):
    if not result or result['expected'] not in ('along_path','beyond_path'):return
    if result['change_confined_to_pointer_regions'] or not needs_review(result):return
    if not result['changed_pixels']:return 'no_visible_change'
    return 'path_distribution'


def isolated(s,frame,step):
    # Capture can overlap a later input even when finished was sampled before it.
    return (frame.finished==step==s.finished and not frame.obs.get('running')
            and (len(s.history)==step or s.history[step]['status']!='in flight'))


def path_effect(result):
    if (not result or result['off_path_pixels'] is None or result['changed_pixels']<8
            or result['change_confined_to_pointer_regions']):return 'unknown'
    return 'unknown' if needs_review(result) else 'verified'


class Feedback:
    def __init__(self):
        self.start=None
        self.points=[]
        self.last=None
        self.sources={}
        self.samples=deque()
        self.recovery=os.getenv('EFFECT_RECOVERY')=='1'
        self.pending_review=None
        self.observed=0

    def begin(self,s,act):
        op=act['action']
        if op=='path':
            from pointer_path import samples
            self.start=s.frames[-1]
            self.points=samples(act,s.screen)
        elif op=='drag':
            self.start=s.frames[-1]
            self.points=[xy(act,keys,s.screen) for keys in [('x','y'),('toX','toY')]]
        elif op=='down':
            self.start=s.frames[-1]
            self.points=[tuple(map(round,s.cursor))]
        elif op=='move' and self.start is not None:
            self.points.append(xy(act,('x','y'),s.screen))

    def delivered(self,record,at):
        if self.start is None or record['action']['action'] not in ('up','drag','path'):
            return
        self.samples.append((self.start,tuple(self.points),record,at))
        self.start=None

    def observe(self,s,after):
        if self.recovery and after.finished>self.observed:
            for row in s.history[self.observed:after.finished]:
                if row['status']=='ACK':row['observed_frame']=after.n
            self.observed=after.finished
        if self.pending_review:
            before,points,record,reason=self.pending_review
            self.pending_review=None
            # A later input could explain the difference, so do not attribute it here.
            if isolated(s,after,record['step']):
                check=gesture_result(before,after,points,record)
                record['path_effect']=path_effect(check)
                if reason=='path_distribution' and review_reason(check)==reason and check['changed_pixels']>=8:
                    record['path_effect']='contradicted'
                    s.mismatch_frame=after.n
                    s.log('effect_mismatch',step=record['step'],frame=after.n,reason=reason,
                          expected=check['expected'],changed_pixels=check['changed_pixels'],
                          off_path_pixels=check['off_path_pixels'])
        while self.samples and self.samples[0][3]<=after.at:
            before,points,record,_=self.samples.popleft()
            result=gesture_result(before,after,points,record)
            if result is None:continue
            if getattr(s,'fact_history',False):
                record['visual_result']=dict(frame=after.n,changed_pixels=result['changed_pixels'],
                    bounds=result['observed_ltrb'],closer_to_local_color=result['closer_to_local_color'],
                    farther_from_local_color=result['farther_from_local_color'])
            self.last=result
            s.log('gesture_evidence',**result)
            if self.recovery and record.get('status')=='ACK':
                record['path_effect']='unknown'
                if before.finished!=record['step']-1 or not isolated(s,after,record['step']):continue
                record['path_effect']=path_effect(result)
                reason=review_reason(result)
                if reason and (not result['changed_pixels'] or result['changed_pixels']>=8):
                    self.pending_review=(before,points,record,reason)
