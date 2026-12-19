OBS='{"action":"observe","visible":"test","criteria":[{"name":"target","state":"missing","evidence":"absent"}]}\n'
import asyncio as aio,json,unittest,time,tempfile,base64
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import httpx
from watch import Session,SYS
from steering import Channel
import cv2,numpy as np

def frame(i):
    jpg=cv2.imencode('.jpg',np.full((180,320,3),i*110,np.uint8))[1]
    return SimpleNamespace(n=i,pic=base64.b64encode(jpg).decode(),obs={'held':i==2},at=time.monotonic())

class Interrupt(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_after_ready(self):
        calls=[];pressed=aio.Event();replacement=aio.Event()
        class Mouse:
            async def move(self,*xy):self.xy=xy
            async def down(self):
                calls.append(('down',self.xy))
                pressed.set()
            async def up(self):calls.append(('up',self.xy))
        with tempfile.TemporaryDirectory() as d:
            s=Session(SimpleNamespace(mouse=Mouse()),Path(d),'task',None)
            s.steering=True
            s.stop=None;s.count=0
            def publish(i):
                f=frame(i)
                s.timeline.publish(s.timeline.append(i,33*i,base64.b64decode(f.pic)))
                s.frames.append(f)
            publish(1)
            state=dict(goal='task',asset=None,latest_frame=1,history=[],latest=s.frames[0].obs)
            s.snapshot(1,state,s.frames[0])
            captured=[]
            class Stream(httpx.AsyncByteStream):
                async def __aiter__(self):
                    def emit(x):
                        return ('data: '+json.dumps(dict(choices=[dict(delta=dict(content=x))]))+'\n\n').encode()
                    if len(captured)==1:
                        yield emit(OBS+'{"action":"drag","x":500,"y":500,"toX":930,"toY":100}\n{"action":"cli')
                        await pressed.wait()
                        publish(2)
                        s.changed.set();s.changed=aio.Event()
                        await aio.sleep(3)
                        yield emit('ck","x":200,"y":300}')
                    else:
                        replacement.set()
                        yield emit(OBS+'{"action":"wait","ms":100}')
                    yield b'data: [DONE]\n\n'
            async def handler(req):
                captured.append(json.loads(req.content))
                await req.extensions['trace']('http11.send_request_body.complete',{})
                return httpx.Response(200,stream=Stream())
            with patch('steering.api_key',return_value='fake'):
                ch=Channel(s,SYS)
            await ch.close()
            ch.http=httpx.AsyncClient(transport=httpx.MockTransport(handler),base_url='https://example.invalid/')
            worker=aio.create_task(s.execute())
            try:
                await aio.wait_for(ch.turn(1,state),2)
                self.assertTrue(replacement.is_set() and s.held)
                await aio.wait_for(s.queue.join(),3)
                self.assertEqual(calls,[('down',(640,425)),('up',(1190,85))])
                self.assertEqual(len(captured),2)
                self.assertEqual(captured[0]['session_id'],captured[1]['session_id'])
                data=json.loads(captured[1]['messages'][-1]['content'][0]['text'])
                self.assertEqual(data['latest_frame'],2)
                self.assertEqual([e['frame'] for e in data['changes']],[2])
                images=[c['image_url']['url'] for c in captured[1]['messages'][-1]['content'] if c['type']=='image_url']
                self.assertEqual(len(images),2)
                self.assertEqual(base64.b64decode(images[0].split(',')[1]),(Path(d)/'changes-2.png').read_bytes())
                self.assertTrue(images[1].endswith(s.frames[-1].pic))
                self.assertEqual(data['execution_updates'][0]['status'],'in flight')
                self.assertEqual([r['action']['action'] for r in s.history],['drag','wait'])
            finally:
                worker.cancel();await aio.gather(worker,return_exceptions=True)
                await ch.close();s.logfile.close()
