import asyncio
import json
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from parallel_dsl import CONTRACT, Lines, command
from integrated_stream import compact_contract
from incremental import Buffer
from rolling import result_frame
from scheduling import Replan
from wire import post
from watch import Session


class Commands(unittest.TestCase):
    def test_recent_results_keep_pending_and_local_history(self):
        from freefall_input import current
        rows=[dict(step=i) for i in range(16)]
        journal=[dict(event='effect_mismatch',step=i) for i in (1,8)]
        state=dict(history=rows,receipts_before_capture=14,journal=journal,journal_seq=2)
        view=current(dict(state,parallel_dsl=True))
        self.assertEqual(view['history'],rows[2:])
        self.assertEqual(view['recent_effect_mismatches'],journal[1:])
        self.assertNotIn('journal',view)
        self.assertNotIn('journal_seq',view)
        self.assertEqual(current(state)['history'],rows)
        self.assertEqual(len(rows),16)

    def test_session_contract(self):
        with patch.dict('os.environ',PARALLEL_DSL='1'):
            self.assertEqual(compact_contract(),CONTRACT)
        with patch.dict('os.environ',PARALLEL_DSL='0'):
            self.assertNotEqual(compact_contract(),CONTRACT)

    def test_review_rejects_inflight_dsl_without_cancelling_queue(self):
        for signal in ('cycle_frame','mismatch_frame'):
            s=SimpleNamespace(history=[dict(status='queued')],log=Mock())
            buf=Buffer(s)
            view=SimpleNamespace(parallel_dsl=True,source=1)
            self.assertFalse(buf.stale_dsl(view))
            setattr(s,signal,2)
            self.assertTrue(buf.stale_dsl(view))
            with self.assertRaises(Replan):buf.submit(view,1,dict(action='done'))
            if signal=='mismatch_frame':
                with self.assertRaises(Replan):buf.submit(view,1,command('move100,200'))
            buf.update(view,1,['stale plan'])
            self.assertEqual(buf.plan,[])
            self.assertEqual(s.history,[dict(status='queued')])
            self.assertFalse(buf.stale_dsl(SimpleNamespace(parallel_dsl=False)))
            view.source=2
            self.assertFalse(buf.stale_dsl(view))
            s.stop=False
            view.prior,view.count=1,0
            buf.update(view,2,['fresh plan'])
            self.assertEqual(buf.plan,['fresh plan'])

    def test_rejected_click_does_not_discard_parallel_path(self):
        s=SimpleNamespace(history=[],cycle_frame=1034,log=Mock(),stop=None,accept=Mock())
        buf=Buffer(s)
        buf.last=75
        v=SimpleNamespace(parallel_dsl=True,source=1030,source_view=None,boundary=0,prior=0,
                          count=0,decision=None,criteria=[],intent_source=None,request_attempt=76,detail=None)
        path=command('path linear 250,350 500,200 750,350 250,350')
        buf.submit(v,76,path)
        s.accept.assert_called_once_with(76,path)

    def test_incremental_pointer(self):
        parser=Lines()
        self.assertEqual(list(parser.feed('move12,3')),[])
        first,=parser.feed('4\ncli')
        rest=list(parser.feed('ck\nmove1,2\ndrag\nmove3,4\nmove5,6\nrelease\nplan check position\n'))
        parser.finish()
        self.assertEqual(first['y'],34)
        self.assertEqual(rest[0],dict(action='click',x=12,y=34))
        self.assertEqual([a['action'] for a in rest],['click','move','down','move','move','up'])
        self.assertEqual(parser.plan,['check position'])

    def test_no_interleaving_and_interrupted_release(self):
        s=SimpleNamespace(history=[],stop=None,log=Mock(),proposals=Mock(),finished=0)
        s.enqueue=lambda act:s.history.append(dict(action=act,status='queued'))
        def accept(i,act):
            s.enqueue(act)
            s.count+=1
        s.accept=accept
        buf=Buffer(s)
        v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                          count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
        parser=Lines()
        for act in parser.feed('move1,2\ndrag\nmove3,4\n'):buf.submit(v,1,act)
        with self.assertRaises(Replan):buf.submit(v,2,command('move9,9'))
        with self.assertRaises(ValueError):parser.finish()
        buf.finish(2)
        self.assertEqual(buf.owner,1)
        buf.finish(1)
        buf.finish(1)
        self.assertEqual([r['action']['action'] for r in s.history],['move','down','move','up'])
        self.assertIsNone(buf.owner)

    def test_bad_lines(self):
        for line in ('move300,750','move 300 750','moveX 300, Y 750'):
            self.assertEqual(command(line),dict(action='move',x=300,y=750))
        for line in ['click 1001,0','key BAD','drag 1,2 3,4 wrong','path linear 0,0',
                     'moveX 300, Y 1001','move 20 30 40','move 300,400 and click',
                     'done','wait\nclick 1,2','done ok\nclick 1,2','click 1,2\ndone ok',
                     'click 1,2\n+ click 3,4','+ click 1,2\nclick 3,4','click','drag','release',
                     'move1,2\ndrag\nclick','move1,2\ndrag\ndrag','move1,2\ndrag\nrelease']:
            with self.subTest(line=line), self.assertRaises(ValueError):
                list(Lines().feed(line+'\n'))


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_wait_for_capture_after_last_receipt(self):
        s=SimpleNamespace(history=[{},{}],finished=2,changed=asyncio.Event(),
                          frames=[SimpleNamespace(n=10,finished=1)])
        task=asyncio.create_task(result_frame(s,9))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.frames.append(SimpleNamespace(n=11,finished=2))
        s.changed.set()
        self.assertEqual((await asyncio.wait_for(task,1)).n,11)
        s.changed=asyncio.Event()
        task=asyncio.create_task(result_frame(s,11))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.frames.append(SimpleNamespace(n=12,finished=2))
        s.changed.set()
        self.assertEqual((await asyncio.wait_for(task,1)).n,12)

    async def test_stream_backlog_stops_between_gestures(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',INPUT_CAUSALITY='1'):
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.stop=None
            s.parallel_dsl=True
            s.reactive=s.visual_control=False
            v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                              count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
            buf=Buffer(s)
            with self.assertRaisesRegex(Replan,'queued gestures'):
                for act in Lines().feed('move10,20\ndrag\nmove30,40\nrelease\n'*50):
                    buf.submit(v,1,act)
            self.assertEqual(len(s.history),16)
            self.assertFalse(buf.pressed)
            self.assertEqual(s.history[-1]['action']['action'],'up')

    async def test_executor_releases_after_truncated_drag(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',INPUT_CAUSALITY='1'):
            mouse=AsyncMock()
            s=Session(SimpleNamespace(mouse=mouse),Path(tmp),'test',None)
            s.parallel_dsl=True
            s.fact_history=True
            s.stop=None
            s.screen=(1000,1000)
            s.cursor=(100,100)
            s.reactive=False
            s.visual_control=False
            v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                              count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
            buf=Buffer(s)
            worker=asyncio.create_task(s.execute())
            try:
                for act in Lines().feed('move100,100\nclick\nmove110,110\ndrag\nmove120,120\n'):
                    buf.submit(v,1,act)
                await asyncio.wait_for(s.queue.join(),2)
                self.assertTrue(s.held)
                buf.finish(1)
                await asyncio.wait_for(s.queue.join(),2)
                self.assertFalse(s.held)
                self.assertEqual(mouse.down.await_count,2)
                self.assertEqual(mouse.up.await_count,2)
                self.assertTrue(all(r['status']=='ACK' for r in s.history))
                self.assertTrue(all(0<=r['start_ms']<=r['receipt_ms'] for r in s.history))
            finally:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
                s.logfile.close()

    async def run_stream(self,text,finish='stop',error=None):
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            choices=[dict(delta=dict(content=text)),dict(delta={},finish_reason=finish)]
            data=''.join('data: '+json.dumps(dict(choices=[c]))+'\n\n' for c in choices)
            return httpx.Response(200,text=data+'data: [DONE]\n\n')
        s=SimpleNamespace(compact_progress=True,parallel_dsl=True,log=Mock(),accept=Mock(side_effect=error),observe_goal=Mock(),
                          goal='test',decision=None)
        with patch.dict('os.environ',PARALLEL_DSL='1',DRAIN_REPLAN='1'):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                channel=SimpleNamespace(s=s,http=client,attempt=1,chat=SimpleNamespace(integrated=True))
                await post(channel,'https://example.invalid/test',dict(messages=[]),1)
        return s

    async def test_rejected_sequence_stops_stream(self):
        s=await self.run_stream('move20,40\nclick\nmove30,50\ndrag\nmove90,90\nrelease',
                                error=[None,Replan('target changed')])
        self.assertEqual(s.accept.call_count,2)
        s.log.assert_any_call('dsl_interrupted',step=1,attempt=1,reason='target changed')

    async def test_flush_only_complete_lines(self):
        s=await self.run_stream('move20,40\nclick')
        self.assertEqual(s.accept.call_count,2)
        s=await self.run_stream('move20,40\nmove50,6','length')
        self.assertEqual(s.accept.call_count,1)
        self.assertIn('incomplete',s.protocol_error)

    async def test_terminal_and_wait(self):
        s=await self.run_stream('click 40,50\nplan: recheck')
        self.assertEqual(s.future,['recheck'])
        self.assertEqual(s.accept.call_count,1)
        s=await self.run_stream('wait')
        s.accept.assert_not_called()
        s=await self.run_stream('done all visible')
        s.observe_goal.assert_called_once()
        s.accept.assert_called_once_with(1,dict(action='done',intent='all visible'))
        s=await self.run_stream('done all visible\nclick 20,40')
        s.accept.assert_not_called()
