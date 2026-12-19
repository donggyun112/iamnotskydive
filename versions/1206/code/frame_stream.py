"""Reversible visual packets for an ordered sequence of decoded captures."""
import base64,json
import cv2 as cv
import numpy as np
from temporal import decode

def split_regions(mask,box,depth=0):
    # Cut only through fully unchanged rows or columns. Keep every changed pixel.
    x,y,w,h=box
    if depth>=3 or w*h<16384:
        return [box]
    region=mask[y:y+h,x:x+w]
    choices=[]
    for axis,span in ((0,w),(1,h)):
        occupied=np.flatnonzero(region.any(axis=axis))
        if len(occupied)<2:continue
        gaps=np.diff(occupied)
        i=int(gaps.argmax())
        if gaps[i]>=32:
            choices.append((gaps[i]/span,axis,int(occupied[i])+1))
    if not choices:return [box]
    _,axis,k=max(choices)
    halves=((0,0,region[:,:k]),(k,0,region[:,k:])) if axis==0 else (
            (0,0,region[:k]),(0,k,region[k:]))
    result=[]
    for dx,dy,part in halves:
        a,b,u,v=cv.boundingRect(part)
        result.extend(split_regions(mask,[x+dx+a,y+dy+b,u,v],depth+1))
    return result

def patch(old,now,sparse=False):
    if old is None or now.shape!=old.shape:
        return [0,0,now.shape[1],now.shape[0]],now.copy()
    delta=cv.absdiff(old,now)
    mask=cv.bitwise_or(cv.bitwise_or(delta[:,:,0],delta[:,:,1]),delta[:,:,2])
    x,y,w,h=cv.boundingRect(mask)
    if not w:return None
    if sparse:
        boxes=split_regions(mask,[x,y,w,h])
        if len(boxes)>1:
            return [([a,b,u,v],now[b:b+v,a:a+u].copy()) for a,b,u,v in boxes]
    return [x,y,w,h],now[y:y+h,x:x+w].copy()

def packet(root,events,after,n):
    items=[(row,tile) for row,tile in events if after<row['frame']<=n]
    if [r['frame'] for r,_ in items]!=list(range(after+1,n+1)) or not items:
        raise ValueError('noncontiguous capture interval')
    rows=[]
    pages=[]
    shelf=[]
    width=height=line=0
    x=y=0
    previous=None
    def flush():
        if not shelf:return
        page=np.zeros((max(32,height),max(32,width),3),np.uint8)
        for left,top,img in shelf:
            h,w=img.shape[:2]
            page[top:top+h,left:left+w]=img
        path=root/f"packet-{after+1}-{n}-{len(pages)}.png"
        if not cv.imwrite(str(path),page):raise OSError(path)
        pages.append(path.name)
        shelf.clear()
    for row,tile in items:
        f=row['frame']
        entry=dict(frame=f,ms=row['ms'])
        if row.get('input')!=previous:
            previous=row.get('input')
            entry['input']=previous
        tiles=tile if isinstance(tile,list) else ([] if tile is None else [tile])
        for box,img in tiles:
            w,h=box[2:]
            if x+w>1536:x=0;y+=line;line=0
            if y+h>1536 and shelf:
                flush()
                width=height=x=y=line=0
            location=[len(pages),x,y,*box]
            if 'patch' in entry:entry.setdefault('more',[]).append(location)
            else:entry['patch']=location
            if row['reset']:entry['reset']=True
            shelf.append((x,y,img))
            width=max(width,x+w);height=max(height,y+h)
            x+=w;line=max(line,h)
        rows.append(entry)
    flush()
    return dict(codec='rgb-patch-v1',after=after,through=n,events=len(rows),pages=len(pages),files=pages),rows

def picture(blob,mime):
    return dict(type='image_url',image_url=dict(url=f'data:image/{mime};base64,'+base64.b64encode(blob).decode()))

def parts(folder,interval,rows):
    after=interval['after']
    out=[dict(type='text',text='Consecutive captures in changes. frame and ms are sequence and time. Absent patch repeats the preceding pixels. Input persists until replaced. Patch [page,srcX,srcY,dstX,dstY,width,height] copies original pixels from zero-based PNG pages. reset starts a full frame. Pages are fragments, never use page positions as screen coordinates.')]
    if any('more' in r for r in rows):
        out[0]['text']+=' Apply every additional patch in more to the same frame.'
    if after:
        out.extend([dict(type='text',text=f'Previous reference screen F{after}'),reference(folder,after)])
    for i,name in enumerate(interval['files']):
        out.extend([dict(type='text',text=f'Patch page {i}'),picture((folder/name).read_bytes(),'png')])
    out.append(dict(type='text',text='Latest full screen for coordinates and the current result.'))
    return out

def pixels(part):
    return decode(base64.b64decode(part['image_url']['url'].split(',',1)[1]))

def unpack(content):
    meta=json.loads(content[0]['text'])
    info=meta['interval']
    images=iter(p for p in content if p['type']=='image_url')
    current=pixels(next(images)) if info['after'] else None
    pages=[pixels(next(images)) for _ in range(info['pages'])]
    seq=info['after']
    for row in meta['changes']:
        seq+=1
        if seq!=row['frame']:raise ValueError('frame gap')
        if 'patch' in row:
            for page,u,v,x,y,w,h in [row['patch'],*row.get('more',[])]:
                tile=pages[page][v:v+h,u:u+w]
                if row.get('reset'):current=tile.copy()
                else:current[y:y+h,x:x+w]=tile
        if current is None:raise ValueError('missing base frame')
        yield row,current
    if seq!=info['through']:raise ValueError('truncated interval')
    latest=pixels(list(images)[-1])
    if not np.array_equal(latest,current):raise ValueError('latest screen mismatch')

def reference(folder,n):
    jpg=folder/f'frame-{n}.jpg'
    if jpg.exists():return picture(jpg.read_bytes(),'jpeg')
    from temporal import restore
    return picture(cv.imencode('.png',restore(folder/'video-deltas',n))[1].tobytes(),'png')
