import json,unittest,httpx
from screen_reader import read,request,FIELDS,PROMPT

class ReaderTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_pixels(self):
        facts={k:'unknown' for k in FIELDS}
        def handler(req):
            payload=json.loads(req.content)
            self.assertNotIn('session_id',payload)
            self.assertNotIn('tools',payload)
            self.assertEqual(payload['messages'],[dict(role='system',content=PROMPT),
                dict(role='user',content=[dict(type='image_url',image_url=dict(url='data:image/jpeg;base64,AAA='))])])
            return httpx.Response(200,json=dict(choices=[dict(message=dict(content=json.dumps(facts)))]))
        async with httpx.AsyncClient(base_url='https://test.invalid/',transport=httpx.MockTransport(handler)) as http:
            for n in [1,2]:
                self.assertEqual(await read(http,'AAA=',lambda *a,**kw:None,n),dict(frame=n,facts=facts))
    async def test_no_action_channel(self):
        async with httpx.AsyncClient(base_url='https://test.invalid/',transport=httpx.MockTransport(
            lambda req:httpx.Response(200,json=dict(choices=[dict(message=dict(content='{"action":"click"}'))])))) as http:
            with self.assertRaises(ValueError):await read(http,'AAA=',lambda *a,**kw:None,1)

    async def test_independent_progress(self):
        import asyncio,tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from screen_reader import IndependentReader
        reader=IndependentReader()
        starts=asyncio.Queue()
        release=asyncio.Event()
        def frame(n):return SimpleNamespace(n=n,at=float(n),pic='AAA=')
        async def fresh(after):return frame(int(after)+1)
        async def blocked(http,pic,log,n):
            await starts.put(n)
            await release.wait()
            release.clear()
            return dict(frame=n,facts={})
        state={}
        with tempfile.TemporaryDirectory() as d,patch('screen_reader.read',blocked):
            s=SimpleNamespace(out=Path(d),fresh=fresh,log=lambda *a,**kw:None)
            task=asyncio.create_task(reader.run(s,None))
            try:
                for n in (1,2,3):
                    self.assertEqual(await asyncio.wait_for(starts.get(),2),n)
                    if n==1:
                        reader.attach(state,frame(1),1,s.log)
                        self.assertNotIn('screen_reading',state)
                    if n<3:release.set()
                reader.attach(state,frame(5),2,s.log)
                self.assertEqual(state['screen_reading'],dict(frame=2,facts={},age_ms=3000,frame_gap=3))
                reader.attach(state,frame(1),3,s.log)
                self.assertNotIn('screen_reading',state)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
