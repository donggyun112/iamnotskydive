OBS='{"action":"observe","visible":"test","criteria":[{"name":"target","state":"missing","evidence":"absent"}]}\n'
import asyncio as aio
import json,unittest,os,tempfile,httpx
from pathlib import Path
from unittest.mock import patch
from watch import run,async_playwright

class Failure(unittest.IsolatedAsyncioTestCase):
    async def test_520_after_ready(self):
        requests=[]
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                drag=dict(action='drag',x=500,y=500,toX=930,toY=115)
                delta=OBS+json.dumps(drag)+'\n{"action":"cli'
                yield ('data: '+json.dumps(dict(choices=[dict(delta=dict(content=delta))]))+'\n\n').encode()
                await aio.sleep(4)
                raise AssertionError('stream not cancelled')
        async def handler(req):
            requests.append(json.loads(req.content))
            await req.extensions['trace']('http11.send_request_body.complete',{})
            if len(requests)==1:return httpx.Response(200,stream=Stream())
            if len(requests)==2:return httpx.Response(520)
            if len(requests)<6:
                text='data: '+json.dumps(dict(choices=[dict(delta=dict(content='wrong format'))]))+'\n\ndata: [DONE]\n\n'
            else:
                delta=OBS.replace('missing','met')+'{"action":"done"}'
                text='data: '+json.dumps(dict(choices=[dict(delta=dict(content=delta))]))+'\n\ndata: [DONE]\n\n'
            return httpx.Response(200,text=text)
        client=httpx.AsyncClient
        def mock_client(**kw):
            return client(transport=httpx.MockTransport(handler),**kw)
        with tempfile.TemporaryDirectory(dir='.') as folder:
            old=Path.cwd()
            (Path(folder)/'apps').symlink_to(old/'apps')
            try:
                os.chdir(folder)
                with patch('steering.api_key',return_value='fake'),patch('steering.httpx.AsyncClient',mock_client):
                    async with async_playwright() as pw:await run(pw,'delayed-fast-1',lambda s:setattr(s,'steering',True))
                d=Path('delayed-fast-1')
                events=[json.loads(x) for x in (d/'trace.jsonl').read_text().splitlines()]
                self.assertEqual([e['event'] for e in events if e['event'] in ('pressed','cancel','restart','released','end')],['pressed','cancel','restart','released','end'])
                self.assertEqual([e['http'] for e in events if e['event']=='transport_retry'],[520])
                self.assertEqual(sum(e['event']=='format_error' for e in events),3)
                self.assertEqual(next(e for e in events if e['event']=='end')['status'],'done')
                self.assertEqual(len({r['session_id'] for r in requests}),1)
                actual=[(x['kind'],x['x'],x['y']) for x in json.loads((d/'audit.json').read_text()) if x['kind'] in ('mousedown','mouseup')]
                self.assertEqual(actual,[('mousedown',640,425),('mouseup',1190,98)])
            finally:os.chdir(old)
