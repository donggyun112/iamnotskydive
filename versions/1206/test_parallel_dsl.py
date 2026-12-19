import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from parallel_dsl import Lines, command
from incremental import Buffer
from scheduling import Replan
from prerequisite import reason
from wire import post


class Commands(unittest.TestCase):
    def test_review_rejects_inflight_dsl_without_cancelling_queue(self):
        for signal in ('cycle_frame','mismatch_frame'):
            s=SimpleNamespace(history=[dict(status='queued')],log=Mock())
            buf=Buffer(s)
            view=SimpleNamespace(parallel_dsl=True,source=1)
            self.assertFalse(buf.needs_review())
            setattr(s,signal,2)
            self.assertTrue(buf.needs_review())
            with self.assertRaises(Replan):buf.submit(view,1,command('+ click 100,200'))
            buf.update(view,1,['stale plan'])
            self.assertEqual(buf.plan,[])
            self.assertEqual(s.history,[dict(status='queued')])
            self.assertFalse(buf.stale_dsl(SimpleNamespace(parallel_dsl=False)))

    def test_incremental_independence(self):
        parser=Lines()
        self.assertEqual(list(parser.feed('+ click 12,3')),[])
        first,=parser.feed('4\n+ drag 1,2 ')
        second,=parser.feed('3,4 beyond_path\nplan check position\n')
        parser.finish()
        self.assertEqual(first['y'],34)
        self.assertEqual(second['expected_effect'],'beyond_path')
        rows=[dict(action=first,status='queued',step=1)]
        self.assertIsNotNone(reason(rows,0,command('click 20,30')))
        self.assertIsNone(reason(rows,0,second))
        self.assertEqual(parser.plan,['check position'])

    def test_bad_lines(self):
        for line in ['click 1001,0','key BAD','drag 1,2 3,4 wrong','path linear 0,0',
                     'done','wait\nclick 1,2','done ok\nclick 1,2','click 1,2\ndone ok',
                     'click 1,2\n+ click 3,4','+ click 1,2\nclick 3,4']:
            with self.subTest(line=line), self.assertRaises(ValueError):
                list(Lines().feed(line+'\n'))


class Transport(unittest.IsolatedAsyncioTestCase):
    async def run_stream(self,text,finish='stop'):
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            choices=[dict(delta=dict(content=text)),dict(delta={},finish_reason=finish)]
            data=''.join('data: '+json.dumps(dict(choices=[c]))+'\n\n' for c in choices)
            return httpx.Response(200,text=data+'data: [DONE]\n\n')
        s=SimpleNamespace(compact_progress=True,parallel_dsl=True,log=Mock(),accept=Mock(),observe_goal=Mock(),
                          goal='test',decision=None)
        with patch.dict('os.environ',PARALLEL_DSL='1',DRAIN_REPLAN='1'):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                channel=SimpleNamespace(s=s,http=client,attempt=1,chat=SimpleNamespace(integrated=True))
                await post(channel,'https://example.invalid/test',dict(messages=[]),1)
        return s

    async def test_flush_only_complete_lines(self):
        s=await self.run_stream('+ click 20,40\n+ click 50,60')
        self.assertEqual(s.accept.call_count,2)
        s=await self.run_stream('+ click 20,40\n+ click 50,6','length')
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
