"""Exercise the real 1206 queue with mocks and an isolated offline browser."""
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
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

from conversation import Conversation
from incremental import Buffer
from integrated_stream import compact_contract
from parallel_dsl import Lines
from scheduling import Replan, StaleContext
from watch import SCREEN, Session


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

    async def test_operator_prompt_distinguishes_frame_age_and_action_delay(self):
        from operator_prompt import compose
        system=compose(compact_contract())[0]
        self.assertIn('current_ms - capture_ms',system)
        self.assertIn('start_ms - capture_ms of that reply',system)
        self.assertIn('A move targets fixed coordinates',system)
        self.assertIn('moved, disappeared or been replaced',system)
        self.assertIn('position useful when the input takes effect',system)
        self.assertIn('under the cursor then',system)
        self.assertIn('same session clock',system)
        self.assertIn('Never infer completion',system)
        self.assertIn('fresh frame captured after the wait',system)
        self.assertIn('browser_capture_rtt_ms',system)
        self.assertIn('current_utc',system)
        self.assertNotIn('receipt_ms',system)

    async def test_operator_prompt_lists_executable_keys_and_buttons(self):
        from mouse import KEYS,HOLDS,BUTTONS
        from operator_prompt import compose
        system=compose(compact_contract())[0]
        for op,names in [('key',KEYS),('hold',HOLDS),('drag',BUTTONS)]:
            line=next(line for line in system.splitlines() if line.startswith(op+' '))
            for name in names:
                self.assertIn(name,line)
                self.assertEqual(len(parse(op+' '+name)),1)
        self.assertIn('Repeating drag does not lift the button',system)
        self.assertNotIn('click X,Y',system)

    @patch.dict(os.environ,QWEN_DSL='1',QWEN_OBSERVE='1')
    async def test_hybrid_contract_is_consistent_on_idle_done_and_format_retry(self):
        state=self.begin()
        state.update(previous_format_error='invalid first line',previous_plan_only=True)
        system=compact_contract()
        self.assertIn('send only the JSON observation',system)
        self.assertIn('after the JSON observation',system)
        self.assertNotIn('return an empty response',system)
        self.assertNotIn('send a single line',system)
        instruction=Conversation(self.tmp.name,system,'test',None).prepare(1,state)['messages'][-1]['content'][-1]['text']
        self.assertIn('Start again with one valid JSON observation line',instruction)
        self.assertIn('Put any DSL commands on following lines',instruction)
        self.assertIn('Check already delivered inputs',instruction)
        self.assertNotIn('DSL only',instruction)
        self.assertNotIn('Output only commands or an empty response',instruction)

    @patch.dict(os.environ,QWEN_DSL='1',QWEN_OBSERVE='1',QWEN_DECISION='1')
    async def test_missing_act_reaches_next_observation(self):
        from test_parallel_dsl import Transport
        header=json.dumps(dict(visible='blank',future=[],criteria=[],decision='act'))
        reply=await Transport().run_stream(header)
        self.s.protocol_error=reply.protocol_error
        self.assertIn('Missing DSL',self.request()['previous_format_error'])
        self.assertFalse(self.s.history)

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
        self.assertNotIn('browser_capture_rtt_ms',meta)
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

    @patch.dict(os.environ,FULL_HISTORY='1',SKYDIVE_ACCUMULATE_IMAGES='latest',SKYDIVE_DELTA_HISTORY='0')
    async def test_late_stale_feedback_only_appends_to_next_observation(self):
        from test_parallel_dsl import Transport
        self.s.decision_history=True
        chat=Conversation(self.tmp.name,compact_contract(),'test',None)
        self.s.channel=SimpleNamespace(chat=chat)
        first=self.begin()
        old=self.v
        old.accept=lambda step,act:self.buf.submit(old,step,act)
        body=chat.prepare(1,first)
        chat.prepare(2,self.begin())
        self.submit('move10,20')
        await self.drain()
        await Transport().run_stream('move30,40\nclick\n',session=old)
        self.assertEqual(len(self.s.history),1)
        self.assertEqual(self.s.history[0]['status'],'ACK')
        chat.finish(1,first,body,dict(choices=[dict(message=dict(content=old.stream_text))]),0,1)
        third=self.begin()
        payload=chat.prepare(3,third)
        messages=payload['messages']
        meta=json.loads(messages[-1]['content'][0]['text'])
        self.assertEqual(meta['command_results'],[dict(action='move',status='skipped',code='stale_context',turn=1)])
        self.assertEqual(len(meta['confirmed_commands']),1)
        prefix=copy.deepcopy(messages)
        chat.finish(3,third,payload,dict(choices=[dict(message=dict(content=''))]),1,2)
        following=chat.prepare(4,self.begin())['messages']
        self.assertEqual(following[:len(prefix)],prefix)
        self.assertNotIn('command_results',json.loads(following[-1]['content'][0]['text']))

    @patch.dict(os.environ,FULL_HISTORY='1')
    async def test_screen_rejection_and_duplicate_have_distinct_codes(self):
        self.s.decision_history=True
        self.begin()
        for reason in ('newer screen needs a fresh decision','same pointer input outstanding at capture'):
            self.s.proposals.add(self.s,1,dict(action='move',x=1,y=2),'withheld',reason)
        results=self.request()['command_results']
        self.assertEqual([r['code'] for r in results],['stale_context','pending_at_capture'])
        self.assertEqual(self.s.proposals.last['reason'],reason)

    @patch.dict(os.environ,SKYDIVE_APPEND_HISTORY='1',SKYDIVE_REQUEST_OVERLAP='1',
                SKYDIVE_ACCUMULATE_IMAGES='latest',SKYDIVE_DELTA_HISTORY='0')
    async def test_overlapping_requests_preserve_sent_prefix(self):
        chat=Conversation(self.tmp.name,compact_contract(),'test',None)
        sent={}
        def send(i):
            state=self.begin()
            body=chat.prepare(i,state)
            sent[i]=(state,copy.deepcopy(body))
            if i>1:
                previous=sent[i-1][1]['messages']
                self.assertEqual(body['messages'][:len(previous)],previous)
            return json.loads(body['messages'][-1]['content'][0]['text'])
        def finish(i,text):
            chat.finish(i,*sent[i],dict(choices=[dict(message=dict(content=text))]),0,1)
        send(1)
        send(2)
        finish(2,'move10,20')
        self.assertEqual(send(3)['preceding_assistant_replies_to_turns'],[2])
        finish(1,'move30,40')
        finish(3,'')
        self.assertEqual(send(4)['preceding_assistant_replies_to_turns'],[1])
        self.assertEqual([m['role'] for m in sent[4][1]['messages']],
                         ['system','user','user','assistant','user','assistant','user'])
        self.assertEqual([t['metrics']['step'] for t in chat.data['turns']],[1,2,3])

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
            with self.assertRaises(StaleContext):await before('move')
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
            with self.assertRaises(Replan) as caught:await before('move')
            self.assertNotIsInstance(caught.exception,StaleContext)

    async def test_recheck_effect_prompt_only(self):
        with patch.dict(os.environ,SKYDIVE_RECHECK_EFFECT='0'):
            base=compact_contract()
        with patch.dict(os.environ,SKYDIVE_RECHECK_EFFECT='1'):
            prompt=compact_contract()
            self.assertIn('even if you sent no command',prompt)
            self.assertIn('No written state or plan is required.',prompt)
            self.assertEqual(parse(''),[])
            self.assertEqual(parse('move40,50')[0]['x'],40)
        self.assertNotIn('even if you sent no command',base)

    @patch.dict(os.environ,REACTIVE='1',VISUAL_CONTROL='1',ALL_FRAMES='1',SKYDIVE_TASK_DB='')
    async def test_command_then_note_and_interval_images(self):
        from freefall_input import add_action_frames,visual_history
        parser=Lines()
        self.assertEqual(list(parser.feed('move40,50\npl')),parse('move40,50'))
        self.assertEqual(list(parser.feed('an target was visible\n')),[])
        parser.finish()
        self.assertEqual(parser.plan,['target was visible'])
        self.assertIn('After the last input command',compact_contract())
        self.assertIn('Omit it by default',compact_contract())
        with self.assertRaises(ValueError):parse('move40,50\nplan fact\nclick')
        user=dict(role='user',content=[dict(type='text',text='meta'),
            dict(type='image_url',image_url=dict(url='current')),dict(type='text',text='instructions')])
        original=copy.deepcopy(user)
        frames=[SimpleNamespace(n=n,at=n,pic=str(n)) for n in (3,2,1)]
        add_action_frames(user,frames[1:],frames[0],0,skydive=True)
        self.assertEqual([p['text'] for p in user['content'] if p['type']=='text'],
            ['meta','Intermediate capture_ms=1000','Intermediate capture_ms=2000','Current capture_ms=3000','instructions'])
        reply=dict(role='assistant',content='move40,50\nplan target was visible')
        turn=dict(user=user,assistant=reply)
        self.assertEqual(visual_history([turn]),[original,reply])
        self.assertNotIn('Intermediate',str(visual_history([turn,turn])))

    @patch.dict(os.environ,SKYDIVE_ACCUMULATE_IMAGES='paired')
    async def test_paired_frame_selection(self):
        from freefall_input import paired_frames
        frames=[SimpleNamespace(at=t,pic=str(t)) for t in (0,.3,.4,1)]
        self.assertEqual(paired_frames(frames,frames[-1]),[frames[1]])
        self.assertEqual(paired_frames(frames,frames[0]),[])
        frames[-1].full_jpg=b'full'
        self.assertEqual(paired_frames(frames,frames[-1]),[])
        del frames[-1].full_jpg
        frames[-1].pic=frames[1].pic
        self.assertEqual(paired_frames(frames,frames[-1]),[])

    @patch.dict(os.environ,SKYDIVE_ACCUMULATE_IMAGES='1')
    async def test_identical_idle_observations_use_latest_only(self):
        from freefall_input import visual_history
        def turn(i,url='a',reply='',**extra):
            meta=dict(latest=dict(screen=[1000,1000]),capture_ms=i,current_ms=i+1,
                      current_utc=f'2026-12-22T00:00:{i:02d}+00:00',browser_capture_rtt_ms=i/2,**extra)
            return dict(user=dict(role='user',content=[dict(type='text',text=json.dumps(meta)),
                dict(type='image_url',image_url=dict(url=url))]),assistant=dict(role='assistant',content=reply))
        turns=[turn(i) for i in range(36)]
        original=copy.deepcopy(turns)
        self.assertEqual(visual_history(turns),[turns[-1]['user']])
        self.assertEqual(visual_history(turns,turn(36)['user']),[])
        self.assertEqual(turns,original)
        for change in (turn(36,'b'),turn(36,user_input=['NACK']),turn(36,command_results=['failed'])):
            self.assertEqual(visual_history(turns+[change],turn(37)['user']),[turns[-1]['user'],change['user']])
        act=turn(1,reply='click')
        self.assertEqual(visual_history([act]+turns,turn(37)['user']),[act['user'],act['assistant']])

    @patch.dict(os.environ,SKYDIVE_ACCUMULATE_IMAGES='1')
    async def test_accumulate_images_by_pixel_budget(self):
        from freefall_input import visual_history,add_action_frames
        def turn(n,size,reply):
            meta=json.dumps(dict(latest=dict(screen=[size,size]),capture_ms=n))
            return dict(user=dict(role='user',content=[dict(type='text',text=meta),
                dict(type='image_url',image_url=dict(url=str(n))),dict(type='text',text='instructions')]),
                assistant=dict(role='assistant',content=reply))
        turns=[turn(1,1000,'move4,5'),turn(2,1000,''),turn(5,1000,'click')]
        frames=[SimpleNamespace(n=n,at=n,pic=str(n)) for n in (3,4,5)]
        add_action_frames(turns[-1]['user'],frames[:2],frames[-1],0,skydive=True)
        def images(messages):
            return [p['image_url']['url'].split(',')[-1] for m in messages if m['role']=='user'
                    for p in m['content'] if p['type']=='image_url']
        self.assertEqual(images(visual_history(turns)),list('12345'))
        turns.append(turn(6,1500,''))
        messages=visual_history(turns)
        self.assertEqual(images(messages),list('3456'))
        self.assertEqual([m['role'] for m in messages],['user','assistant','user','user','assistant','user'])
        turns.append(turn(7,1000,''))
        messages=visual_history(turns)
        self.assertEqual(images(messages),list('4567'))
        self.assertNotIn('Intermediate capture_ms=3000',str(messages))
        self.assertIn('Intermediate capture_ms=4000',str(messages))
        self.assertEqual(images(visual_history(turns[:3])),list('12345'))

    async def test_repeat_feedback_compares_final_images_and_full_responses(self):
        from freefall_input import repeated_output
        def user(*urls):
            return dict(content=[dict(type='image_url',image_url=dict(url=url)) for url in urls])
        for output in ('plan select tool','move1,2\ndrag\nmove3,4\nrelease'):
            turns=[dict(user=user(mid,'same'),assistant=dict(content=output)) for mid in ('a','b')]
            self.assertEqual(repeated_output(turns,user('same')),dict(turns_per_cycle=1,cycles=2,same_final_image=True))
            self.assertFalse(repeated_output(turns,user('changed'))['same_final_image'])
            turns[0]['assistant']['content']='other'
            self.assertIsNone(repeated_output(turns,user('same')))
            for t in turns:t['assistant']['content']=''
            self.assertIsNone(repeated_output(turns,user('same')))
        cycle=[dict(user=user(str(i)),assistant=dict(content=f'move{i},2')) for i in range(4)]
        self.assertEqual(repeated_output(cycle*3,user('0')),dict(turns_per_cycle=4,cycles=3,same_final_image=True))
        self.assertFalse(repeated_output(cycle*2,user('1'))['same_final_image'])
        self.assertEqual(repeated_output(cycle+cycle[1:],user('0'))['turns_per_cycle'],3)
        self.assertIsNone(repeated_output(cycle+cycle[:3],user('0')))

    async def test_qwen_mixed_resolution_history(self):
        from freefall_input import compact_replies,skydive_input
        rows=[dict(status='ACK',start_ms=i,command='move60,660',action=act) for i,act in enumerate(
            [dict(action='move',image_size=[1500,1500]),dict(action='move')])]
        with patch.dict('os.environ',QWEN_DSL='1'):
            moves=skydive_input(dict(execution_history=rows))['confirmed_commands']
            self.assertEqual([m['source_screen'] for m in moves],[[1500,1500],[1000,1000]])
        with patch.dict('os.environ',QWEN_DSL='0'):
            self.assertNotIn('source_screen',skydive_input(dict(execution_history=rows))['confirmed_commands'][0])
        history=[dict(role=r,content=x) for x in 'XABABAB' for r in ('user','assistant')]
        result=compact_replies(history,dict(turns_per_cycle=2,cycles=3))
        self.assertEqual([m for m in result if m['role']=='user'],history[::2])
        self.assertEqual([m for m in result if m['role']=='assistant'],[history[1],*history[-3::2]])
        self.assertEqual(len(history),14)

    async def test_split_observations_preserve_history_and_current(self):
        from freefall_input import split_observations
        def packet(*values):
            return dict(role='user',content=[dict(type='text',text=x) if isinstance(x,str)
                else dict(type='image_url',image_url=dict(url=str(x))) for x in values])
        system=dict(role='system',content='system')
        reply=dict(role='assistant',content='move40,50')
        messages=[system,packet('old'),packet('meta','t1',1,'t2',2,'instruction'),reply,
                  packet('meta','t3',3,'t4',4,'t5',5,'instruction')]
        before=copy.deepcopy(messages)
        split=split_observations(messages)
        self.assertEqual(split,[system,packet('old'),packet('meta','t1',1),packet('t2',2,'instruction'),
            reply,packet('meta','t3',3),packet('t4',4),packet('t5',5,'instruction')])
        self.assertEqual(messages,before)
        self.assertEqual(split_observations(split),split)

    async def test_pong_waits_for_start_click(self):
        from isolated_browser import worker_browser
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                page=await browser.new_page(viewport=dict(width=1000,height=1000))
                await page.context.set_offline(True)
                await page.set_content((Path(__file__).resolve().parents[2]/'apps/pong/index.html').read_text())
                button=page.get_by_role('button',name='START GAME')
                await button.hover()
                self.assertTrue(await page.evaluate('start === undefined'))
                await button.click(timeout=2000)
                started=await page.evaluate('start')
                self.assertIsNotNone(started)
                self.assertEqual(await button.count(),0)
                await page.mouse.click(500,540)
                self.assertEqual(await page.evaluate('start'),started)
            finally:
                await browser.close()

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
                p=await browser.new_page(viewport=dict(width=1376,height=890))
                await p.context.set_offline(True)
                await p.set_content("""<script>window.events=[]
                    for(const k of ['mousemove','click'])addEventListener(k,e=>events.push([k,e.clientX,e.clientY]))
                    </script>""")
                s=self.s
                s.p=p
                s.screen=(1376,890)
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
                        self.assertEqual(datetime.fromisoformat(meta['current_utc']).utcoffset(),timedelta(0))
                        self.assertGreater(meta['browser_capture_rtt_ms'],0)
                        self.assertLessEqual(meta['browser_capture_rtt_ms'],meta['current_ms']-meta['capture_ms']+1)
                        for k in ('executor_now','receipt_ms','inputs_unfinished_at_capture','motion_cues','proposal_id'):
                            self.assertNotIn(k,json.dumps(meta))
                        if i==1:
                            self.assertLess(decode(jpg)[:20,:15].min(),50)
                            text='inspect'
                        elif i==2:
                            self.assertEqual((w,h),(1376,890))
                            text='move1050,600\nclick'
                        elif i==3:text=''
                        elif i==4:
                            self.assertEqual([m['content'] for m in messages if m['role']=='assistant'],
                                             ['inspect','move1050,600\nclick'])
                            self.assertEqual([m['role'] for m in messages],
                                             ['system','user','assistant','user','assistant','user','user'])
                            self.assertEqual((w,h),(1024,660))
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
                    ['mousemove',1050,600],['click',1050,600],['click',1050,600]])
                self.assertEqual(s.timeline.last_major,0)
            finally:await browser.close()

    @patch.dict(os.environ,SKYDIVE_UNCAPPED_REQUESTS='1')
    async def test_uncapped_requests_can_start_third_before_first_two_finish(self):
        import rolling
        s=self.s
        started=[]
        stopped=[]
        async def one(i,f):
            started.append((i,f.n))
            if i==3:
                s.stop='done'
                return
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(i)
        with patch('rolling.result_frame',AsyncMock(return_value=SimpleNamespace(n=1))), \
             patch('rolling.ready_frame',side_effect=lambda s,last,overlap:SimpleNamespace(n=last+1)), \
             patch('rolling.time') as clock:
            clock.monotonic.side_effect=range(20)
            self.assertEqual(await asyncio.wait_for(rolling.overlapping_requests(s,one),2),'done')
        self.assertEqual(started,[(1,1),(2,2),(3,3)])
        self.assertCountEqual(stopped,[1,2])

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1')
    async def test_overlapping_requests_keep_history_in_request_order(self):
        import rolling
        s=self.s
        chat=Conversation(self.tmp.name,compact_contract(),'test',None)
        first=asyncio.Event()
        times=[]
        def frame(n):
            f=self.capture()
            f.n=n
            s.frames.append(f)
            s.timeline.committed=n
        class Channel:
            async def post(channel,endpoint,body,i):
                channel.s.request_attempt=i
                times.append(time.monotonic())
                if i==1:
                    frame(2)
                    await first.wait()
                    with self.assertRaises(Replan):
                        channel.s.accept(i,dict(action='move',x=10,y=10))
                elif i==2:
                    self.assertEqual(len(body['messages']),2)
                    channel.s.accept(i,dict(action='move',x=20,y=20))
                    await self.drain()
                    frame(3)
                    first.set()
                else:
                    self.assertEqual([m['content'] for m in body['messages'] if m['role']=='assistant'],
                                     ['move10,10','move20,20'])
                    s.stop='done'
                return dict(choices=[dict(message=dict(content=f'move{i}0,{i}0'))]),times[i-1],time.monotonic()
        s.channel=Channel()
        s.channel.chat=chat
        frame(1)
        self.assertEqual(await asyncio.wait_for(rolling.run(s),4),'done')
        self.assertEqual(len(times),3)
        self.assertTrue(all(b-a>=.69 for a,b in zip(times,times[1:])))
        self.assertEqual([r['action']['x'] for r in s.history],[20])

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    async def test_newer_move_only(self):
        self.begin()
        older=self.v
        self.begin()
        newer=self.v
        self.buf.submit(older,1,parse('move20,20')[0])
        self.buf.finish(1)
        await self.drain()
        move=parse('move40,40')[0]
        for act in ('click','drag','hold Shift','key Enter','move20,20'):
            with self.assertRaises(Replan):self.buf.submit(newer,2,parse(act)[0])
        with patch.dict(os.environ,SKYDIVE_NEWER_MOVE='0'):
            with self.assertRaises(Replan):self.buf.submit(newer,2,move)
        with patch.object(newer,'source',older.source):
            with self.assertRaises(Replan):self.buf.submit(newer,2,move)
        with patch.object(self.s,'held_keys',{'Shift':1}):
            with self.assertRaises(Replan):self.buf.submit(newer,2,move)
        self.buf.submit(newer,2,move)
        with self.assertRaises(Replan):self.buf.submit(newer,2,dict(action='click'))
        self.buf.finish(2)
        await self.drain()
        self.assertEqual([r['action']['x'] for r in self.s.history],[20,40])

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    async def test_newer_move_checks_every_intervening_input(self):
        views=[]
        for _ in range(3):
            self.begin()
            views.append(self.v)
        for i in (1,2):
            self.buf.submit(views[i-1],i,parse(f'move{i}0,20')[0])
            self.buf.finish(i)
            await self.drain()
        first=self.s.history[0]
        move=parse('move30,40')[0]
        for op in ('click','button_down','key','release'):
            with patch.dict(first['action'],action=op),self.assertRaises(Replan):
                self.buf.submit(self.v,3,move)
        for fields in (dict(status='interrupted'),dict(continuation=True),dict(code='user_input')):
            with patch.dict(first,fields),self.assertRaises(Replan):
                self.buf.submit(self.v,3,move)
        for fields in (dict(frame=self.v.source),dict(turn=4),dict(input_step=99)):
            with patch.dict(self.s.proposals.rows[0],fields),self.assertRaises(Replan):
                self.buf.submit(self.v,3,move)
        with self.assertRaisesRegex(Replan,'same pointer'):
            self.buf.submit(self.v,3,parse('move10,20')[0])
        self.buf.submit(self.v,3,move)
        with self.assertRaises(Replan):self.buf.submit(self.v,3,dict(action='click'))
        self.buf.finish(3)
        await self.drain()
        self.assertEqual([r['action']['x'] for r in self.s.history],[10,20,30])

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    @patch.dict(os.environ,SKYDIVE_REPLACE_QUEUED_MOVE='0')
    async def test_newer_move_failure_after_earlier_ack(self):
        views=[]
        for _ in range(3):
            self.begin()
            views.append(self.v)
        self.buf.submit(views[0],1,parse('move10,10')[0])
        self.buf.finish(1)
        await self.drain()
        with patch('watch.send',side_effect=RuntimeError('failed movement')) as send:
            self.buf.submit(views[1],2,parse('move20,20')[0])
            self.buf.finish(2)
            self.submit('move30,30')
            await self.drain()
            send.assert_awaited_once()
        self.assertEqual(self.s.history[-1]['status'],'superseded')

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    async def test_newer_move_respects_intervention(self):
        self.begin()
        older=self.v
        self.begin()
        self.buf.submit(older,1,parse('move20,20')[0])
        self.buf.finish(1)
        await self.drain()
        await self.s.user_input('all')
        with self.assertRaisesRegex(Replan,'NACK user-input scope=all'):
            self.buf.submit(self.v,2,parse('move40,40')[0])
        self.assertEqual(len(self.s.history),1)

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    @patch.dict(os.environ,SKYDIVE_REPLACE_QUEUED_MOVE='0')
    async def test_newer_move_waits_for_success(self):
        for case in ('success','failure','interrupted','queued'):
            with self.subTest(case=case):
                started,finish=asyncio.Event(),asyncio.Event()
                dispatched=[]
                async def send(s,act,record,ready):
                    dispatched.append(act['x'])
                    record['status']='in flight'
                    if act['x']==20:
                        started.set()
                        await finish.wait()
                        if case=='failure':raise RuntimeError('failed movement')
                with patch('watch.send',send):
                    self.begin()
                    older=self.v
                    self.begin()
                    self.buf.submit(older,self.turn-1,parse('move20,20')[0])
                    self.buf.finish(self.turn-1)
                    if case!='queued':await asyncio.wait_for(started.wait(),1)
                    self.submit('move40,40')
                    self.assertEqual(self.s.history[-1]['status'],'queued')
                    self.assertNotIn(40,dispatched)
                    if case=='interrupted':await self.s.user_input('all')
                    finish.set()
                    await self.drain()
                    expected={'failure':'superseded','interrupted':'interrupted'}.get(case,'ACK')
                    self.assertEqual(self.s.history[-1]['status'],expected)
                    self.assertEqual(dispatched,[20,40] if expected=='ACK' else [20])

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1')
    @patch.dict(os.environ,SKYDIVE_REPLACE_QUEUED_MOVE='1')
    async def test_replace_queued_move_interrupted(self):
        self.begin()
        older=self.v
        self.begin()
        self.buf.submit(older,1,parse('move20,20')[0])
        self.buf.finish(1)
        self.submit('move40,40')
        await self.s.user_input('all')
        await self.drain()
        self.assertEqual([r['status'] for r in self.s.history],['superseded','interrupted'])
        self.page.mouse.move.assert_not_awaited()

    @patch.dict(os.environ,SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1',SKYDIVE_REPLACE_QUEUED_MOVE='1')
    async def test_browser_move_queued_before_receipt(self):
        from isolated_browser import worker_browser
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                s=self.s
                s.p=await browser.new_page(viewport=dict(width=1000,height=1000))
                await s.p.context.set_offline(True)
                await s.p.set_content('<script>window.xs=[];onmousemove=e=>xs.push(e.clientX)</script>')
                self.begin()
                older=self.v
                self.begin()
                move=s.p.mouse.move
                async def dispatch(x,y):
                    if x==345:
                        self.submit('move435,908')
                        self.assertEqual([r['status'] for r in s.history],['in flight','queued'])
                    await move(x,y)
                with patch.object(s.p.mouse,'move',dispatch):
                    self.buf.submit(older,1,parse('move345,908')[0])
                    self.buf.finish(1)
                    await self.drain()
                self.assertEqual(await s.p.evaluate('xs'),[345,435])
                self.assertEqual([r['status'] for r in s.history],['ACK','ACK'])
                self.assertLessEqual(s.history[0]['receipt_ms'],s.history[1]['start_ms'])
                # Both arrive before the worker gets a turn. A rejected proposal must
                # leave the original intact, then the valid move can replace it.
                self.begin()
                older=self.v
                self.begin()
                self.buf.submit(older,3,parse('move500,908')[0])
                self.buf.finish(3)
                with self.assertRaises(Replan):self.submit('move500,908')
                self.assertEqual(s.history[-1]['status'],'queued')
                self.submit('move600,908')
                await self.drain()
                self.assertEqual(await s.p.evaluate('xs'),[345,435,600])
                self.assertEqual([r['status'] for r in s.history[-2:]],['superseded','ACK'])
                self.assertNotIn('start_ms',s.history[-2])
            finally:await browser.close()

    @patch('watch.VIEW',SCREEN)  # Model pixels equal browser pixels here.
    async def test_browser_stream_drag_delivery(self):
        from test_parallel_dsl import Transport
        from isolated_browser import worker_browser
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                s=self.s
                s.p=await browser.new_page(viewport=dict(width=1000,height=1000))
                await s.p.context.set_offline(True)
                await s.p.set_content("""<script>window.events=[]
                    for(const k of ['mousedown','mouseup'])addEventListener(k,e=>
                        events.push([k,e.clientX,e.clientY,e.buttons]))</script>""")
                self.begin()
                self.v.accept=lambda i,act:self.buf.submit(self.v,i,act)
                self.v.input_buffer=self.buf
                for overlap in (True,False):
                    before=AsyncMock(return_value=False) if overlap else None
                    lines=[]
                    expected=[]
                    for y in range(100,160,10):
                        lines.extend([f'move200,{y}','drag',f'move240,{y}','release'])
                        expected.extend([['mousedown',200,y,1],['mouseup',240,y,0]])
                    await asyncio.wait_for(Transport().run_stream('\n'.join(lines),
                        session=self.v,before=before),4)
                    self.buf.finish(self.turn)
                    await self.drain()
                    self.assertEqual(await s.p.evaluate('events.splice(0)'),expected)
                    self.assertFalse(s.held)
                    self.assertEqual([r['command'] for r in s.history[-len(lines):]],lines)
                    self.assertTrue(all(r['status']=='ACK' for r in s.history))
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

    @patch.dict(os.environ,QWEN_DSL='1',QWEN_OBSERVE='1',QWEN_HELD_BUTTONS='1')
    async def test_hybrid_buttons_at_capture(self):
        from freefall_input import skydive_input
        self.begin()
        old=self.capture()
        self.buf.submit(self.v,self.turn,dict(action='button_down',button='left'))
        self.buf.finish(self.turn)
        await self.drain()
        self.assertEqual(self.request(old)['latest']['held_buttons'],[])
        self.assertEqual(self.request()['latest']['held_buttons'],['left'])
        self.buf.submit(self.v,self.turn,dict(action='button_down',button='right'))
        self.buf.finish(self.turn)
        await self.drain()
        self.assertEqual(self.request()['latest']['held_buttons'],['left','right'])
        self.buf.submit(self.v,self.turn,dict(action='release'))
        self.buf.finish(self.turn)
        await self.drain()
        self.assertEqual(self.request()['latest']['held_buttons'],[])
        for flag in ('QWEN_DSL','QWEN_OBSERVE','QWEN_HELD_BUTTONS'):
            with patch.dict(os.environ,{flag:'0'}):
                self.assertNotIn('held_buttons',skydive_input(dict(latest=old.obs))['latest'])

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

    @patch.dict(os.environ,SKYDIVE_APPEND_HISTORY='1',SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NO_WAIT='1',SKYDIVE_ADAPTIVE='1')
    async def test_changed_target_is_reported_as_stale_context(self):
        s=self.s
        s.reactive=True
        self.begin()
        async def authorize(approach):
            s.timeline.last_major=approach.checked+1
            approach.check(final=True)
            approach.closed=True
            return False
        with patch('redirect.changed_target',return_value=True),patch('redirect.pixels'),\
             patch('redirect.Approach.authorize',authorize),patch.object(s,'feedback'),\
             patch.object(s,'frames',[SimpleNamespace(n=2,at=0)]),patch.object(s,'effects'):
            s.feedback.sources={k:SimpleNamespace(n=1,finished=0) for k in range(1,9)}
            self.submit('move40,60\nclick\nmove70,80\ndrag\nmove90,95\nrelease\n')
            await self.drain()
        self.page.mouse.down.assert_not_awaited()
        self.assertEqual([r['status'] for r in s.history],['ACK']+['superseded']*(len(s.history)-1))
        s.reactive=False
        meta=self.request()
        self.assertEqual(meta['command_results'][0],dict(command='click',status='skipped',code='stale_context'))
        self.assertEqual({(r['status'],r['code']) for r in meta['command_results']},{('skipped','stale_context')})
        w,h=meta['latest']['screen']  # the image the model sees, smaller than the 1000 wide page
        self.assertLess(w,1000)
        self.assertEqual(meta['withheld_inputs'],[dict(target=dict(action='click',x=round(40*w/1000),y=round(60*h/1000)),
            reason='the target looked different from the screen you saw')])
        self.assertEqual(len(meta['confirmed_commands']),1)
        self.turn-=1
        self.assertEqual(self.request()['command_results'],meta['command_results'])  # the same request again
        later=self.request()
        self.assertNotIn('command_results',later)
        self.assertNotIn('withheld_inputs',later)
        self.assertEqual(len(later['confirmed_commands']),1)

    async def test_text_presses_keys_and_still_writes_other_letters(self):
        from playwright.async_api import async_playwright
        from mouse import send
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='chrome',headless=True)
            page=await browser.new_page()
            await page.set_content('<input autofocus><script>keys="";onkeydown=e=>keys+=e.key</script>')
            await page.focus('input')
            self.s.p=page
            ready=asyncio.get_running_loop().create_future
            for value in ('4a','\uac00'):await send(self.s,dict(action='type',value=value),dict(step=1),ready())
            self.assertEqual(await page.input_value('input'),'4a\uac00')
            self.assertEqual((await page.evaluate('keys'))[:2],'4a')
            await browser.close()
        self.s.p=self.page
        self.s.held_keys={'Control':None}
        await send(self.s,dict(action='type',value='a'),dict(step=2),ready())
        self.page.keyboard.insert_text.assert_awaited_once_with('a')
        self.s.held_keys={}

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
