"""Screen-only evidence and tracking for model-selected targets."""
import math
import cv2 as cv
import numpy as np
from feedback import pixels
from mouse import xy
from scheduling import Replan

def _moving_points(frames,frame):
    prev=next((f for f in reversed(frames) if frame.at-f.at>=.12),None)
    if prev is None or frame.at-prev.at>.25:return
    before,now=[cv.cvtColor(pixels(f),cv.COLOR_BGR2GRAY) for f in (prev,frame)]
    if before.shape!=now.shape:return
    mask=cv.threshold(cv.absdiff(before,now),36,255,cv.THRESH_BINARY)[1]
    points=cv.goodFeaturesToTrack(now,16,.05,36,mask=mask)
    if points is None:return
    old,ok,err=cv.calcOpticalFlowPyrLK(now,before,points,None)
    back,valid,_=cv.calcOpticalFlowPyrLK(before,now,old,None)
    scale=1000/np.array(now.shape[::-1])
    for i,p in enumerate(points[:,0]):
        if not ok[i,0] or not valid[i,0] or err[i,0]>16 or math.dist(p,back[i,0])>2:continue
        delta=(p-old[i,0])*scale
        if np.linalg.norm(delta)<4:continue
        yield np.rint(p*scale).astype(int).tolist(),delta,frame.at-prev.at

def motion_cues(frames,frame):
    """Legacy model input only."""
    from itertools import islice
    return [dict(xy=pos,velocity=np.rint(delta/dt).astype(int).tolist())
            for pos,delta,dt in islice(_moving_points(frames,frame),6)]

class Tracker:
    def __init__(self,img,point):
        x,y=point
        l,t=max(0,x-19),max(0,y-19)
        self.ref=img[t:y+20,l:x+20].copy()
        self.offset=(x-l,y-t)
        self.point=point
        if self.ref.std((0,1)).max()<14:raise ValueError('No distinct visual anchor')
        self.locate(img)
    def locate(self,img):
        x,y=self.point
        l,t=max(0,x-128),max(0,y-128)
        scores=cv.matchTemplate(img[t:y+129,l:x+129],self.ref,cv.TM_CCOEFF_NORMED)
        _,score,_,(u,v)=cv.minMaxLoc(scores)
        scores[max(0,v-12):v+13,max(0,u-12):u+13]=-1
        candidate=(l+u+self.offset[0],t+v+self.offset[1])
        if score<.83 or score-scores.max()<.1 or math.dist(candidate,self.point)>100:
            raise ValueError('Visual anchor lost or ambiguous')
        self.point=candidate
        return candidate


def continuity_loss(frames,source):
    """Image-only overlap experiment. A missing initial anchor is inconclusive."""
    later=[f for f in frames if f.n>source.n]
    if any(f.delta.get('pixels',0)>.20*math.prod(source.obs['screen']) for f in later):
        return 'scene_change'
    anchor=next(_moving_points(frames,source),None)
    if anchor is None:return None
    img=pixels(source)
    x,y=anchor[0]
    try:
        tracker=Tracker(img,(round(x*img.shape[1]/1000),round(y*img.shape[0]/1000)))
    except ValueError:
        return None
    last=source
    for f in later:
        if f is not later[-1] and f.at-last.at<.12:continue
        try:tracker.locate(pixels(f))
        except ValueError:return 'anchor_lost'
        last=f
    return None

def sample(frame):
    return cv.resize(pixels(frame),(320,240),interpolation=cv.INTER_AREA)

def signature(act):
    if act['action']=='path':
        return (-100 if act['interpolation']=='smooth' else -200,*(v for pair in act['points'] for v in pair))
    return tuple(act[k] for k in (('x','y','toX','toY') if act['action']=='drag' else ('x','y')))

def same_action(a,b):
    return len(a)==len(b) and max(abs(x-y) for x,y in zip(a,b))<=4

def matches_cycle(recent,act,frame):
    key=signature(act)
    matches=[prev for k,prev in recent if same_action(k,key)]
    if len(matches)<2:return False
    current=sample(frame)
    return any(np.count_nonzero(cv.absdiff(prev,current).max(2)>25)<5 for prev in matches)

def request_detail(s,act,reason):
    s.detail=dict(center=act['points'][0] if act['action']=='path' else [act['x'],act['y']],reason=reason)
    if act['action']=='drag':s.detail['end']=[act['toX'],act['toY']]
    s.log('detail_requested',frame=s.frames[-1].n,**s.detail)
    raise Replan(reason)

def check(s,act):
    if act['action']=='inspect':
        if getattr(s,'parallel_dsl',False):
            if 'x' in act or 'y' in act:xy(act,('x','y'),s.screen)
            s.detail=dict(reason='Requested closer view of the full screen.')
            s.log('detail_requested',frame=s.frames[-1].n,**s.detail)
            raise Replan(s.detail['reason'])
        xy(act,('x','y'),s.screen)
        request_detail(s,act,'Requested closer view. Use it to choose a precise target.')
    if act['action'] not in ('click','drag','path'):return
    if act['action']=='drag' and act.get('path_mode','fixed') not in ('fixed','track'):
        raise ValueError('Unsupported path mode')
    # Skydive mode runs every command the model sent. A double click is a repeated input as well.
    if not getattr(s,'skydive_input',False) and matches_cycle(s.recent_targets,act,s.frames[-1]) and not act.get('purposeful_repeat',False):
        s.cycle_frame=s.frames[-1].n
        request_detail(s,act,'Repeated input and screen state, possibly an alternating cycle. Input withheld. Inspect changes and current pointer location. Choose a different method unless the task explicitly needs repetition.')

def add_detail(user,request):
    import base64
    from temporal import decode
    parts=user['content']
    idx=max(i for i,p in enumerate(parts) if p['type']=='image_url')
    image=decode(base64.b64decode(parts[idx]['image_url']['url'].split(',',1)[1]))
    h,w=image.shape[:2]
    crops=[];bounds=[]
    for key in ('center','end'):
        if key not in request:continue
        x,y=request[key]
        l=max(0,min(w-160,round(x*w/1000)-80))
        t=max(0,min(h-160,round(y*h/1000)-80))
        roi=image[t:t+160,l:l+160]
        crops.append(cv.resize(roi,None,fx=3,fy=3,interpolation=cv.INTER_NEAREST))
        bounds.append([round(l*1000/w),round(t*1000/h),round((l+roi.shape[1])*1000/w),round((t+roi.shape[0])*1000/h)])
    from frame_stream import picture
    label=f'Enlarged current regions left to right. Full-screen bounds [left,top,right,bottom] in 0..1000 units {bounds}. Use full-screen coordinates. '+request['reason']
    parts[idx:idx]=[dict(type='text',text=label),picture(cv.imencode('.png',cv.hconcat(crops))[1].tobytes(),'png')]
