"""Frame-indexed keyframes and reversible deltas on decoded browser screenshots."""
import json
import base64
from functools import lru_cache
import zlib
import cv2 as cv
import numpy as np

ROWS_PER_IMAGE = 6
KEY_INTERVAL = 60
LOCAL_THRESHOLD = 300

def pointer_motion(mask, before, current, after):
    """Only classify a small change confined to successive unpressed pointer positions."""
    if not all((before, current, after)) or not (current.get('running') or after.get('running')):
        return False
    if any(p['left_down'] for p in (before,current,after)):
        return False
    if current['finished'] != after['finished']:
        return False
    h,w=mask.shape
    points=np.array([p['cursor'] for p in (before,current,after)])*[w/1000,h/1000]
    if np.max(np.ptp(points,axis=0))<2:
        return False
    y,x=mask.nonzero()
    if not len(x) or len(x)>2*32**2:
        return False
    near=(np.abs(x[:,None]-points[:,0])<=32)&(np.abs(y[:,None]-points[:,1])<=32)
    return bool(near.any(axis=1).all() and near[:,0].any() and near[:,1:].any())

def decode(blob):
    return cv.imdecode(np.frombuffer(blob,np.uint8),cv.IMREAD_COLOR)

@lru_cache(maxsize=128)
def history_patch(before, current):
    """Return a lossless replacement rectangle, or None for a new full frame."""
    if not all(url.startswith('data:image/') and ';base64,' in url for url in (before,current)):
        return None
    old, new = (decode(base64.b64decode(url.split(',',1)[1])) for url in (before,current))
    if old is None or new is None or old.shape != new.shape:
        return None
    b,g,r = cv.split(cv.absdiff(old,new))
    x,y,w,h = cv.boundingRect(cv.bitwise_or(cv.bitwise_or(b,g),r))
    if not w or w*h >= new.shape[0]*new.shape[1]//2:
        return None
    ok, data = cv.imencode('.png',new[y:y+h,x:x+w])
    if not ok or data.size*4//3+128 >= len(current):
        return None
    return (x,y,w,h), 'data:image/png;base64,'+base64.b64encode(data).decode()

def compact_history(messages):
    """Only transform historical user images. Keep stored turns intact."""
    result=[]
    previous=None
    depth=0
    for message in messages:
        if message['role']!='user':
            result.append(message)
            continue
        parts=[]
        for part in message['content']:
            if part['type']!='image_url':
                parts.append(part)
                continue
            url=part['image_url']['url']
            if url==previous:
                parts.append(dict(type='text',text='Same pixels as preceding observation.'))
                continue
            patch=history_patch(previous,url) if previous and depth<7 else None
            previous=url
            if patch is None:
                depth=0
                parts.append(part)
                continue
            depth+=1
            box,crop=patch
            parts.append(dict(type='text',text=f'Patch on preceding image, top-left x,y,width,height={box} px. Rest unchanged.'))
            parts.append(dict(part,image_url=dict(part['image_url'],url=crop)))
        result.append(dict(message,content=parts))
    return result

def restore(folder,n):
    """Reconstruct any capture from the nearest keyframe and its XOR chain."""
    rows=[json.loads(l) for l in (folder/'index.jsonl').read_text().splitlines()]
    if not 1<=n<=len(rows):raise IndexError(n)
    start=max(i for i in range(n) if rows[i]['key'])
    for row in rows[start:n]:
        if not row['bytes']:continue
        raw=zlib.decompress((folder/f"{row['frame']}.z").read_bytes())
        patch=np.frombuffer(raw,np.uint8).reshape(row['shape'])
        if row['key']:pixels=patch.copy()
        else:cv.bitwise_xor(pixels,patch,dst=pixels)
    return pixels

def panel(pixels,box):
    x,y,w,h=box
    src=pixels[y:y+h,x:x+w]
    scale=min(264/w,136/h,3)
    size=(max(1,int(w*scale)),max(1,int(h*scale)))
    tile=np.full((136,264,3),32,np.uint8)
    a,b=(264-size[0])//2,(136-size[1])//2
    tile[b:b+size[1],a:a+size[0]]=cv.resize(src,size,interpolation=cv.INTER_AREA if scale<1 else cv.INTER_NEAREST)
    return tile

class ActionWindow:
    """Sample changes from the first enqueue until the next inference snapshot."""
    def __init__(self):
        self.start=None
        self.last=None
        self.history=[]

    def begin(self,at):
        if self.start is None:self.start=at

    @staticmethod
    def priority(frame):
        # Effects compare the input's target before delivery and on its first
        # post-receipt frame. A visible change is evidence, not proof of success.
        recent=getattr(frame,'effects',{}).get('recent',[])
        if recent:
            effect=recent[-1]
            if (effect['step']==frame.finished and effect['after']==frame.n
                    and effect['local_changed_pixels']>=12):
                if effect['op']=='click':return 2,frame.n
                if effect['op'] in ('drag','path'):return 1,frame.n
        return 0,frame.delta.get('peak',frame.delta['pixels'])

    def observe(self,frame):
        if self.start is None or frame.at<self.start:return
        delta=frame.delta
        if delta.get('pointer_motion') or delta['pixels']<12:return
        # Only a subsequent change makes the prior scene historical. The current
        # scene is always sent separately, even if it sat still for many frames.
        prior=self.last
        self.last=frame
        if prior is None:return
        pool=[prior]+[f for f in self.history if f.pic!=prior.pic]
        pool=[f for f in pool if f.pic!=frame.pic]
        pool.sort(key=self.priority,reverse=True)
        if pool:
            best=pool.pop(0)
            pool.sort(key=lambda f:f.finished!=best.finished,reverse=True)
            self.history=[best]+pool[:1]
        else:self.history=[]

    def take(self,latest):
        result=[f for f in self.history if f.n<latest.n and f.pic!=latest.pic]
        self.start=self.last=None
        self.history=[]
        return result

class Timeline:
    def __init__(self,out):
        self.root=out/'video-deltas'
        self.root.mkdir(exist_ok=True)
        self.all_frames=False
        self.previous=None
        self.prior_inputs=None
        self.events=[]
        self.committed=0
        self.last_major=0

    def append(self,n,ms,jpg,inputs=None,after=None):
        now=decode(jpg)
        old=self.previous
        reset=old is None or old.shape!=now.shape
        key=reset or (n-1)%KEY_INTERVAL==0
        xor=None if reset else cv.bitwise_xor(old,now)
        changed=0
        different=reset or bool(cv.norm(xor,cv.NORM_INF))
        if different and not reset:
            diff=cv.cvtColor(cv.absdiff(old,now),cv.COLOR_BGR2GRAY)
            mask=cv.threshold(diff,36,255,cv.THRESH_BINARY)[1]
            changed=cv.countNonZero(mask)
        raw=now if key else xor
        data=zlib.compress(memoryview(raw),1) if key or different else b''
        if data:(self.root/f'{n}.z').write_bytes(data)
        row=dict(frame=n,ms=ms,key=key,shape=now.shape,bytes=len(data),pixels=changed)
        if inputs is not None:
            row['input']=inputs
            row['previous_input']=self.prior_inputs
            self.prior_inputs=inputs
        if changed>=12:
            if after and pointer_motion(mask,row.get('previous_input'),inputs,after):
                row['pointer_motion']=True
            # A tight view of the densest connected change keeps tiny UI changes legible.
            blobs,_=cv.findContours(cv.dilate(mask,np.ones((9,9),np.uint8)),cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)
            x,y,w,h=cv.boundingRect(max(blobs,key=cv.contourArea))
            # Group adjacent updates such as two controls changing state together.
            if len(blobs)>1:
                nearby=[b for b in blobs if cv.contourArea(b)>120 and
                        abs(cv.boundingRect(b)[0]-x)<180 and abs(cv.boundingRect(b)[1]-y)<260]
                if nearby:x,y,w,h=cv.boundingRect(np.vstack(nearby))
            if changed>now.shape[0]*now.shape[1]*.20:x,y,w,h=cv.boundingRect(mask)
            l,t=max(0,x-38),max(0,y-34)
            box=[l,t,min(now.shape[1],x+w+38)-l,min(now.shape[0],y+h+34)-t]
            row['box']=box
            row['peak']=cv.countNonZero(mask[t:t+box[3],l:l+box[2]])
            if not self.all_frames:
                pair=cv.hconcat([panel(old,box),panel(now,box)])
                preview=cv.imencode('.png',pair)[1].tobytes()
        if self.all_frames:
            from frame_stream import patch
            row['reset']=reset
            preview=patch(old,now,sparse=True) if different else None
        with (self.root/'index.jsonl').open('a') as f:print(json.dumps(row),file=f)
        self.previous=now
        return row,preview if self.all_frames or changed>=12 else None

    def publish(self,item):
        row,preview=item
        if self.all_frames or preview is not None:self.events.append((row,preview))
        if not row.get('pointer_motion') and row.get('peak',0)>=LOCAL_THRESHOLD:self.last_major=row['frame']
        return row

    def window(self,n):
        if self.all_frames:
            from frame_stream import packet
            return packet(self.root.parent,self.events,self.committed,n)
        events=[e for e in self.events if self.committed<e[0]['frame']<=n]
        meta=dict(after=self.committed,through=n,events=len(events))
        if not events:return meta,[]
        rows=[]
        # Pack consecutive crops together without dropping frames on long turns.
        per_page=max(ROWS_PER_IMAGE,(len(events)+15)//16)
        for start in range(0,len(events),per_page):
            page=start//per_page
            tiles=[]
            for r,blob in events[start:start+per_page]:
                info={k:r[k] for k in ('frame','ms','box','pixels','input','previous_input') if k in r}
                rows.append(dict(info,page=page))
                header=np.full((24,528,3),32,np.uint8)
                cv.putText(header,f"F{r['frame']-1} before     {r['ms']}ms           F{r['frame']} after",(6,17),cv.FONT_HERSHEY_SIMPLEX,.46,(240,240,240),1,cv.LINE_AA)
                tiles.extend([header,decode(blob)])
            suffix=f'-{page}' if page else ''
            cv.imwrite(str(self.root.parent/f'changes-{n}{suffix}.png'),cv.vconcat(tiles))
        meta['pages']=page+1
        return meta,rows

    def commit(self,n):
        self.committed=n
        self.events[:]=[e for e in self.events if e[0]['frame']>n]
