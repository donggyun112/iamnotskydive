import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from scheduling import Replan
from watch import Session
from wire import Decoder, committed

class Ordering(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s=Session(None,Path(folder.name),'generic',None)
        self.addCleanup(self.s.logfile.close)
        self.s.stop=None
        self.s.count=0
        self.a=dict(action='drag',x=200,y=200,toX=300,toY=300)

    def snapshot(self,n):
        self.s.count=0
        self.s.snapshot(n,{},SimpleNamespace(n=n,finished=self.s.finished,pic=''))

    async def test_ack_after_frame_does_not_authorize_duplicate(self):
        self.s.accept(1,self.a)
        self.snapshot(2)
        self.s.finished=1
        with self.assertRaises(Replan):
            self.s.accept(2,dict(self.a,intent='changed description'))
        self.assertEqual(self.s.queue.qsize(),1)
        self.snapshot(3)
        self.s.accept(3,self.a)
        self.assertEqual(self.s.queue.qsize(),2)

    async def test_next_action_runs_without_wait_for_previous_receipt(self):
        self.s.accept(1,self.a)
        self.snapshot(2)
        self.s.accept(2,dict(self.a,x=900))
        self.assertEqual(self.s.queue.qsize(),2)
        self.assertEqual(self.s.finished,0)

    async def test_no_double_release_or_premature_stop(self):
        self.s.accept(1,self.a)
        self.snapshot(2)
        self.s.held=True
        for op in ('up','done','blocked'):
            with self.assertRaises(Replan):self.s.accept(2,dict(action=op))
        self.assertIsNone(self.s.stop)

    async def test_recorded_overflow(self):
        raw=json.loads(Path(__file__).with_name('recorded.json').read_text())['assistant']['content']
        self.assertEqual(len(raw.splitlines()),8)
        accepted=[]
        for a in Decoder().feed(raw):
            self.s.accept(1,a)
            accepted.append(a)
        result=committed(accepted)
        self.assertEqual(len(result.splitlines()),8)
        self.assertEqual([json.loads(l) for l in result.splitlines()],[r['action'] for r in self.s.history])

    async def test_spaces_in_keys(self):
        self.assertEqual(list(Decoder().feed('{" action":"type","value":"  keep "}')),[dict(action='type',value='  keep ')])
        with self.assertRaises(ValueError):list(Decoder().feed('{" action":"up","action":"down"}'))

    async def test_no_synthetic_assistant_turn(self):
        from conversation import Conversation
        c=Conversation(self.s.out,'system','generic',None)
        self.snapshot(1)
        state=dict(goal='generic',asset=None,history=[],latest_frame=1)
        payload=c.prepare(1,state)
        c.finish(1,state,payload,dict(choices=[dict(message=dict(content=committed([])))]),0,1)
        self.assertEqual([r['role'] for r in c.prepare(2,state)['messages']],['system','user'])

    async def test_no_session_or_queue_cutoff(self):
        from conversation import Conversation
        c=Conversation(self.s.out,'system','generic',None)
        for n in range(1,42):
            self.s.finished=n-1
            self.snapshot(n)
            self.s.accept(n,dict(self.a,x=n))
            state=dict(goal='generic',asset=None,history=[],latest_frame=n)
            payload=c.prepare(n,state)
            c.finish(n,state,payload,dict(choices=[dict(message=dict(content=committed([self.a])))]),0,1)
        self.assertEqual(self.s.input_count,41)
        self.assertEqual(self.s.queue.qsize(),41)
        self.assertEqual(len(c.data['turns']),41)

    async def test_explicit_wait_only_pauses_next_decision(self):
        self.s.accept(1,self.a)
        self.assertEqual(self.s.wait_for,0)
        self.s.accept(1,dict(action='wait',ms=100))
        self.assertEqual(self.s.wait_for,2)
        self.s.accept(1,dict(self.a,x=801))
        self.assertEqual(self.s.wait_for,2)
        self.assertEqual(self.s.queue.qsize(),3)
