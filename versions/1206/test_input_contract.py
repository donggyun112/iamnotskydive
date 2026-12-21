"""No browser, OS input, model or network. Exercise the real 1206 queue."""
import asyncio
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from conversation import Conversation
from incremental import Buffer
from integrated_stream import compact_contract
from parallel_dsl import Lines
from scheduling import Replan
from watch import Session


def parse(text):
    parser=Lines()
    actions=list(parser.feed(text+'\n'))
    parser.finish()
    return actions


@patch.dict(os.environ,INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',
            INPUT_CAUSALITY='1',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',
            COMPACT_PROGRESS='1',ROLLING_TRIAL='1',VISUAL_CONTROL='0',REACTIVE='0')
class Contract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.page=SimpleNamespace(mouse=AsyncMock(),keyboard=AsyncMock())
        self.s=Session(self.page,Path(self.tmp.name),'test',None)
        self.addCleanup(self.s.logfile.close)
        s=self.s
        s.stop=None
        s.parallel_dsl=s.skydive_input=s.fact_history=s.integrated=s.compact_progress=True
        s.visual_control=s.reactive=False
        s.cursor=(0,0)
        s.screen=(1000,1000)
        s.move_interval_ms=1
        self.buf=Buffer(s)
        self.worker=asyncio.create_task(s.execute())
        self.addAsyncCleanup(self.stop_worker)
        self.turn=0

    async def stop_worker(self):
        self.worker.cancel()
        await asyncio.gather(self.worker,return_exceptions=True)

    def capture(self):
        s=self.s
        return SimpleNamespace(n=self.turn+1,at=time.monotonic(),obs=s.input_snapshot(),
                               finished=s.finished,pic=base64.b64encode(b'fake'))

    def begin(self,frame=None):
        s=self.s
        f=frame or self.capture()
        self.turn+=1
        self.v=copy.copy(s)
        self.v.count=0
        self.v.request_attempt=self.turn
        state=dict(goal='test',asset=None,history=[r.copy() for r in s.history],
                   latest_frame=f.n,latest=f.obs,parallel_dsl=True,journal=s.journal.copy())
        self.v.snapshot(self.turn,state,f)
        return state

    def request(self,frame=None):
        state=self.begin(frame)
        chat=Conversation(self.tmp.name,compact_contract(),'test',None)
        chat.issued=self.turn-1
        msg=chat.prepare(self.turn,state)['messages'][-1]
        self.assertNotIn('drag X,Y X,Y EFFECT',str(msg))
        return json.loads(msg['content'][0]['text'])

    def submit(self,text):
        for act in parse(text):self.buf.submit(self.v,self.turn,act)
        self.buf.finish(self.turn)

    def approach(self,x,delay=False):
        # Retain executor coverage for the legacy combined gesture, outside the new DSL.
        self.buf.submit(self.v,self.turn,dict(action='click',x=x,y=0))
        if delay:self.buf.submit(self.v,self.turn,dict(action='sleep',ms=0))
        self.buf.finish(self.turn)

    async def drain(self):
        await asyncio.wait_for(self.s.queue.join(),1)

    async def test_modes(self):
        self.assertEqual(parse('moveX473,900'),parse('move473,900'))
        self.assertEqual(parse('move 473 900'),parse('move473,900'))
        for bad in ('moveX-1,900','moveX1001,900','moveX473,900 extra','move1000,0',
                    'move 1000 0','move 1 1000','move -1 2','move 1 2 click','move 1 2 3',
                    'click 1,2','inspect 1,2','path linear 1,2 3,4'):
            with self.assertRaises(ValueError):parse(bad)
        self.assertEqual(parse('drag'),parse('drag left'))
        self.assertEqual(parse('drag')[0]['action'],'button_down')
        for text in ['drag 1,2 3,4 other','drag none','hold bad','release x']:
            with self.assertRaises(ValueError):parse(text)
        with patch.dict(os.environ,COMMAND_JSONL='1'):
            with self.assertRaises(ValueError):Lines()
        with patch.dict(os.environ,PARALLEL_DSL='0'):
            with self.assertRaises(ValueError):compact_contract()
        with patch.dict(os.environ,INPUT_CONTRACT='legacy'):
            with self.assertRaises(ValueError):parse('moveX473,900')
            self.assertEqual(parse('move 473 900'),parse('move473,900'))
            for text in ('drag','drag left','hold shift','release','sleep','sleep0','sleep12.5','sleep10000','sleep-1','sleep10001'):
                with self.assertRaises(ValueError):parse(text)
            self.assertEqual(parse('wait'),[])
            self.assertEqual(parse('drag 1,2 3,4 other')[0]['action'],'drag')
            self.assertEqual([a['action'] for a in parse('move1,2\ndrag\nmove3,4\nrelease')],
                             ['move','down','move','up'])

    async def test_wait_without_input_during_tracking(self):
        from test_parallel_dsl import Transport
        state=self.begin()
        state.update(motion_cues=[[12,34,1,2]],inputs_unfinished_at_capture=[1],
                     previous_format_error='invalid line')
        system=compact_contract()
        self.assertIn('return an empty response',system)
        self.assertNotIn('For tracking',system)
        self.assertNotIn('expect CHANGE',system)
        self.assertNotIn('plan TEXT',system)
        self.assertNotIn('tracking output only move',system)
        chat=Conversation(self.tmp.name,system,'test',None)
        content=chat.prepare(1,state)['messages'][-1]['content']
        instruction=content[-1]['text']
        from parallel_dsl import OUTPUT_RULE
        self.assertTrue(system.startswith(OUTPUT_RULE))
        self.assertTrue(instruction.startswith(OUTPUT_RULE))
        with self.assertRaises(ValueError) as error:parse("I'll start by moving")
        self.assertEqual(str(error.exception),OUTPUT_RULE)
        self.assertNotIn('motion_cues',json.dumps(content))
        self.assertNotIn('Predict where',instruction)
        self.assertIn('empty response',instruction)
        self.assertNotIn('send the next independent pointer command',instruction)
        self.assertNotIn('Send an actionable command',instruction)
        for text in ('wait','','  '):
            await Transport().run_stream(text,session=self.v)
            self.assertIsNone(self.v.protocol_error)
        for finish in ('length','content_filter'):
            invalid=await Transport().run_stream('',finish=finish)
            self.assertEqual(invalid.protocol_error,'Expected DSL input.')
        with patch.dict(os.environ,INPUT_CONTRACT='legacy'):
            invalid=await Transport().run_stream('')
            self.assertEqual(invalid.protocol_error,'Expected DSL input.')
        self.assertEqual(self.s.history,[])
        self.assertIsNone(self.s.stop)
        self.assertIsNone(self.v.protocol_error)

    async def test_skydive_observation(self):
        self.begin()
        self.submit('hold Shift')
        await self.drain()
        self.begin()
        self.submit('drag')
        await self.s.user_input('pointer')
        await self.drain()
        self.begin()
        self.submit('release')
        meta=self.request()
        self.assertEqual(meta['latest']['held_modifiers'],['Shift'])
        self.assertNotIn('cursor',meta['latest'])
        self.assertNotIn('executor_now',meta)
        self.assertNotIn('inputs_unfinished_at_capture',meta)
        success,=meta['confirmed_commands']
        interrupted=meta['command_results'][0]
        self.assertEqual(set(success),{'start_ms','command'})
        self.assertEqual(interrupted['code'],'user_input')
        self.assertIn('NACK',interrupted['nack'])
        self.assertIn('user_input',meta)
        await self.drain()
        self.assertEqual(len(self.s.history),3)
        self.assertIn('receipt_ms',self.s.history[0])

    async def test_changed_screen_exception_is_limited_to_unheld_moves(self):
        from rolling import check_overlap
        from test_parallel_dsl import Transport
        s=self.s
        self.begin()
        self.submit('move100,100')
        await self.drain()
        f=self.capture()
        s.frames.append(f)
        s.timeline.last_major=f.n
        v=SimpleNamespace(source=f.n-1,source_view=self.v.source_view,boundary=0,prior=1)
        before=lambda op:check_overlap(s,v,2,op)
        with patch.dict(os.environ,SKYDIVE_MOVE_OVERLAP='0'):
            with self.assertRaises(Replan):await before('move')
        with patch.dict(os.environ,SKYDIVE_MOVE_OVERLAP='1'):
            with patch.dict(os.environ,SKYDIVE_MOVE_EXPIRY='age'),patch('rolling.time') as clock:
                clock.monotonic.return_value=v.source_view.at+1
                with self.assertRaisesRegex(Replan,'frame_age'):await before('move')
                clock.monotonic.return_value=v.source_view.at+.999
                self.assertTrue(await before('move'))
            with patch.dict(os.environ,SKYDIVE_MOVE_EXPIRY='visual'),patch('visual_control.continuity_loss',return_value='anchor_lost'):
                with self.assertRaisesRegex(Replan,'anchor_lost'):await before('move')
            stream=await Transport().run_stream('move200,200\nclick 10,20',before=before)
            stream.accept.assert_called_once_with(1,dict(action='move',x=200,y=200,independent=True))
            for op in ('click','button_down','hold','key'):
                with self.assertRaises(Replan):await before(op)
            s.held=True
            with self.assertRaises(Replan):await before('move')
            s.held=False
            s.held_keys['Shift']=None
            with self.assertRaises(Replan):await before('move')
            s.held_keys.clear()
            s.history[0]['status']='interrupted'
            with self.assertRaises(Replan):await before('move')

    @patch.dict(os.environ,REACTIVE='1',VISUAL_CONTROL='1',ALL_FRAMES='1',SKYDIVE_TASK_DB='')
    async def test_browser_pixel_click_and_two_observations(self):
        from isolated_browser import worker_browser
        from playwright.async_api import async_playwright
        from operator_prompt import compose
        import httpx
        import wire
        from temporal import decode
        from rolling import run
        from conversation import fingerprint
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                p=await browser.new_page(viewport=dict(width=800,height=600))
                await p.context.set_offline(True)
                await p.set_content("""<script>window.events=[]
                    for(const k of ['mousemove','click'])addEventListener(k,e=>events.push([k,e.clientX,e.clientY]))
                    </script>""")
                s=self.s
                s.p=p
                s.screen=(800,600)
                s.reactive=s.visual_control=True
                s.timeline.all_frames=True
                system=compose(compact_contract())[0]
                self.assertNotIn('0..1000',system)
                self.assertNotIn('executor_now',system)
                chat=Conversation(self.tmp.name,system,s.goal,None)
                class Channel:
                    async def post(channel,endpoint,body,i):
                        messages=body['messages']
                        if i>1:self.assertEqual(fingerprint(messages[:-1]),chat.data['turns'][-1]['next_prefix'])
                        images=[a for m in messages if m['role']=='user' for a in m['content'] if a['type']=='image_url']
                        self.assertEqual(len(images),min(2,i))
                        meta=json.loads(messages[-1]['content'][0]['text'])
                        jpg=base64.b64decode(images[-1]['image_url']['url'].split(',')[1])
                        w,h=meta['latest']['screen']
                        self.assertEqual(decode(jpg).shape[:2],(h,w))
                        self.assertEqual(set(meta['latest']),{'screen','held_modifiers'})
                        for k in ('executor_now','receipt_ms','inputs_unfinished_at_capture','motion_cues','proposal_id'):
                            self.assertNotIn(k,json.dumps(meta))
                        if i==1:
                            self.assertLess(decode(jpg)[:20,:15].min(),50)
                            text='inspect'
                        elif i==2:
                            self.assertEqual((w,h),(1200,900))
                            text='move1050,600\nclick'
                        elif i==3:text=''
                        elif i==4:
                            self.assertEqual([m['content'] for m in messages if m['role']=='assistant'],
                                             ['inspect','move1050,600\nclick'])
                            self.assertEqual([m['role'] for m in messages],
                                             ['system','user','assistant','user','assistant','user','user'])
                            self.assertEqual((w,h),(800,600))
                            self.assertEqual([c['command'] for c in meta['confirmed_commands']],['move1050,600','click'])
                            text='click'
                        elif i==5:text=''
                        elif i==6:text='done confirmed'
                        else:raise AssertionError('unexpected extra turn')
                        async def respond(req):
                            await req.extensions['trace']('http11.send_request_body.complete',{})
                            parts=[dict(delta=dict(content=text)),dict(delta={},finish_reason='stop')]
                            data=''.join('data: '+json.dumps(dict(choices=[c]))+'\n\n' for c in parts)
                            return httpx.Response(200,text=data+'data: [DONE]\n\n')
                        async with httpx.AsyncClient(transport=httpx.MockTransport(respond),base_url='http://test.invalid') as client:
                            channel.http=client
                            return await wire.post(channel,endpoint,body,i)
                s.channel=Channel()
                s.channel.chat=chat
                observer=asyncio.create_task(s.observe())
                try:
                    self.assertEqual(await asyncio.wait_for(run(s),6),'done')
                finally:
                    s.closing_capture=True
                    await observer
                self.assertEqual(await p.evaluate('events'),[
                    ['mousemove',700,400],['click',700,400],['click',700,400]])
                self.assertEqual(s.timeline.last_major,0)
            finally:await browser.close()

    async def test_only_legacy_calculates_motion_hints(self):
        import rolling
        s=self.s
        self.begin()
        self.submit('move100,100')
        await self.drain()
        frame=self.capture()
        frame.delta={'pixels':20}
        s.frames.append(frame)
        s.timeline.committed=frame.n
        async def post(*args):
            s.stop='done'
            return {},0,0
        chat=Mock()
        chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
        chat.finish.return_value=(None,{})
        s.channel=SimpleNamespace(chat=chat,post=post)
        for mode in ('skydive','legacy'):
            with patch.dict(os.environ,INPUT_CONTRACT=mode,SKYDIVE_NO_CUES='0'), patch('visual_control.motion_cues',return_value=[1]) as cues:
                await asyncio.wait_for(rolling.run(s),1)
                self.assertEqual(cues.called,mode=='legacy')
                self.assertEqual('motion_cues' in chat.prepare.call_args.args[1],mode=='legacy')

    async def test_screen_continuity_without_game_state(self):
        import cv2 as cv
        import numpy as np
        from visual_control import continuity_loss
        def frame(n,x,change=1000):
            img=np.zeros((400,800),np.uint8)
            if x is not None:cv.circle(img,(x,140),13,255,-1)
            return SimpleNamespace(n=n,at=n*.16,obs={'screen':(800,400)},delta={'pixels':change},
                                   pic=base64.b64encode(cv.imencode('.png',img)[1]))
        a,b=frame(0,100),frame(1,116)
        self.assertIsNone(continuity_loss([a,b,frame(2,132),frame(3,148)],b))
        self.assertEqual(continuity_loss([a,b,frame(2,None)],b),'anchor_lost')
        self.assertIsNone(continuity_loss([b,frame(2,None,64000)],b))
        self.assertEqual(continuity_loss([b,frame(2,None,64001)],b),'scene_change')

    async def test_absolute_deadline_uses_dispatch_clock_and_keeps_hold(self):
        for bad in ('wait -1','wait nan','wait 1e3','wait inf','wait 0 extra'):
            with self.assertRaises(ValueError):parse(bad)
        self.assertEqual(parse('wait'),[])
        with patch.dict(os.environ,INPUT_CONTRACT='legacy'):
            with self.assertRaises(ValueError):parse('wait 123')
        self.begin()
        with patch('mouse.time') as clock, patch('mouse.asyncio.sleep') as timer:
            clock.monotonic.return_value=self.s.started+.75
            self.submit('hold Shift\nwait 1000.5\nwait 700\nrelease')
            async def sleeping(delay):
                self.assertEqual(self.s.input_snapshot()['held_modifiers'],['Shift'])
                clock.monotonic.return_value+=delay
            timer.side_effect=sleeping
            await self.drain()
            timer.assert_awaited_once()
            self.assertAlmostEqual(timer.await_args.args[0],.2505)
        self.assertFalse(self.s.held_keys)
        self.assertTrue(all(r['status']=='ACK' for r in self.s.history))

    async def test_task_queries_are_standalone_and_require_complete_stream(self):
        from test_parallel_dsl import Transport
        for bad in ('memo read ../secret','memo write key','history item -1',
                    'memo write x y\nmove1,2','plan hi\nhistory items'):
            with self.assertRaises(ValueError):parse(bad)
        with patch.dict(os.environ,INPUT_CONTRACT='legacy'):
            with self.assertRaises(ValueError):parse('history items')
        interrupted=await Transport().run_stream('memo write key value',finish='length')
        interrupted.accept.assert_not_called()
        complete=await Transport().run_stream('memo write key value')
        complete.accept.assert_called_once_with(1,dict(action='memo',verb='write',name='key',text='value'))

    async def test_isolated_viewer_only_reports_input_scopes(self):
        from isolated_browser import connect_input,worker_browser
        from playwright.async_api import async_playwright
        import trail
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                page=await browser.new_page()
                await page.context.set_offline(True)
                await page.set_content(trail.page())
                await connect_input(page,self.s)
                await page.evaluate("document.querySelector('section').dispatchEvent(new Event('pointerdown'))")
                await page.mouse.move(1,1)
                self.assertEqual(self.s.user_inputs,{})
                box=await page.locator('section').bounding_box()
                x,y=box['x']+20,box['y']+20
                await page.mouse.move(x,y)
                await page.mouse.click(x,y)
                await page.keyboard.press('Shift')
                await page.mouse.wheel(0,10)
                async with asyncio.timeout(3):
                    while len(self.s.user_inputs)<3:await asyncio.sleep(.01)
                self.assertEqual(set(self.s.user_inputs),{'pointer','keyboard','all'})
                self.assertEqual(self.s.history,[])
                self.page.mouse.move.assert_not_awaited()
                self.page.keyboard.press.assert_not_awaited()
            finally:
                await browser.close()

    async def test_task_note_and_history_scope(self):
        from task_notes import lookup,parse_request,archive
        root=Path(self.tmp.name)
        chat=SimpleNamespace(data=dict(config=dict(goal='task'),turns=[dict(assistant=dict(content='move1,2'))]))
        def ask(line):
            return lookup(root,chat,parse_request(*line.split(' ',1)))
        with patch.dict(os.environ,SKYDIVE_TASK_DB=''):
            self.assertEqual(ask('history item 1')['items'][0]['output'],'move1,2')
            self.assertEqual(ask('history search absent')['items'],[])
            ask('memo write step 하나')
            ask('memo append step 둘')
            self.assertEqual(ask('memo search 둘')['names'],['step'])
            self.assertEqual(ask('memo read step')['body'],'하나\n둘')
        path=root/'shared.db'
        with patch.dict(os.environ,SKYDIVE_TASK_DB=str(path)):
            self.assertEqual(ask('memo list')['names'],[])
            ask('memo write step done')
            archive(path,'first','move20,30')
            root=root/'second'
            self.assertEqual(ask('memo read step')['body'],'done')
            self.assertEqual(ask('history search MOVE')['items'][0]['output'],'move20,30')
            self.assertEqual(ask('history item 2')['items'],[])
        with patch.dict(os.environ,SKYDIVE_TASK_DB='relative'):
            with self.assertRaises(ValueError):ask('memo list')

    async def test_sleep_syntax_and_relative_execution(self):
        for invalid in ('sleep-1','sleep10001','sleep10000.001','sleep1e3','sleepNaN','sleep12.3.4'):
            with self.assertRaises(ValueError):parse(invalid)
        self.begin()
        calls=[]
        async def timer(seconds):
            calls.append(seconds)
            self.assertEqual(self.s.history[0]['status'],'ACK')
            self.assertEqual(self.s.input_snapshot()['held_modifiers'],['Shift'])
        with patch('mouse.asyncio.sleep',side_effect=timer):
            self.submit('hold shift\nsleep\nsleep0\nsleep12.5\nsleep10000\nrelease')
            self.assertEqual(calls,[])
            await self.drain()
        self.assertEqual(calls,[.032,0,.0125,10])
        self.assertTrue(all(r['status']=='ACK' for r in self.s.history))
        self.assertFalse(self.s.held_keys)

    async def test_streamed_drag_and_sleep(self):
        from test_parallel_dsl import Transport
        self.begin()
        self.v.accept=lambda _,act:self.buf.submit(self.v,self.turn,act)
        await Transport().run_stream('drag\nsleep12.5',session=self.v)
        self.buf.finish(self.turn)
        await self.drain()
        self.assertEqual([r['action']['action'] for r in self.s.history],['button_down','sleep'])
        self.request()
        self.assertEqual(self.s.input_snapshot()['held_buttons'],['left'])
        self.submit('release')
        await self.drain()
        self.page.mouse.up.assert_awaited_once_with(button='left')

    async def test_response_frame_move_and_release(self):
        self.begin()
        self.submit('hold shift\nhold Control\ndrag')
        await self.drain()
        meta=self.request()
        self.assertEqual(meta['latest']['held_modifiers'],['Shift','Control'])
        self.assertTrue(self.s.input_snapshot()['left_down'])
        self.submit('move48,30\nsleep0\ndrag right')
        await self.drain()
        self.page.mouse.up.assert_not_awaited()
        self.request()
        self.assertEqual(self.s.input_snapshot()['held_buttons'],['left','right'])
        self.submit('release')
        await self.drain()
        self.assertEqual(self.page.keyboard.up.await_count,2)
        self.assertEqual(self.page.mouse.up.await_count,2)
        self.assertFalse(self.s.held)
        self.request()
        released=self.s.input_snapshot()
        for field in ('held_keys','held_modifiers','held_buttons'):
            self.assertEqual(released[field],[])

    async def test_press_interrupted_before_driver_returns(self):
        async def interrupt(**kwargs):await self.s.user_input('keyboard')
        self.page.mouse.down.side_effect=interrupt
        self.begin()
        self.submit('drag left')
        await self.drain()
        self.assertEqual(self.s.history[0]['status'],'interrupted')
        self.page.mouse.up.assert_awaited_once_with(button='left')
        self.assertFalse(self.s.held)

    async def test_success_with_older_screen(self):
        self.begin()
        old=self.capture()
        with patch('watch.time') as clock, patch('mouse.time',clock):
            clock.monotonic.return_value=self.s.started+.5
            async def delivered(key):clock.monotonic.return_value=self.s.started+.7
            self.page.keyboard.down.side_effect=delivered
            self.submit('hold Shift')
            await self.drain()
        meta=self.request(old)
        row=self.s.history[0]
        self.assertEqual((row['status'],row['start_ms'],row['receipt_ms']),('ACK',500,700))
        self.assertEqual(meta['confirmed_commands'][0]['start_ms'],500)
        self.assertNotIn('inputs_unfinished_at_capture',meta)
        self.assertEqual(meta['latest']['held_modifiers'],[])
        self.assertNotIn('executor_now',meta)
        self.assertEqual(self.s.input_snapshot()['held_modifiers'],['Shift'])
        self.assertEqual(self.request()['latest']['held_modifiers'],['Shift'])
        self.submit('release')
        await self.drain()

    async def test_idle_notice_updates_and_clears(self):
        s=self.s
        with patch('watch.time.monotonic',return_value=s.started+.1):await s.user_input('pointer')
        self.assertEqual(self.request()['user_input'],['NACK user-input scope=pointer since=100 latest=100'])
        with patch('watch.time.monotonic',return_value=s.started+.2):await s.user_input('pointer')
        self.assertEqual(self.request()['user_input'],['NACK user-input scope=pointer since=100 latest=200'])
        s.clear_user_input('pointer')
        self.assertNotIn('user_input',self.request())
        self.assertEqual(s.history,[])
        with self.assertRaises(ValueError):await s.user_input('unknown')

    async def test_pointer_during_new_press_preserves_previous_holds(self):
        self.begin()
        self.submit('hold Shift\ndrag right')
        await self.drain()
        async def interrupt(**kwargs):await self.s.user_input('pointer')
        self.page.mouse.down.side_effect=interrupt
        self.begin()
        self.submit('drag')
        await self.drain()
        self.assertEqual(self.s.history[-1]['status'],'interrupted')
        self.page.mouse.up.assert_awaited_once_with(button='left')
        self.assertEqual(self.s.held_buttons,{'right'})
        self.assertIn('Shift',self.s.held_keys)
        self.begin()
        self.submit('release')
        await self.drain()

    async def test_pointer_scope_pending_preserves_unaffected_and_done(self):
        s=self.s
        self.begin()
        self.submit('hold shift\nkey Enter')
        await self.drain()
        done=copy.deepcopy(s.history)
        self.begin()
        self.submit('click\nkey Tab\ndrag left\nmove45,33\nscroll 50')
        await s.user_input('pointer')
        await self.drain()
        self.assertEqual(s.history[:2],done)
        self.assertEqual([r['status'] for r in s.history[2:]],['interrupted','ACK','interrupted','ACK','ACK'])
        self.assertIn('Shift',s.held_keys)
        self.page.mouse.down.assert_not_awaited()
        self.assertNotIn('start_ms',s.history[2])
        self.assertEqual(self.request()['command_results'][0]['code'],'user_input')

    async def test_keyboard_and_all_release_and_interrupt(self):
        for scope in ('keyboard','all'):
            self.begin()
            self.submit('hold Shift\ndrag left')
            await self.drain()
            self.begin()
            self.submit('move20,20\nkey Enter\nscroll 3\ntext pending')
            await self.s.user_input(scope)
            await self.drain()
            self.assertFalse(self.s.held or self.s.held_keys)
            self.assertEqual([r['status'] for r in self.s.history[-4:]],['interrupted']*4)
            self.assertTrue(all(r['scope']==scope for r in self.s.history[-4:]))
            self.s.clear_user_input(scope)
        self.page.keyboard.press.assert_not_awaited()
        self.page.keyboard.insert_text.assert_not_awaited()
        self.page.mouse.move.assert_not_awaited()
        self.assertEqual(self.page.mouse.up.await_count,2)
        self.assertEqual(self.page.keyboard.up.await_count,2)

    async def test_mid_approach_and_delayed_snapshot_no_auto_retry(self):
        s=self.s
        self.begin()
        old=self.capture()
        async def interrupt(*pos):
            await s.user_input('pointer')
        self.page.mouse.move.side_effect=interrupt
        self.approach(160)
        await self.drain()
        row=s.history[0]
        self.assertEqual(row['status'],'interrupted')
        self.assertEqual(s.cursor,(16,0))
        self.page.mouse.down.assert_not_awaited()
        self.assertLessEqual(row['start_ms'],row['receipt_ms'])
        s.clear_user_input('pointer')
        meta=self.request(old)
        self.assertNotIn('inputs_unfinished_at_capture',meta)
        self.assertIn('NACK user-input',meta['command_results'][0]['nack'])
        self.assertFalse(old.obs['left_down'])
        with self.assertRaises(Replan):self.submit('click')
        self.assertEqual(len(s.history),1)
        self.page.mouse.move.side_effect=None
        self.begin()
        self.submit('click')
        await self.drain()
        self.assertEqual([r['status'] for r in s.history],['interrupted','ACK'])
        self.page.mouse.down.assert_awaited_once()

    async def test_multiple_scopes_during_click_approach(self):
        s=self.s
        for scopes in [('pointer',),('pointer','all'),('all',),('all','pointer'),
                       ('pointer','all','all'),('pointer','keyboard')]:
            with self.subTest(scopes=scopes):
                for scope in tuple(s.user_inputs):s.clear_user_input(scope)
                self.begin()
                self.submit('hold Shift')
                await self.drain()
                completed=copy.deepcopy(s.history)
                self.page.keyboard.up.reset_mock()
                async def interrupt(*pos):
                    for scope in scopes:await s.user_input(scope)
                self.page.mouse.move.side_effect=interrupt
                start=s.cursor[0]
                self.begin()
                self.approach(start+160,delay=True)
                await self.drain()
                self.assertEqual(s.history[:-2],completed)
                click,delay=s.history[-2:]
                self.assertEqual((click['status'],click['code'],click['scope']),
                                 ('interrupted','user_input',scopes[0]))
                self.assertIn('scope='+scopes[0],click['nack'])
                self.assertEqual(delay['status'],'ACK')
                self.assertEqual(s.cursor,(start+16,0))
                self.page.mouse.down.assert_not_awaited()
                self.page.mouse.up.assert_not_awaited()
                meta=self.request()
                self.assertEqual(meta['command_results'][-1]['nack'],click['nack'])
                self.assertCountEqual(meta['user_input'],[s.input_notice(k) for k in set(scopes)])
                if set(scopes)=={'pointer'}:
                    self.assertEqual(meta['latest']['held_modifiers'],['Shift'])
                    self.page.keyboard.up.assert_not_awaited()
                    self.submit('release')
                    await self.drain()
                else:
                    self.assertEqual(meta['latest']['held_modifiers'],[])
                self.page.keyboard.up.assert_awaited_once_with('Shift')

    async def test_older_all_notice_does_not_release_a_new_hold(self):
        s=self.s
        await s.user_input('all')
        await s.user_input('pointer')
        self.assertEqual(self.request()['user_input'],[s.input_notice('all'),s.input_notice('pointer')])
        self.submit('hold Shift')
        await self.drain()
        async def interrupt(*pos):await s.user_input('pointer')
        self.page.mouse.move.side_effect=interrupt
        self.begin()
        self.approach(100)
        await self.drain()
        self.assertEqual(self.request()['latest']['held_modifiers'],['Shift'])
        self.page.keyboard.up.assert_not_awaited()
        self.submit('release')
        await self.drain()

    async def test_all_during_pointer_interrupted_click_release(self):
        async def pressing():await self.s.user_input('pointer')
        async def releasing():
            if self.page.mouse.up.await_count==1:await self.s.user_input('all')
        self.page.mouse.down.side_effect=pressing
        self.page.mouse.up.side_effect=releasing
        self.begin()
        self.submit('hold Shift\nclick')
        await self.drain()
        self.page.mouse.up.assert_awaited_once()
        self.page.keyboard.up.assert_awaited_once_with('Shift')
        self.assertEqual(self.s.history[-1]['status'],'interrupted')
        self.assertFalse(self.s.held)

    async def test_partial_move_and_hold_cleanup(self):
        self.begin()
        self.submit('drag left')
        await self.drain()
        async def interrupt(*pos):await self.s.user_input('all')
        self.page.mouse.move.side_effect=interrupt
        self.begin()
        self.submit('move160,0')
        await self.drain()
        self.assertEqual(self.s.cursor,(16,0))
        self.assertFalse(self.s.held)
        self.page.mouse.up.assert_awaited_once()
        self.assertEqual([r['status'] for r in self.s.history],['ACK','interrupted'])
