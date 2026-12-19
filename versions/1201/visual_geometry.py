"""Measure visible regions in normalized screen space, without application access."""
import cv2 as cv
import numpy as np

def diagonal_anchors(image,history):
    """Sample visible diagonals on the white drawing board, excluding rectangle interiors."""
    h,w=image.shape[:2]
    lines=[]
    for row in history:
        a=row['action']
        if row['status']!='ACK' or a['action']!='drag':continue
        x,y,u,v=(a[k] for k in ('x','y','toX','toY'))
        if min(abs(u-x),abs(v-y))<80:continue
        points=[]
        for i in range(1,10):
            px,py=round(x+(u-x)*i/10),round(y+(v-y)*i/10)
            if image[min(h-1,round(py*h/1000)),min(w-1,round(px*w/1000))].max()<128:
                points.append([px,py])
        if len(points)>=8:lines.append(points)
    return lines

def regions(image):
    h,w=image.shape[:2]
    kernel=np.ones((3,3),np.uint8)
    span=cv.subtract(cv.dilate(image,kernel),cv.erode(image,kernel))
    smooth=(span.max(axis=2)<24).astype('uint8')
    result=[]
    _,labels,stats,_=cv.connectedComponentsWithStats(smooth,connectivity=4)
    for i,(x,y,bw,bh,area) in enumerate(stats[1:],1):
        if bw<.08*w or bh<.08*h or area<.015*w*h:continue
        local=labels[y:y+bh,x:x+bw]==i
        # Fill narrow gaps within this component's own bounds only.
        mask=cv.morphologyEx(local.astype('uint8'),cv.MORPH_CLOSE,np.ones((7,7),np.uint8))
        outlines,_=cv.findContours(mask,cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)
        if max(cv.contourArea(c) for c in outlines)<.93*bw*bh:continue
        box=[round(1000*v/d) for v,d in zip([x,y,x+bw,y+bh],[w,h,w,h])]
        pixels=image[y:y+bh:5,x:x+bw:5][local[::5,::5]]
        if not pixels.size:continue
        color=np.median(pixels,axis=0).astype(int)[::-1]
        result.append(dict(ltrb=box,rgb='#%02x%02x%02x'%tuple(color)))
    return result

def nearby_edges(image,history):
    """Nearest visible contrast past the corners of previous changes along each axis."""
    h,w=image.shape[:2]
    data=[]
    for row in history:
        bounds=row.get('visual_result',{}).get('bounds')
        if not bounds:continue
        l,t,r,b=bounds
        if not (0<=l<r<=w and 0<=t<b<=h):continue
        x,y=r-1,b-1
        edges={}
        for name,lines,start,direction,scale in [
            ('below',[image[b:,u] for u in (l,x)],b,1,h),
            ('above',[image[:t,u][::-1] for u in (l,x)],t-1,-1,h),
            ('left',[image[v,:l][::-1] for v in (t,y)],l-1,-1,w),
            ('right',[image[v,r:] for v in (t,y)],r,1,w)]:
            points=[]
            for line in lines:
                if len(line)<4:break
                hits=np.flatnonzero(np.max(np.abs(line.astype('int16')-line[1]),axis=1)>70)
                if not len(hits) or hits[0]<3 or hits[0]>.15*scale:break
                points.append(round((start+direction*int(hits[0]))*1000/scale))
            if len(points)==2:edges[name]=points
        if edges:data.append(dict(step=row['step'],**edges))
    return data
