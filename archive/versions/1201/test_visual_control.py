import unittest,asyncio as aio,base64,time,os
import numpy as np,cv2 as cv
from types import SimpleNamespace as NS
from unittest.mock import Mock
from visual_control import Tracker,matches_cycle,signature,check
from scheduling import Replan
from mouse import send

def frame(n,img):
    return NS(n=n,pic=base64.b64encode(cv.imencode('.png',img)[1]).decode())

class VisualTest(unittest.TestCase):
    def test_cycle_and_change(self):
        a=np.zeros((240,320,3),np.uint8)
        b=a.copy();b[100:120,100:120]=255
        c=b.copy();c[90:98,88:95]=128
        act=dict(action='click',x=340,y=430)
        recent=[(signature(act),im) for im in (a,b)]
        self.assertTrue(matches_cycle(recent,act,frame(3,a)))
        self.assertFalse(matches_cycle(recent,act,frame(4,c)))
        s=NS(frames=[frame(3,a)],recent_targets=recent,log=Mock())
        with self.assertRaises(Replan):check(s,act)
        check(s,dict(act,purposeful_repeat=True))
        self.assertFalse(matches_cycle(recent,dict(act,x=600),frame(5,a)))
    def test_lost_and_ambiguous(self):
        a=np.zeros((200,320,3),np.uint8)
        cv.circle(a,(156,90),10,(255,90,90),-1)
        track=Tracker(a,(156,90))
        with self.assertRaises(ValueError):track.locate(np.zeros_like(a))
        cv.circle(a,(205,90),10,(255,90,90),-1)
        with self.assertRaises(ValueError):track.locate(a)

async def browser_test():
    from playwright.async_api import async_playwright
    from isolated_browser import worker_browser
    async with async_playwright() as pw:
        browser=await worker_browser(pw)
        try:
            for mode in ('track','fixed','lost'):
                p=await browser.new_page(viewport=dict(width=600,height=400))
                await p.set_content("""<body style="margin:0"><div id="target" style="background:#127691;width:24px;height:24px;border-radius:50%;position:absolute;left:468px;top:188px"></div><script>
                window.events=[]; window.addEventListener('pointermove',e=>{
                  if(e.buttons && e.clientX>145){target.style.top='248px';if(window.lost)target.style.display='none'}
                });window.addEventListener('pointerup',e=>events.push([e.clientX,e.clientY]));
                </script>""")
                await p.evaluate('window.lost='+str(mode=='lost').lower())
                async def capture(n):
                    return NS(n=n,pic=base64.b64encode(await p.screenshot(type='jpeg',quality=78)).decode())
                f=await capture(1)
                traces=[]
                s=NS(frames=[f],p=p,screen=(600,400),held=False,cursor=(60,200),move_interval_ms=16,
                     feedback=NS(points=[(60,200),(480,200)],sources={1:f}),supersede_pending=Mock(),
                     trace_pointer=Mock(),log=lambda name,**kw:traces.append(dict(event=name,**kw)))
                async def observe():
                    while True:s.frames.append(await capture(s.frames[-1].n+1))
                task=aio.create_task(observe())
                try:
                    act=dict(action='drag',x=100,y=500,toX=800,toY=500,path_mode='fixed' if mode=='fixed' else 'track')
                    await send(s,act,dict(step=1),aio.get_running_loop().create_future())
                finally:
                    task.cancel()
                    await aio.gather(task,return_exceptions=True)
                result=await p.evaluate('events')
                print(mode,result,[r for r in traces if r['event'] in ('retarget','tracking_lost')])
                assert len(result)==1 and not s.held
                if mode=='lost':assert result[0][0]<480
                else:assert result==[[480,260 if mode=='track' else 200]]
                await p.close()
        finally:await browser.close()
if __name__=='__main__':aio.run(browser_test())

class Recurrence(unittest.TestCase):
    def test_alternation(self):
        first=dict(action='drag',x=100,y=120,toX=180,toY=220)
        second=dict(first,x=115,toX=170)
        a=np.zeros((240,320,3),np.uint8)
        b=a.copy()
        b[80:96,150:180]=240
        seq=[(signature(first),a),(signature(second),b)]*2
        self.assertTrue(matches_cycle(seq,first,frame(7,a)))
        c=b.copy();c[50:85,50:85]=200
        self.assertFalse(matches_cycle(seq,first,frame(8,c)))
    def test_pointer_evidence(self):
        from feedback import gesture_result
        a=np.zeros((200,200,3),np.uint8)
        b=a.copy()
        a[47:53,47:53]=240
        b[97:103,97:103]=240
        f=frame(1,a);g=frame(2,b)
        f.obs={'cursor':[250,250]};g.obs={'cursor':[500,500]}
        rec=dict(step=1,action={})
        self.assertTrue(gesture_result(f,g,[(50,50),(100,100)],rec)['change_confined_to_pointer_regions'])
        b[150,150]=240
        h=frame(3,b);h.obs=g.obs
        self.assertFalse(gesture_result(f,h,[(50,50),(100,100)],rec)['change_confined_to_pointer_regions'])
