"""Requests and moves that do not wait for earlier replies or moves (SKYDIVE_NO_WAIT=1)."""
import asyncio,json,os,time,unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_input_contract as contract
from scheduling import Replan

ON=dict(SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1',SKYDIVE_REPLACE_QUEUED_MOVE='1',SKYDIVE_NO_WAIT='1')


@patch.dict(os.environ,INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',
            INPUT_CAUSALITY='1',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',
            COMPACT_PROGRESS='1',ROLLING_TRIAL='1',VISUAL_CONTROL='0',REACTIVE='0')
class NoWait(contract.Contract):
    def two(self):
        self.begin()
        old=self.v,self.turn
        self.begin()
        return old,(self.v,self.turn)

    @patch.dict(os.environ,ON)
    async def test_newest_screen_wins(self):
        (old,first),(new,second)=self.two()
        self.buf.submit(old,first,dict(action='move',x=11,y=20))
        self.buf.submit(new,second,dict(action='move',x=33,y=20))
        with self.assertRaises(Replan):self.buf.submit(old,first,dict(action='move',x=12,y=20))
        self.buf.finish(first)
        self.assertEqual(self.buf.owner,second)
        self.buf.finish(second)
        await self.drain()
        self.assertEqual([r['action']['x'] for r in self.s.history if r['status']=='ACK'][-1],33)

    async def test_off_by_default(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_NO_WAIT='0')):
            (old,first),(new,second)=self.two()
            self.buf.submit(old,first,dict(action='move',x=11,y=20))
            with self.assertRaises(Replan):self.buf.submit(new,second,dict(action='move',x=33,y=20))

    @patch.dict(os.environ,ON)
    async def test_other_inputs_are_not_taken_over(self):
        for held,later in (('down','move'),('move','click')):
            with self.subTest(held=held,later=later):
                await self.asyncSetUp() if self.s.history else None
                (old,first),(new,second)=self.two()
                self.buf.submit(old,first,dict(action=held,x=11,y=20))
                with self.assertRaises(Replan):self.buf.submit(new,second,dict(action=later,x=33,y=20))

    @patch.dict(os.environ,ON)
    async def test_unfinished_move_does_not_delay_the_next_look(self):
        from rolling import check_overlap,ready_frame
        row=lambda op:dict(action=dict(action=op),status='in flight')
        frame=SimpleNamespace(n=5,finished=0)
        s=SimpleNamespace(frames=[frame],finished=0,held=False,held_keys={},history=[row('move'),row('move')])
        self.assertIs(ready_frame(s,4,True),frame)
        self.assertIsNone(ready_frame(s,5,True))
        self.assertTrue(await check_overlap(s,SimpleNamespace(boundary=0,prior=2),1,'move'))
        s.history[0]=row('click')
        self.assertIsNone(ready_frame(s,4,True))
        s.history[0]=row('move')
        s.held=True
        self.assertIsNone(ready_frame(s,4,True))

    @patch.dict(os.environ,ON)
    async def test_interval_sets_pace_and_limit(self):
        import rolling
        async def run(interval):
            starts,most=[],0
            s=SimpleNamespace(stop=None,detail=None,frames=[],history=[],finished=0,held=False,held_keys={},log=lambda *a,**k:None)
            s.changed=asyncio.Event()
            running=0
            async def one(step,frame):
                nonlocal running,most
                running+=1
                most=max(most,running)
                starts.append(time.monotonic())
                try:await asyncio.sleep(10)
                finally:running-=1
            async def capture():
                n=0
                while True:
                    n+=1
                    s.frames=[SimpleNamespace(n=n,finished=0)]
                    s.changed.set()
                    s.changed=asyncio.Event()
                    await asyncio.sleep(.005)
            camera=asyncio.create_task(capture())
            with patch.dict(os.environ,SKYDIVE_REQUEST_INTERVAL_MS=interval):
                task=asyncio.create_task(rolling.overlapping_requests(s,one))
                await asyncio.sleep(.4)
                if task.done():await task
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            camera.cancel()
            return starts,most
        starts,most=await run('50')
        self.assertEqual(most,4)
        self.assertTrue(all(b-a>=.045 for a,b in zip(starts,starts[1:])))
        self.assertEqual((await run('700'))[1],1)
        with self.assertRaises(ValueError):await run('0')

    @patch.dict(os.environ,SKYDIVE_APPEND_HISTORY='1',SKYDIVE_REQUEST_OVERLAP='1',
                SKYDIVE_ACCUMULATE_IMAGES='latest',SKYDIVE_DELTA_HISTORY='0',SKYDIVE_HISTORY_MAX='2')
    async def test_history_max_keeps_the_newest(self):
        chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
        for i in range(1,5):
            body=chat.prepare(i,self.begin())
            turns=[json.loads(m['content'][0]['text'])['observation_turn'] for m in body['messages'][1:] if m['role']=='user']
            self.assertEqual(turns,list(range(max(1,i-1),i+1)))


for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(NoWait,name,None)

if __name__=='__main__':unittest.main()
