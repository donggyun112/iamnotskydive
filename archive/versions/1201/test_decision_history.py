import asyncio, json, tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch
import httpx
from watch import async_playwright, run, send
from integrated_stream import decision_messages

class HistoryTest(unittest.IsolatedAsyncioTestCase):
    def test_review_survives_image_checkpoint(self):
        obs=dict(action='observe',visible='outline',criteria=[],
                 gesture_review=dict(step=1,outcome='achieved',evidence='visible'))
        turn=dict(user=dict(role='user',content=['image']),metrics=dict(frame=12),
                  assistant=dict(content=json.dumps(obs)))
        empty=dict(assistant=dict(content=''))
        messages=list(decision_messages([turn,empty],1))
        self.assertEqual([r['role'] for r in messages],['user','assistant'])
        self.assertEqual(json.loads(messages[0]['content']),dict(step=1,latest_frame=12))
        self.assertEqual(json.loads(messages[1]['content']),dict(observation=obs,commands=[]))

    async def test_chrome_releases_before_next_command_arrives(self):
        await self.run_stream('0')

    async def test_frame_history_stream(self):
        await self.run_stream('1')

    async def test_full_replay(self):
        await self.run_stream('full')

    async def test_compressed_stream(self):
        await self.run_stream('packed')

    async def test_result_preserves_queued_inputs(self):
        await self.run_stream('packed',True)

    async def run_stream(self,mode,steer=False):
        calls=[]
        restarted=asyncio.Event()
        async def send_separately(session,action,record,ready):
            # Both clicks can fit in one frame. This test requires two distinct observations.
            if record['step']==2:await restarted.wait()
            await send(session,action,record,ready)
        def delta(fragment):
            return ('data: '+json.dumps(dict(choices=[dict(delta=dict(content=fragment))]))+'\n\n').encode()
        def observation(state):
            return dict(action='observe',visible='test',criteria=[dict(name='target',state=state,evidence='test')])
        def click(x):return dict(action='click',intent='test',x=x,y=500)
        page=None
        def setup(s):
            nonlocal page
            page=s.p
        class Paused(httpx.AsyncByteStream):
            async def __aiter__(self):
                if steer and len(calls)>1:
                    await asyncio.Event().wait()
                    return
                first='{"observation":'+json.dumps(observation('missing'))+',"decision":{"status":"ongoing","commands":['+json.dumps(click(500))
                yield delta(first[:-1])
                await asyncio.sleep(.1)
                assert not await page.evaluate("window.__audit.some(e=>e.kind==='mousedown')")
                if steer:
                    if len(calls)==1:
                        yield delta(first[-1:]+','+json.dumps(click(520))+',')
                    await asyncio.Event().wait()
                    return
                yield delta(first[-1:])
                # The rest of the stream cannot arrive until Chrome confirms the first gesture.
                await asyncio.wait_for(page.evaluate("""() => window.__audit.some(e=>e.kind==='mouseup') ||
                    new Promise(resolve=>document.addEventListener('mouseup',()=>resolve(true),{once:true,capture:true}))"""),5)
                yield delta(','+json.dumps(click(520))+']}}')
                yield b'data: [DONE]\n\n'
        async def handler(req):
            if not json.loads(req.content).get('stream'):
                return httpx.Response(200,json=dict(choices=[dict(message=dict(content='observed'))]))
            calls.append(json.loads(req.content))
            if len(calls)==2:restarted.set()
            await req.extensions['trace']('http11.send_request_body.complete',{})
            if len(calls)==1 or (steer and len(calls)==2):return httpx.Response(200,stream=Paused())
            data=dict(observation=observation('met'),decision=dict(status='completed'))
            return httpx.Response(200,content=delta(json.dumps(data))+b'data: [DONE]\n\n')
        client=httpx.AsyncClient
        def mock_client(**kw):return client(transport=httpx.MockTransport(handler),**kw)
        with tempfile.TemporaryDirectory(dir='.') as folder:
            old=Path.cwd()
            (Path(folder)/'apps').symlink_to(old/'apps')
            try:
                os.chdir(folder)
                with patch.dict(os.environ,INTEGRATED='1',FACT_HISTORY='1' if mode in ('full','packed') else mode,FULL_HISTORY='1' if mode in ('full','packed') else '0',ALL_FRAMES='1' if mode=='packed' else '0',COMPACT_PROGRESS='1',DECISION_HISTORY='1',LOOKAHEAD='0',
                                STEERING='result' if steer else '0',REACTIVE='0',SHOW='0',SHOW_TRAIL='0',UNIT_VIEW='1'),patch(
                                'steering.api_key',return_value='fake'),patch('steering.httpx.AsyncClient',mock_client),patch(
                                'watch.send',send_separately if steer else send):
                    async with async_playwright() as pw:
                        await asyncio.wait_for(run(pw,'delayed-fast-1',setup),15)
                trace=list(map(json.loads,Path('delayed-fast-1/trace.jsonl').read_text().splitlines()))
                self.assertEqual(next(r['status'] for r in trace if r['event']=='end'),'done',trace[-9:])
                messages=calls[1]['messages']
                if steer:
                    self.assertEqual(len(calls),3)
                    self.assertEqual([r['command'] for r in trace if r['event']=='result_interrupt'],[1,2])
                    self.assertFalse(any(r['event']=='superseded' for r in trace))
                    self.assertEqual([r['x'] for r in json.loads(Path('delayed-fast-1/audit.json').read_text()) if r['kind']=='mouseup'],[500,520])
                    from history_codec import expand
                    self.assertEqual([next(expand(c['messages']))[0]['receipts_before_capture'] for c in calls],[0,1,2])
                    from frame_check import verify
                    verify(Path('delayed-fast-1'))
                    return
                if mode=='packed':
                    from history_codec import expand
                    from frame_check import verify
                    from history_audit import check
                    folder=Path('delayed-fast-1')
                    self.assertEqual(json.loads(messages[2]['content'])['decision']['commands'],[click(500),click(520)])
                    meta=list(expand(messages))[-1][0]
                    self.assertEqual(meta['execution_history'][0]['action']['intent'],'test')
                    check(folder)
                    verify(folder)
                elif mode=='full':
                    self.assertEqual(messages[:2],calls[0]['messages'])
                    self.assertEqual(json.loads(messages[2]['content'])['decision']['commands'],[click(500),click(520)])
                    meta=json.loads(messages[-1]['content'][0]['text'])
                    self.assertEqual(meta['execution_history'][0]['action']['intent'],'test')
                elif mode=='1':
                    self.assertEqual([m['role'] for m in messages],['system','user','user'])
                    self.assertNotIn('running',messages[1]['content'][0]['text'])
                    self.assertTrue(any(c['type']=='image_url' for c in messages[1]['content']))
                    meta=json.loads(messages[-1]['content'][0]['text'])
                    self.assertEqual([r['action']['x'] for r in meta['execution_history']],[500,520])
                    self.assertNotIn('intent',meta['execution_history'][0]['action'])
                    self.assertEqual(meta['executor_now']['finished'],2)
                    self.assertEqual(meta['goal'],json.loads(calls[0]['messages'][-1]['content'][0]['text'])['goal'])
                else:
                    self.assertEqual([m['role'] for m in messages],['system','user','assistant','user'])
                    self.assertEqual(json.loads(messages[2]['content'])['decision']['commands'],[click(500),click(520)])
                audit=json.loads(Path('delayed-fast-1/audit.json').read_text())
                self.assertEqual([r['x'] for r in audit if r['kind']=='mouseup'],[500,520])
            finally:os.chdir(old)
