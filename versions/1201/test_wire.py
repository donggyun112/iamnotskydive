import unittest,json
from wire import Decoder
class Wire(unittest.TestCase):
 def test_split(self):
    commands=[dict(action='type',value='} 한글 " {'),dict(action='click',x=10,y=100)]
    data='\n'.join(json.dumps(c,ensure_ascii=False) for c in commands)
    for i in range(len(data)+1):
        d=Decoder()
        self.assertEqual(list(d.feed(data[:i]))+list(d.feed(data[i:])),commands)
        d.finish()
 def test_partial(self):
    d=Decoder()
    self.assertEqual(list(d.feed('{"action":"down"}\n{"action":"cl')),[{'action':'down'}])
    with self.assertRaises(ValueError):d.finish()
 def test_prose(self):
    with self.assertRaises(ValueError):list(Decoder().feed('text {"action":"click"}'))
 def test_paired_decision(self):
    obs=dict(action='observe',visible='text',criteria=[])
    cmd=dict(action='click',x=135,y=290)
    data=json.dumps(dict(observation=obs,command=cmd))
    for i in range(len(data)+1):
        d=Decoder()
        self.assertEqual(list(d.feed(data[:i]))+list(d.feed(data[i:])),[obs,cmd])
        d.finish()
    with self.assertRaises(ValueError):
        list(Decoder().feed(json.dumps(dict(observation=cmd,command=cmd))))

class DrainStream(unittest.IsolatedAsyncioTestCase):
    async def test_replan_reads_final_usage_without_running_remaining_commands(self):
        import os,httpx
        from types import SimpleNamespace
        from unittest.mock import Mock,patch
        from wire import post,Replan
        commands=[dict(action='click',x=x,y=12) for x in [10,20,30]]
        chunks=[dict(choices=[dict(delta=dict(content=json.dumps(c)))]) for c in commands]
        chunks.append(dict(usage=dict(completion_tokens=27)))
        body=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n'
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            return httpx.Response(200,text=body)
        state=SimpleNamespace(log=Mock(),accept=Mock(side_effect=[None,Replan('newer frame')]))
        with patch.dict(os.environ,DRAIN_REPLAN='1'):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                ch=SimpleNamespace(http=client,s=state,attempt=1,chat=SimpleNamespace(direct=True))
                obj,_,_=await post(ch,'https://example.invalid/test',dict(messages=[dict(role='user',content='test')]),1)
        self.assertEqual(state.accept.call_count,2)
        self.assertEqual(obj['usage']['completion_tokens'],27)
        self.assertEqual(json.loads(obj['choices'][0]['message']['content']),commands[0])
        state.log.assert_any_call('stream_end',step=1,complete=True)
