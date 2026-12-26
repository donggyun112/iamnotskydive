import asyncio,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import httpx
from integrated_stream import Stream,format_stream,compact_contract
from watch import Session
from scheduling import Replan
from wire import post

class CompactTests(unittest.IsolatedAsyncioTestCase):
    def test_plan_limit_does_not_limit_commands(self):
        from unittest.mock import patch
        with patch.dict('os.environ',ROLLING_TRIAL='1'):
            props=format_stream(compact=True)['json_schema']['schema']['properties']
        self.assertEqual(props['observation']['properties']['future']['maxItems'],12)
        ongoing=props['decision']['anyOf'][-1]['properties']
        self.assertNotIn('maxItems',ongoing['commands'])

    def test_no_delay_and_empty_observation(self):
        schema=format_stream(compact=True,full=False)['json_schema']['schema']['properties']
        completed,blocked,ongoing=schema['decision']['anyOf']
        for branch in (completed,blocked):
            self.assertEqual(list(branch['properties']),['status'])
            self.assertFalse(branch['additionalProperties'])
        schema=ongoing['properties']
        self.assertEqual(schema['commands']['minItems'],0)
        self.assertFalse(any('wait' in x['properties']['action']['enum'] for x in schema['commands']['items']['anyOf']))
        self.assertNotIn('wait(ms)',compact_contract())
        data=json.dumps(dict(observation=dict(action='observe',visible='input pending',criteria=[]),decision=dict(status="ongoing",commands=[])))
        stream=Stream(allow_empty=True)
        rows=[item for c in data for item in stream.feed(c)]
        stream.finish()
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['action'],'observe')

    async def test_no_false_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'goal',None)
            self.addCleanup(s.logfile.close)
            s.compact_progress=True
            s.count=0;s.stop=None;s.source=2
            s.criteria=['check']
            obs=dict(action='observe',visible='unchanged',criteria=[])
            s.observe_goal(2,obs)
            for cmd in ['wait','done']:
                with self.assertRaises(Replan):s.accept(2,dict(action=cmd))
            self.assertTrue(s.queue.empty())
            self.assertEqual(s.criteria,['check'])
            self.assertIsNone(s.stop)
            s.decision=None
            obs['criteria']=[dict(name='check',state='met',evidence='visible')]
            s.observe_goal(3,obs)
            s.accept(3,dict(action='done'))
            self.assertEqual(s.stop,'done')

    async def test_whitespace_preserves_completed_input(self):
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            chunks=[json.dumps(dict(action='click',x=3,y=7))]+['\n'*5]*20+[json.dumps(dict(action='click',x=8,y=9))]
            return httpx.Response(200,text=''.join('data: '+json.dumps({'choices':[{'delta':{'content':d}}]})+'\n\n' for d in chunks))
        s=SimpleNamespace(log=Mock(),accept=Mock(),compact_progress=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            ch=SimpleNamespace(http=client,s=s,attempt=1,chat=SimpleNamespace(direct=True))
            obj,_,_=await post(ch,'https://example.invalid/test',{'messages':[{'role':'user','content':'test'}]},1)
        s.accept.assert_called_once()
        self.assertEqual(json.loads(obj['choices'][0]['message']['content'])['x'],3)
        s.log.assert_any_call('whitespace_recovery',step=1,attempt=1,newlines=64,separators=64,accepted=1)

    def test_mixed_tabs_and_spaces_and_quoted_data(self):
        from wire import SeparatorGuard
        guard=SeparatorGuard()
        for ch in json.dumps({'value':'a"'+(' '*1000)+'b'}):
            self.assertFalse(guard.feed(ch))
        self.assertFalse(guard.feed(' '+('\t\t    '*42)))
        self.assertTrue(guard.feed('   '))

    async def test_repeated_rejected_command_recovers_without_replay(self):
        from scheduling import Replan
        from unittest.mock import patch
        import os
        cmd=json.dumps(dict(action='click',intent='selected',x=100,y=10))
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            return httpx.Response(200,text=''.join('data: '+json.dumps({'choices':[{'delta':{'content':cmd}}]})+'\n\n' for _ in range(30)))
        s=SimpleNamespace(log=Mock(),accept=Mock(side_effect=Replan('already pending')),compact_progress=True)
        with patch.dict(os.environ,DRAIN_REPLAN='1'):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                ch=SimpleNamespace(http=client,s=s,attempt=1,chat=SimpleNamespace(direct=True))
                obj,_,_=await post(ch,'https://example.invalid/test',{'messages':[{'role':'user','content':'test'}]},1)
        s.accept.assert_called_once()
        self.assertEqual(obj['choices'][0]['message']['content'],'')
        s.log.assert_any_call('repeat_recovery',step=1,attempt=1,repeats=4,accepted=0,draining=True)

class DecisionTests(unittest.TestCase):
    def response(self,status,state='met',**fields):
        obs=dict(action='observe',visible='result',criteria=[dict(name='target',state=state,evidence='result')])
        return json.dumps(dict(observation=obs,decision=dict(status=status,**fields)))

    def test_terminal_never_supplies_keyboard_input(self):
        key=dict(action='key',value='Escape',intent='Done')
        for status in ['completed','blocked','ongoing']:
            stream=Stream(allow_empty=True)
            emitted=[]
            with self.assertRaises(ValueError):
                for c in self.response(status,commands=[key]):
                    emitted.extend(stream.feed(c))
                stream.finish()
            self.assertEqual([r['action'] for r in emitted],['observe'])

    def test_terminal_requires_full_envelope(self):
        for status,action in [('completed','done'),('blocked','blocked')]:
            stream=Stream(allow_empty=True)
            raw=self.response(status)
            self.assertEqual([r['action'] for r in stream.feed(raw[:-1])],['observe'])
            with self.assertRaises(ValueError):stream.finish()
            self.assertEqual(list(stream.feed(raw[-1])),[])
            stream.finish()
            self.assertEqual(stream.terminal['action'],action)
        with self.assertRaises(ValueError):
            list(Stream(allow_empty=True).feed(self.response('completed','partial')))

    def test_key_schema_matches_executor(self):
        from mouse import KEYS,key_name
        node=format_stream(compact=True)['json_schema']['schema']
        variants=node['properties']['decision']['anyOf'][-1]['properties']['commands']['items']['anyOf']
        values=next(v['properties']['value']['enum'] for v in variants if v['properties']['action']['enum']==['key'])
        self.assertEqual(values,list(KEYS))
        self.assertEqual(key_name('escape'),'Escape')
        self.assertEqual(key_name('Ctrl+Shift+Z'),'Control+Shift+z')
        with self.assertRaises(ValueError):key_name('z')
