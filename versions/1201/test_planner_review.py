import asyncio as aio, unittest,time,numpy as np
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from planner_review import Review
from scheduling import Replan

class TestReview(unittest.IsolatedAsyncioTestCase):
 def setup_review(self):
    self.a=NS(n=1,at=time.monotonic(),finished=1,small=np.zeros((60,60,3),np.uint8),pic='a')
    self.b=NS(n=2,at=time.monotonic(),finished=1,small=255-self.a.small,pic='b')
    self.s=NS(held=False,frames=[self.a],feedback=NS(pending_sample=False),history=[dict(action=dict(action='click'))],log=lambda *args,**kwargs:None)
    return Review(NS(s=self.s,attempt=1),self.a)
 async def test_early(self):
    r=self.setup_review()
    r.ask=AsyncMock(return_value=.8)
    self.assertEqual(await r.monitor(),'done')
    self.assertFalse(r.open.is_set())
 async def test_replan(self):
    r=self.setup_review()
    r.ask=AsyncMock(side_effect=[.1,.6])
    job=aio.create_task(r.monitor())
    await aio.wait_for(r.open.wait(),1)
    await r.gate(dict(action='click'))
    with self.assertRaises(Replan):await r.gate(dict(action='done'))
    self.s.frames.append(self.b)
    self.assertEqual(await aio.wait_for(job,1),'replan')
 async def test_own_effect(self):
    r=self.setup_review()
    r.ask=AsyncMock(return_value=.1)
    job=aio.create_task(r.monitor())
    await aio.wait_for(r.open.wait(),1)
    self.s.last_dispatch=self.a.at
    self.s.frames.append(self.b)
    await aio.sleep(.22)
    job.cancel()
    await aio.gather(job,return_exceptions=True)
    self.assertEqual(r.ask.await_count,1)
