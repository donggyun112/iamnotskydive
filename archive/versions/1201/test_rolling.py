import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace as N
from rolling import Buffer, run
from incremental import Replan,record
from freefall_input import current

class SerialRequests(unittest.IsolatedAsyncioTestCase):
 async def test_next_frame_does_not_start_a_second_request(self):
    chat=Mock(dsl=False)
    chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
    chat.finish.return_value=(None,{})
    events=[]
    async def post(endpoint,body,step):
        events.append(('start',step))
        if step==1:
            s.frames.append(N(n=2,obs={}))
            await asyncio.sleep(.8)  # Cross the former 700 ms launch interval.
        else:
            s.stop='done'
        events.append(('end',step))
        return {},0,0
    with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',PARALLEL_DSL='0'):
        s=N(channel=N(chat=chat,post=post),frames=[N(n=1,obs={})],goal='',asset=None,
            history=[],files=[],journal=[],out=Path(tmp),log=Mock(),snapshot=Mock(),
            observe_goal=Mock(),reported_inputs=0,boundary=0,timeline=N(committed=2))
        self.assertEqual(await asyncio.wait_for(run(s),3),'done')
    self.assertEqual(events,[('start',1),('end',1),('start',2),('end',2)])

class Test(unittest.TestCase):
 def setUp(self):
    self.j=[]
    s=N(history=[],stop=None,log=lambda event,**kw:self.j.append((event,kw)))
    def accept(i,a):
        s.history.append(a)
        s.count+=1
    s.accept=accept
    self.b=Buffer(s)
 def view(self):return N(prior=len(self.b.s.history),count=0,source=1,source_view=None,boundary=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
 def test_first_and_late(self):
    a=self.view();v=self.view()
    self.b.submit(v,2,dict(action='click'))
    self.assertEqual(len(self.b.s.history),1)
    with self.assertRaises(Replan):self.b.submit(a,1,dict(action='click'))
    self.b.submit(v,2,dict(action='move'))
    self.assertEqual(len(self.b.s.history),2)
 def test_future(self):
    v=self.view();b=self.b
    b.update(v,1,['A','B']);b.update(v,3,['A','D'])
    self.assertEqual(self.j[-1][1]['keep'],1)
    b.update(v,2,['C']);self.assertEqual(b.plan,['A','D'])
 def test_log(self):
    rows=[dict(step=i,action=dict(action='click',intent=str(i))) for i in range(1,19)]
    j=[];r=dict(event='observation',goal=dict(visible='first'))
    record(j,r);r['goal']['visible']='new'
    meta=current(dict(history=rows,receipts_before_capture=18,journal=j))
    self.assertEqual(meta['history'],rows)
    self.assertEqual(meta['journal'][0]['goal']['visible'],'first')
