import asyncio as aio, unittest, tempfile, json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
import numpy as np
from frame_stream import patch,packet,pixels,picture
from steering import Channel

class Latency(unittest.IsolatedAsyncioTestCase):
    async def test_observation_never_interrupts_for_review(self):
        frame=NS(n=1)
        s=NS(frames=[frame],history=[],changed=aio.Event(),log=Mock(),stop=False,held=True,
             steering=False,reactive=True,review_gestures=True,lookahead=True,review_source=None,
             feedback=NS(pending_review=None,rejected_frame=0))
        ch=Channel.__new__(Channel)
        ch.s=s
        ch.chat=NS(data={},prepare=lambda *_:dict(messages=[dict(role='user',content=[dict(type='text',text='test')])]))
        ch.attempt=0
        started=aio.Event()
        cancelled=aio.Event()
        async def delayed(*args):
            started.set()
            try:await aio.Event().wait()
            finally:cancelled.set()
        ch.post=delayed
        task=aio.create_task(ch.turn(1,dict(latest_frame=1)))
        await aio.wait_for(started.wait(),1)
        s.frames.append(NS(n=2))
        s.changed.set()
        s.changed=aio.Event()
        await aio.sleep(.01)
        self.assertFalse(task.done())
        s.feedback.pending_review=dict(step=1,after=3)
        s.feedback.rejected_frame=3
        s.changed.set()
        await aio.sleep(.01)
        self.assertFalse(task.done() or cancelled.is_set())
        task.cancel()
        await aio.gather(task,return_exceptions=True)
        self.assertTrue(cancelled.is_set() and s.held)
    def test_separated_changes(self):
        a=np.zeros((1000,1000,3),np.uint8)
        b=a.copy()
        b[5:21,8:24]=1
        b[980:990,932:950]=255
        with tempfile.TemporaryDirectory() as d:
            info,rows=packet(Path(d),[(dict(frame=2,ms=50,reset=False),patch(a,b,sparse=True))],1,2)
            self.assertEqual(len(rows[0]['more']),1)
            img=pixels(picture((Path(d)/info['files'][0]).read_bytes(),'png'))
            self.assertLess(img.size,b.size/100)
            for _,u,v,x,y,w,h in [rows[0]['patch'],*rows[0]['more']]:
                a[y:y+h,x:x+w]=img[v:v+h,u:u+w]
            np.testing.assert_array_equal(a,b)
