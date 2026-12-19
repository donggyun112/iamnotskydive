"""One physical gesture through ordered screen coordinates."""
from math import ceil,dist

def waypoints(act,screen):
    if act.get('interpolation') not in ('smooth','linear'):
        raise ValueError('path requires smooth or linear interpolation')
    raw=act.get('points')
    if not isinstance(raw,list):raise ValueError('path needs coordinate pairs')
    points=[]
    for pair in raw:
        if not isinstance(pair,list) or len(pair)!=2 or any(type(v) not in (float,int) or not 0<=v<=1000 for v in pair):
            raise ValueError('path points must be [x,y] within 0..1000')
        p=tuple(min(n-1,round(v*n/1000)) for v,n in zip(pair,screen,strict=True))
        if not points or points[-1]!=p:points.append(p)
    if len(points)<2:raise ValueError('path needs two distinct positions')
    return points

def samples(act,screen):
    pts=waypoints(act,screen)
    closed=pts[0]==pts[-1]
    result=[pts[0]]
    def control(p,a,b):
        return tuple(max(0,min(n-1,x+(v-u)/6)) for x,u,v,n in zip(p,a,b,screen))
    for i,(a,b) in enumerate(zip(pts,pts[1:])):
        if act['interpolation']=='smooth':
            # Uniform Catmull-Rom tangents, including the join of a closed stroke.
            prev=pts[i-1] if i else pts[-2] if closed else a
            nxt=pts[i+2] if i+2<len(pts) else pts[1] if closed else b
            c=control(a,prev,b)
            d=control(b,nxt,a)
        else:
            c=tuple((2*x+y)/3 for x,y in zip(a,b))
            d=tuple((x+2*y)/3 for x,y in zip(a,b))
        # The derivative is bounded by three times the longest control edge.
        count=max(1,ceil(3*max(dist(a,c),dist(c,d),dist(d,b))/5))
        for j in range(1,count):
            t=j/count
            u=1-t
            p=tuple(round(u**3*x+3*u*u*t*y+3*u*t*t*z+t**3*w) for x,y,z,w in zip(a,c,d,b))
            if p!=result[-1]:result.append(p)
        if b!=result[-1]:result.append(b)
    return result
