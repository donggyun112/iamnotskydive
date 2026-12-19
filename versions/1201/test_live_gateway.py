import asyncio as aio, tempfile, json,unittest,os
from pathlib import Path
from unittest.mock import patch
from live_gateway import Gateway
from conversation import encode,fingerprint
from verify_codec import messages
from history_codec import pack
from integrated_stream import format_stream

class Replay(unittest.TestCase):
    @unittest.skipUnless(Path('paint-fast-1092/conversation.json').exists(),'requires run 1092')
    @patch.dict(os.environ,QWEN_REASONING='1')
    def test_history(self):
        d=Path('paint-fast-1092')
        data=json.loads((d/'conversation.json').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            g=Gateway(Path(tmp),None)
            self.addCleanup(g.log.close)
            from frame_stream import unpack
            from temporal import decode
            from frame_stream import patch as delta
            prev=None;inputs=None
            for step,t in enumerate(data['turns'],1):
                state=json.loads((d/f'plan-{step}.json').read_text())
                n=state['latest_frame']
                after=state['interval']['after']
                state['changes']=state['interval']=None
                g.images[n]=(d/f'frame-{n}.jpg').read_bytes()
                for row,im in unpack(t['user']['content']):
                    inputs=row.get("input",inputs)
                    info=dict(row,input=inputs,reset=row.get('reset',False))
                    g.timeline.events.append((info,delta(prev,im)))
                    prev=im.copy()
                body=dict(model=data['config']['model'],provider=dict(order=['DeepInfra'],allow_fallbacks=False),
                   session_id=data['session_id'],messages=pack(messages(data,step)),temperature=.3,
                   reasoning={'enabled':True},response_format=format_stream(state.get('gesture_review'),True,not state.get('criterion_names') or bool(state.get('completion_review') or state.get('verify_latest'))),
                   stream=True,stream_options={'include_usage':True})
                req=dict(state=state,after=after,step=step,digest=fingerprint(body),replies=[i['assistant']['content'] for i in data['turns'][:step-1]],session=data['session_id'],system=data['config']['system'],group=1)
                _,g.users[step]=g.build(req)

class Feed(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_repeat(self):
        import cv2, numpy as np
        from unittest.mock import AsyncMock,Mock
        from live_gateway import line
        with tempfile.TemporaryDirectory() as tmp:
            g=Gateway(Path(tmp),None)
            self.addCleanup(g.log.close)
            r=aio.StreamReader()
            w=Mock(drain=AsyncMock())
            def push(n,data=b''):
                r.feed_data(line(dict(n=n,size=len(data),ms=n*20,inputs=None,after=None))+data)
            push(1)
            with self.assertRaisesRegex(ValueError,'no base frame'):
                await g.frames(r,w)
            push(2)
            with self.assertRaisesRegex(ValueError,'frame gap'):
                await g.frames(r,w)
            jpg=cv2.imencode('.jpg',np.zeros((32,32,3),np.uint8))[1].tobytes()
            push(1,jpg)
            push(2)
            r.feed_eof()
            await g.frames(r,w)
            self.assertEqual(g.images,{1:jpg,2:jpg})
            self.assertEqual(g.received,2)
            w.write.assert_called_once_with(line(dict(through=2)))
