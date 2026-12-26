"""Controlled model stream with real Chrome input and screenshot assertions."""
import asyncio,base64,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import httpx
import numpy as np
from watch import run,async_playwright
from temporal import decode

class PendingIntent(unittest.IsolatedAsyncioTestCase):
    async def test_intent_only(self):
        await self.exercise(True)

    async def test_stale_coordinate(self):
        await self.exercise(False)

    async def exercise(self,explicit):
        async def setup(s):
            # This test needs a hidden Undo target. The bundled board exposes Undo directly.
            await s.p.evaluate("""() => {
                const line=document.querySelector('header button')
                const undo=document.querySelector('#undo')
                const menu=document.createElement('button')
                menu.textContent='Edit'
                menu.style='position:fixed;left:100px;top:0;width:100px;height:36px'
                line.style='position:fixed;left:0;top:145px'
                undo.style='position:fixed;left:100px;top:36px;width:100px;background:#333;color:white'
                undo.hidden=true
                menu.onclick=()=>{undo.hidden=!undo.hidden}
                document.body.append(menu)
            }""")
        def click(x,y,name):return dict(action='click',x=x,y=y,intent=name)
        turn=0
        def dark(img):return int((img[196:205,285:316,0]<100).sum())
        async def handler(req):
            nonlocal turn
            await req.extensions['trace']('http11.send_request_body.complete',{})
            content=json.loads(req.content)['messages'][-1]['content']
            meta=json.loads(content[0]['text'])
            photo=[x for x in content if x['type']=='image_url'][-1]
            img=decode(base64.b64decode(photo['image_url']['url'].split(',')[1]))
            turn+=1
            if turn==1:
                assert dark(img)==0
                actions=[click(15,166,'line'),dict(action='drag',intent='mark',x=280,y=200,toX=320,toY=200,expected_effect='along_path')]
            elif turn==2:
                assert dark(img)>20
                actions=[click(143,15,'open menu'),
                    dict(action='defer',intent='undo') if explicit else click(156,46,'undo')]
            elif turn==3:
                assert meta['pending_intent']['intent']=='undo'
                assert meta['receipts_before_capture']>=3
                assert meta['pending_intent']['after_frame']<meta['latest_frame']
                assert np.mean(img[40:70,100:200])<230
                actions=[click(172,45,'undo in visible menu')]
            else:
                assert 'pending_intent' not in meta
                assert dark(img)==0, 'mark still visible'
                actions=[]
            obs=dict(action='observe',visible='test',criteria=[dict(name='restore',state='met' if not actions else 'missing',evidence='screen')])
            decision=dict(status='ongoing',commands=actions) if actions else dict(status='completed')
            raw=json.dumps(dict(observation=obs,decision=decision))
            sse=json.dumps(dict(choices=[dict(delta=dict(content=raw))]))
            return httpx.Response(200,text='data: '+sse+'\n\ndata: [DONE]\n\n')
        client=httpx.AsyncClient
        def mock_client(**kw):return client(transport=httpx.MockTransport(handler),**kw)
        with tempfile.TemporaryDirectory(dir='.') as tmp:
            old=Path.cwd()
            (Path(tmp)/'apps').symlink_to(old/'apps')
            try:
                os.chdir(tmp)
                with patch.dict(os.environ,INTEGRATED='1',FACT_HISTORY='1',COMPACT_PROGRESS='1',
                        DECISION_HISTORY='1',LOOKAHEAD='0',DRAIN_REPLAN='1',STEERING='0',REACTIVE='1',
                        SHOW='0',SHOW_TRAIL='0',UNIT_VIEW='1',ALL_FRAMES='0'),patch(
                        'steering.api_key',return_value='fake'),patch('steering.httpx.AsyncClient',mock_client):
                    async with async_playwright() as pw:
                        await asyncio.wait_for(run(pw,'paint-fast-1',setup),20)
                trace=list(map(json.loads,Path('paint-fast-1/trace.jsonl').read_text().splitlines()))
                assert any(r['event']=='end' and r['status']=='done' for r in trace),str([r for r in trace if r['event']!='frame'][-6:])
                assert sum(r['event']=='intent_deferred' for r in trace)==1
                assert sum(r['event']=='press_withheld' for r in trace)==int(not explicit)
                assert [r['point'] for r in trace if r['event']=='dispatch' and r['op']=='click']==[[15,166],[143,15],[172,45]]
            finally:os.chdir(old)
