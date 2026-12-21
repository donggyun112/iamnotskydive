import asyncio
import json
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from parallel_dsl import CONTRACT, Lines, command
from integrated_stream import compact_contract
from incremental import Buffer
from rolling import check_overlap, result_frame, run
from scheduling import Replan
from wire import post
from watch import Session


class Commands(unittest.TestCase):
    @patch.dict('os.environ',PARALLEL_DSL='1',COMMAND_JSONL='1')
    def test_jsonl_chunked_input_preserves_action_and_prediction(self):
        self.assertIn('JSONL',compact_contract())
        parser=Lines()
        prediction=dict(expected='line',unchanged='border')
        drag=dict(command('drag 1,2 3,4 along_path'),prediction=prediction)
        line=json.dumps(drag)
        self.assertEqual(list(parser.feed('{"action":"plan","value":"next"}\n'+line[:20])),[])
        self.assertEqual(list(parser.feed(line[20:]+'\n{"action":"move","x":5,')),[drag])
        self.assertEqual(list(parser.feed('"y":6}\n')),[command('move5,6')])
        parser.finish()
        self.assertEqual(parser.plan,['next'])
        for invalid in (dict(drag,x=True),dict(drag,y=1001),dict(drag,independent=True),
                        dict(drag,prediction={}),dict(action='blocked'),dict(action='key',value='garbage')):
            with self.assertRaises(ValueError):list(Lines().feed(json.dumps(invalid)+'\n'))
        with self.assertRaises(ValueError):list(Lines().feed('click 1,2\n'))

    def test_text_turns_keep_raw_output_and_only_current_image(self):
        from conversation import Conversation,fingerprint
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',FREEFALL_INPUT='1',INTEGRATED='1',ROLLING_TRIAL='0'):
            chat=Conversation(tmp,CONTRACT,'draw',None)
            state=dict(goal='draw',asset=None,history=[],receipts_before_capture=0,
                       fact_history=True,parallel_dsl=True,latest={},latest_frame=1)
            for i in range(1,4):
                (Path(tmp)/f'frame-{i}.jpg').write_bytes(bytes([i]))
            first=chat.prepare(1,state)
            raw='expect line | border\nclick 1,2\n'
            obj=dict(choices=[dict(message=dict(content='committed'))],stream_text=raw)
            chat.finish(1,state,first,obj,0,1)
            messages=chat.prepare(2,dict(state,latest_frame=3))['messages']
            self.assertEqual([m['role'] for m in messages],['system','user','assistant','user'])
            self.assertEqual(messages[1]['content'],[p for p in first['messages'][1]['content'] if p['type']=='text'])
            self.assertEqual(messages[2]['content'],raw)
            self.assertEqual(fingerprint(messages[:-1]),chat.data['turns'][0]['next_prefix'])
            self.assertEqual(sum(p['type']=='image_url' for m in messages if m['role']=='user' for p in m['content']),1)
            self.assertTrue(messages[-1]['content'][1]['image_url']['url'].endswith('Aw=='))
            self.assertEqual(chat.data['turns'][0]['user']['content'][1]['type'],'image_url')

    def test_motion_is_normalized_and_stale_frames_are_ignored(self):
        import base64
        import cv2 as cv
        import numpy as np
        from visual_control import motion_cues
        def frame(at,x,y):
            img=np.zeros((400,800),np.uint8)
            cv.circle(img,(x,y),9,255,-1)
            return SimpleNamespace(at=at,pic=base64.b64encode(cv.imencode('.png',img)[1]))
        a,b=frame(0,200,140),frame(.2,216,132)
        cues=motion_cues([a,b],b)
        self.assertTrue(cues)
        np.testing.assert_allclose(cues[0]['velocity'],[100,-100],atol=5)
        self.assertEqual(motion_cues([a],frame(.2,200,140)),[])
        self.assertEqual(motion_cues([a],frame(.5,216,132)),[])

    def test_recent_results_keep_pending_and_local_history(self):
        from freefall_input import current
        rows=[dict(step=i) for i in range(16)]
        journal=[dict(event='effect_mismatch',step=i) for i in (1,8)]
        state=dict(history=rows,receipts_before_capture=14,journal=journal,journal_seq=2)
        view=current(dict(state,parallel_dsl=True))
        self.assertEqual(view['history'],rows[2:])
        self.assertNotIn('recent_effect_mismatches',view)
        self.assertEqual(len(journal),2)
        self.assertNotIn('journal',view)
        self.assertNotIn('journal_seq',view)
        self.assertEqual(current(state)['history'],rows)
        self.assertEqual(len(rows),16)

    def test_session_contract(self):
        with patch.dict('os.environ',PARALLEL_DSL='1'):
            self.assertEqual(compact_contract(),CONTRACT)
        with patch.dict('os.environ',PARALLEL_DSL='0'):
            self.assertNotEqual(compact_contract(),CONTRACT)

    def test_withheld_target_survives_plan_only_turn_until_input(self):
        from freefall_input import current
        from proposal_log import Proposals
        proposals=Proposals()
        s=SimpleNamespace(log=Mock())
        target=command('click 380,35')
        def snapshot():
            state=dict(history=[],receipts_before_capture=0,parallel_dsl=True,
                       future_plan=['retry'],feedback_since=3)
            proposals.snapshot(state)
            return current(state)
        proposals.add(s,1,target,'withheld','cycle')
        self.assertEqual(snapshot()['future_plan'],['retry'])
        proposals.add(s,2,target,'withheld','cycle')
        view=snapshot()
        self.assertEqual(view['feedback'],[])
        self.assertEqual(view['withheld_inputs'],[dict(target=target,count=2,reason='cycle')])
        self.assertEqual(view['future_plan'],[])
        proposals.add(s,4,command('click 100,50'),'queued',step=1)
        self.assertNotIn('withheld_inputs',snapshot())

    def test_review_rejects_inflight_dsl_without_cancelling_queue(self):
        for signal in ('cycle_frame','mismatch_frame'):
            s=SimpleNamespace(history=[dict(status='queued')],log=Mock())
            buf=Buffer(s)
            view=SimpleNamespace(parallel_dsl=True,source=1)
            self.assertFalse(buf.stale_dsl(view))
            setattr(s,signal,2)
            self.assertTrue(buf.stale_dsl(view))
            with self.assertRaises(Replan):buf.submit(view,1,dict(action='done'))
            if signal=='mismatch_frame':
                with self.assertRaises(Replan):buf.submit(view,1,command('move100,200'))
            buf.update(view,1,['stale plan'])
            self.assertEqual(buf.plan,[])
            self.assertEqual(s.history,[dict(status='queued')])
            self.assertFalse(buf.stale_dsl(SimpleNamespace(parallel_dsl=False)))
            view.source=2
            self.assertFalse(buf.stale_dsl(view))
            s.stop=False
            view.prior,view.count=1,0
            buf.update(view,2,['fresh plan'])
            self.assertEqual(buf.plan,['fresh plan'])

    def test_rejected_click_does_not_discard_parallel_path(self):
        s=SimpleNamespace(history=[],cycle_frame=1034,log=Mock(),stop=None,accept=Mock())
        buf=Buffer(s)
        buf.last=75
        v=SimpleNamespace(parallel_dsl=True,source=1030,source_view=None,boundary=0,prior=0,
                          count=0,decision=None,criteria=[],intent_source=None,request_attempt=76,detail=None)
        path=command('path linear 250,350 500,200 750,350 250,350')
        buf.submit(v,76,path)
        s.accept.assert_called_once_with(76,path)

    def test_removed_prefixes_rejected_before_input(self):
        for prefix in ('see', 'see:', 'do', 'do:'):
            with self.subTest(prefix=prefix):
                parser=Lines()
                self.assertEqual(list(parser.feed(prefix+' target')),[])
                with self.assertRaises(ValueError):
                    list(parser.feed('\nclick 1,2\n'))
                self.assertEqual(parser.count,0)

    def test_expect_applies_to_one_command_and_stays_local(self):
        from prediction import batch
        from freefall_input import current,dsl_input
        parser=Lines()
        self.assertEqual(list(parser.feed('expect link | old')),[])
        first,second=parser.feed(' marks\ndrag 1,2 3,4 along_path\nclick 20,30\n')
        parser.finish()
        self.assertEqual(first['prediction'],dict(expected='link',unchanged='old marks'))
        self.assertNotIn('prediction',second)
        row=dict(step=1,proposal_id='P1',action=first,status='ACK',visual_result={'changed_pixels':20})
        view=current(dict(parallel_dsl=True,history=[row],receipts_before_capture=1,
                          observed_predictions=batch([row],0,1,9)))
        self.assertEqual(view['observed_predictions'],[])
        sent=dsl_input(dict(execution_history=view['history']))
        self.assertEqual(sent['execution_history'][0]['action'],dict(action='drag',x=1,y=2,toX=3,toY=4))
        self.assertNotIn('prediction',sent['execution_history'][0]['action'])
        self.assertNotIn('visual_result',sent['execution_history'][0])
        self.assertIn('prediction',row['action'])
        self.assertEqual(row['visual_result']['changed_pixels'],20)

    def test_compact_input_preserves_changes_and_failures(self):
        from freefall_input import dsl_input
        start=dict(cursor=[1,2],left_down=False,running=None,finished=0,accepted=0)
        meta=dict(goal='draw',capture_ms=0,current_ms=10,latest=dict(start,screen=[1000,1000],after_capture=start),
                  executor_now=start,feedback=[dict(status='withheld',reason='changed')],future_plan=[],
                  last_gesture={'step':1},situation='duplicate',parallel_dsl=True)
        sent=dsl_input(meta)
        self.assertEqual(set(sent),{'goal','capture_ms','current_ms','latest','feedback'})
        self.assertNotIn('after_capture',sent['latest'])
        meta['latest']['after_capture']=dict(start,left_down=True)
        meta.update(inputs_unfinished_at_capture=[1],future_plan=['check'])
        sent=dsl_input(meta)
        self.assertTrue(sent['latest']['after_capture']['left_down'])
        self.assertEqual(sent['executor_now'],start)
        self.assertEqual(sent['inputs_unfinished_at_capture'],[1])
        self.assertEqual(sent['future_plan'],['check'])

    def test_invalid_expect_never_dispatches(self):
        for text in ('expect a','expect | b','expect a |','expect a | b | c','expect a | b',
                     'expect a | b\nexpect c | d','expect a | b\ndone ok','expect a | b\ninspect 1,2'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parser=Lines()
                self.assertEqual(list(parser.feed(text+'\n')),[])
                parser.finish()

    def test_incremental_pointer(self):
        parser=Lines()
        self.assertEqual(list(parser.feed('move12,3')),[])
        first,=parser.feed('4\ncli')
        rest=list(parser.feed('ck\nmove1,2\ndrag\nmove3,4\nmove5,6\nrelease\nplan check position\n'))
        parser.finish()
        self.assertEqual(first['y'],34)
        self.assertEqual(rest[0],dict(action='click',x=12,y=34))
        self.assertEqual([a['action'] for a in rest],['click','move','down','move','move','up'])
        self.assertEqual(parser.plan,['check position'])

    def test_no_interleaving_and_interrupted_release(self):
        s=SimpleNamespace(history=[],stop=None,log=Mock(),proposals=Mock(),finished=0)
        s.enqueue=lambda act:s.history.append(dict(action=act,status='queued'))
        def accept(i,act):
            s.enqueue(act)
            s.count+=1
        s.accept=accept
        buf=Buffer(s)
        v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                          count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
        parser=Lines()
        for act in parser.feed('move1,2\ndrag\nmove3,4\n'):buf.submit(v,1,act)
        with self.assertRaises(Replan):buf.submit(v,2,command('move9,9'))
        with self.assertRaises(ValueError):parser.finish()
        buf.finish(2)
        self.assertEqual(buf.owner,1)
        buf.finish(1)
        buf.finish(1)
        self.assertEqual([r['action']['action'] for r in s.history],['move','down','move','up'])
        self.assertIsNone(buf.owner)

    def test_bad_lines(self):
        for line in ['plan next\nblocked stop','plan next\nwait','plan next\nplan more',
                     'move1,2\nplan next\nclick','move1,2\ndrag\nplan next']:
            with self.subTest(line=line), self.assertRaises(ValueError):
                list(Lines().feed(line+'\n'))
        for line in ('move300,750','move 300 750','moveX 300, Y 750'):
            self.assertEqual(command(line),dict(action='move',x=300,y=750))
        for line in ['click 1001,0','key BAD','drag 1,2 3,4 wrong','path linear 0,0',
                     'moveX 300, Y 1001','move 20 30 40','move 300,400 and click',
                     'done','wait\nclick 1,2','done ok\nclick 1,2','click 1,2\ndone ok',
                     'click 1,2\n+ click 3,4','+ click 1,2\nclick 3,4','click','drag','release',
                     'move1,2\ndrag\nclick','move1,2\ndrag\ndrag','move1,2\ndrag\nrelease']:
            with self.subTest(line=line), self.assertRaises(ValueError):
                list(Lines().feed(line+'\n'))


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_fast_move_preserves_held_and_timed_motion(self):
        from mouse import send
        for held,ms,steps in [(False,0,1),(True,0,4),(False,20,5)]:
            pointer=AsyncMock()
            s=SimpleNamespace(p=SimpleNamespace(mouse=pointer),cursor=(0,0),screen=(1000,1000),
                held=held,parallel_dsl=True,started=0,min_move_ms=ms,move_interval_ms=4,log=Mock())
            await send(s,command('move64,0'),dict(step=1),asyncio.get_running_loop().create_future())
            self.assertEqual(pointer.move.await_count,steps)
            self.assertEqual(s.cursor,(64,0))

    async def test_full_screen_inspect_keeps_viewport_and_tracking_grid(self):
        from playwright.async_api import async_playwright
        from isolated_browser import worker_browser
        from temporal import decode
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',PARALLEL_DSL='1',FREEFALL_INPUT='1',INTEGRATED='0'):
            async with async_playwright() as pw:
                browser=await worker_browser(pw)
                page=await browser.new_page(viewport=dict(width=1000,height=1000))
                await page.set_content('<body style="height:200vh"><button style="position:fixed;top:50%">Test</button>')
                await page.evaluate('scrollTo(0,200)')
                s=Session(page,Path(tmp),'test',None)
                self.addCleanup(s.logfile.close)
                s.screen=(1000,1000)
                s.visual_control=True
                sizes=[]
                chat=Mock()
                chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
                chat.finish.return_value=(None,{})
                class Channel:
                    async def post(channel,endpoint,body,i):
                        frame=channel.s.source_view
                        sizes.append(decode((s.out/f'frame-{frame.n}.jpg').read_bytes()).shape[:2])
                        if i in (1,3):
                            channel.s.request_attempt=i
                            with self.assertRaises(Replan):channel.s.accept(i,command('inspect'))
                        elif i==4:s.stop='done'
                        return {},0,0
                s.channel=Channel()
                s.channel.chat=chat
                capture=asyncio.create_task(s.observe())
                try:
                    await asyncio.wait_for(run(s),5)
                finally:
                    s.closing_capture=True
                    await capture
                self.assertEqual(sizes,[(1000,1000),(1500,1500)]*2)
                self.assertTrue(all(f.delta['pixels']==0 for f in s.frames))
                self.assertEqual(s.timeline.last_major,0)
                await page.evaluate('document.body.style.background="black"')
                n=s.frames[-1].n+1
                jpg=await page.screenshot(type='jpeg',quality=78)
                s.timeline.publish(s.timeline.append(n,1000,jpg))
                self.assertEqual(s.timeline.last_major,n)
                self.assertFalse(s.history)
                self.assertEqual(await page.evaluate('[innerWidth,innerHeight,scrollY,document.querySelector("button").getBoundingClientRect().top]'),[1000,1000,200,500])
                await browser.close()

    async def test_done_ends_after_one_request_without_fresh_capture(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',PARALLEL_DSL='1',FREEFALL_INPUT='1',INTEGRATED='0'):
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.compact_progress=True
            s.timeline=SimpleNamespace(committed=1,last_major=0)
            s.frames=[SimpleNamespace(n=1,obs={},finished=0,pic='')]
            s.fresh=AsyncMock()
            chat=Mock()
            chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
            chat.finish.return_value=(None,{})
            class Channel:
                async def post(channel,endpoint,body,i):
                    await self.run_stream('done visible',session=channel.s)
                    return {},0,0
            s.channel=Channel()
            s.channel.chat=chat
            self.assertEqual(await asyncio.wait_for(run(s),1),'done')
            chat.prepare.assert_called_once()
            s.fresh.assert_not_awaited()

    async def test_error_reaches_only_next_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',PARALLEL_DSL='1',FREEFALL_INPUT='1',INTEGRATED='0'):
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.timeline=SimpleNamespace(committed=3)
            s.visual_control=True
            s.detail={'center':[200,300]}
            s.fresh=AsyncMock()
            s.frames=[SimpleNamespace(n=1,obs={},finished=0,pic='')]
            chat=Mock()
            chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
            chat.finish.return_value=(None,{})
            class Channel:
                async def post(self,endpoint,body,i):
                    if i==1:self.s.protocol_error='invalid DSL'
                    if i==3:s.stop='done'
                    else:s.frames.append(SimpleNamespace(n=i+1,obs={},finished=0,pic=''))
                    return {},0,0
            s.channel=Channel()
            s.channel.chat=chat
            await asyncio.wait_for(run(s),1)
            errors=[c.args[1].get('previous_format_error') for c in chat.prepare.call_args_list]
            self.assertEqual(errors,[None,'invalid DSL',None])
            crops=[c.args[1].get('detail_request') for c in chat.prepare.call_args_list]
            self.assertEqual(crops,[{'center':[200,300]},None,None])

    async def test_overlap_starts_early_but_dispatch_waits_for_post_receipt_frame(self):
        s=SimpleNamespace(history=[dict(status='in flight')],finished=0,changed=asyncio.Event(),
                          frames=[SimpleNamespace(n=10,finished=0)],timeline=SimpleNamespace(last_major=0),log=Mock())
        f=await asyncio.wait_for(result_frame(s,9,overlap=True),1)
        v=SimpleNamespace(source=f.n,boundary=f.finished,prior=1)
        task=asyncio.create_task(self.run_stream('click 10,20',before=lambda op:check_overlap(s,v,2,op)))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.finished=1
        s.history[0]['status']='ACK'
        s.frames.append(SimpleNamespace(n=11,finished=0))
        s.changed.set()
        s.changed=asyncio.Event()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.frames.append(SimpleNamespace(n=12,finished=1))
        s.changed.set()
        session=await asyncio.wait_for(task,1)
        session.accept.assert_called_once_with(1,dict(action='click',x=10,y=20,independent=True))
        for status,major in [('ACK',11),('superseded',0),('unconfirmed',0)]:
            s.history[0]['status']=status
            s.timeline.last_major=major
            session=await self.run_stream('click 10,20\nclick 30,40',before=lambda op:check_overlap(s,v,2,op))
            session.accept.assert_not_called()

    async def test_wait_for_capture_after_last_receipt(self):
        s=SimpleNamespace(history=[{},{}],finished=2,changed=asyncio.Event(),
                          frames=[SimpleNamespace(n=10,finished=1)])
        task=asyncio.create_task(result_frame(s,9))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.frames.append(SimpleNamespace(n=11,finished=2))
        s.changed.set()
        self.assertEqual((await asyncio.wait_for(task,1)).n,11)
        s.changed=asyncio.Event()
        task=asyncio.create_task(result_frame(s,11))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.frames.append(SimpleNamespace(n=12,finished=2))
        s.changed.set()
        self.assertEqual((await asyncio.wait_for(task,1)).n,12)

    async def test_overlap_only_on_final_input(self):
        s=SimpleNamespace(history=[{},{}],finished=0,changed=asyncio.Event(),
                          frames=[SimpleNamespace(n=10,finished=0)])
        task=asyncio.create_task(result_frame(s,9,overlap=True))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        s.finished=1
        s.frames.append(SimpleNamespace(n=11,finished=1))
        s.changed.set()
        self.assertEqual((await asyncio.wait_for(task,1)).n,11)

    async def test_overlap_never_finishes_or_dispatches_keyboard_input(self):
        for text in ('done visible','key Enter','text hello','scroll 20'):
            with self.subTest(text=text):
                session=await self.run_stream(text,before=AsyncMock())
                session.accept.assert_not_called()
                session.observe_goal.assert_not_called()

    async def test_stream_backlog_stops_between_gestures(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',INPUT_CAUSALITY='1'):
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.stop=None
            s.parallel_dsl=True
            s.reactive=s.visual_control=False
            v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                              count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
            buf=Buffer(s)
            with self.assertRaisesRegex(Replan,'queued gestures'):
                for act in Lines().feed('move10,20\ndrag\nmove30,40\nrelease\n'*50):
                    buf.submit(v,1,act)
            self.assertEqual(len(s.history),16)
            self.assertFalse(buf.pressed)
            self.assertEqual(s.history[-1]['action']['action'],'up')

    async def test_executor_releases_after_truncated_drag(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ',INPUT_CAUSALITY='1'):
            mouse=AsyncMock()
            s=Session(SimpleNamespace(mouse=mouse),Path(tmp),'test',None)
            s.parallel_dsl=True
            s.fact_history=True
            s.stop=None
            s.screen=(1000,1000)
            s.cursor=(100,100)
            s.reactive=False
            s.visual_control=False
            v=SimpleNamespace(parallel_dsl=True,source=1,source_view=None,boundary=0,prior=0,
                              count=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
            buf=Buffer(s)
            worker=asyncio.create_task(s.execute())
            try:
                for act in Lines().feed('move100,100\nclick\nmove110,110\ndrag\nmove120,120\n'):
                    buf.submit(v,1,act)
                await asyncio.wait_for(s.queue.join(),2)
                self.assertTrue(s.held)
                buf.finish(1)
                await asyncio.wait_for(s.queue.join(),2)
                self.assertFalse(s.held)
                self.assertEqual(mouse.down.await_count,2)
                self.assertEqual(mouse.up.await_count,2)
                self.assertTrue(all(r['status']=='ACK' for r in s.history))
                self.assertTrue(all(0<=r['start_ms']<=r['receipt_ms'] for r in s.history))
            finally:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
                s.logfile.close()

    async def run_stream(self,text,finish='stop',error=None,session=None,before=None):
        async def reply(req):
            await req.extensions['trace']('http11.send_request_body.complete',{})
            choices=[dict(delta=dict(content=text)),dict(delta={},finish_reason=finish)]
            data=''.join('data: '+json.dumps(dict(choices=[c]))+'\n\n' for c in choices)
            return httpx.Response(200,text=data+'data: [DONE]\n\n')
        s=session or SimpleNamespace(compact_progress=True,parallel_dsl=True,log=Mock(),accept=Mock(side_effect=error),observe_goal=Mock(),
                          goal='test',decision=None)
        with patch.dict('os.environ',PARALLEL_DSL='1',DRAIN_REPLAN='1'):
            async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
                channel=SimpleNamespace(s=s,http=client,attempt=1,chat=SimpleNamespace(integrated=True),before_input=before)
                await post(channel,'https://example.invalid/test',dict(messages=[]),1)
        return s

    async def test_blocked_cannot_end_dsl_session(self):
        self.assertNotIn('blocked',CONTRACT)
        s=await self.run_stream('blocked The requested image-editing app is not available.')
        s.accept.assert_not_called()
        self.assertTrue(s.protocol_error)
        s.observe_goal.assert_not_called()

    async def test_rejected_sequence_stops_stream(self):
        s=await self.run_stream('move20,40\nclick\nmove30,50\ndrag\nmove90,90\nrelease',
                                error=[None,Replan('target changed')])
        self.assertEqual(s.accept.call_count,2)
        s.log.assert_any_call('dsl_interrupted',step=1,attempt=1,reason='target changed')

    async def test_prediction_cannot_bypass_repeat_guard(self):
        s=await self.run_stream(''.join(f'expect change {i} | rest\nclick 1,2\n' for i in range(4)))
        self.assertEqual(s.accept.call_count,3)
        self.assertIn('Repeated identical command',s.protocol_error)

    async def test_leading_plan_survives_gesture_limit(self):
        s=await self.run_stream('drag 20,40 50,60 along_path')
        s.accept.assert_called_once_with(1,command('drag 20,40 50,60 along_path'))
        s.observe_goal.assert_not_called()
        s=await self.run_stream('plan check target')
        s.accept.assert_not_called()
        self.assertTrue(s.plan_only)
        s=await self.run_stream('plan check target\nmove20,40\nclick')
        self.assertFalse(getattr(s,'plan_only',False))
        self.assertEqual(s.future,['check target'])
        self.assertEqual(s.accept.call_count,2)
        s=await self.run_stream('plan check target\nmove20,40\nclick',
                                error=[None,Replan('queued gestures')])
        self.assertEqual(s.future,['check target'])
        s=await self.run_stream('Here is a command\nmove20,40\nclick')
        s.accept.assert_not_called()
        self.assertIn('DSL',s.protocol_error)

    async def test_flush_only_complete_lines(self):
        s=await self.run_stream('move20,40\nclick')
        self.assertEqual(s.accept.call_count,2)
        s=await self.run_stream('move20,40\nmove50,6','length')
        self.assertEqual(s.accept.call_count,1)
        self.assertIn('incomplete',s.protocol_error)

    async def test_done_with_optional_plan_finishes_directly(self):
        for prefix in ('','plan verify\n'):
            s=await self.run_stream(prefix+'done visible')
            s.accept.assert_called_once_with(1,dict(action='done',intent='visible'))
            self.assertFalse(hasattr(s,'future'))
            self.assertFalse(hasattr(s,'plan_only'))
            s.observe_goal.assert_called_once()
        for text,finish in [('done visible\nclick 1,2','stop'),('done visible\n','length'),
                            ('see ok\ndone visible','stop'),('do x\ndone visible','stop')]:
            s=await self.run_stream(text,finish)
            s.observe_goal.assert_not_called()
            s.accept.assert_not_called()
            self.assertTrue(s.protocol_error)

    @patch.dict('os.environ',COMMAND_JSONL='1')
    async def test_jsonl_stream_wait_and_done(self):
        s=await self.run_stream('{"action":"wait"}')
        s.accept.assert_not_called()
        s=await self.run_stream('{"action":"click","x":1,"y":2}\n{"action":"inspect"}')
        self.assertEqual([c.args[1] for c in s.accept.call_args_list],[command('click 1,2'),command('inspect')])
        s=await self.run_stream('{"action":"done","evidence":"visible"}')
        s.accept.assert_called_once_with(1,dict(action='done',intent='visible'))
        s=await self.run_stream('{"action":"done","evidence":"visible"}','length')
        s.accept.assert_not_called()

    async def test_terminal_and_wait(self):
        s=await self.run_stream('click 40,50\nplan: recheck')
        self.assertEqual(s.future,['recheck'])
        self.assertEqual(s.accept.call_count,1)
        s=await self.run_stream('wait')
        s.accept.assert_not_called()
        s=await self.run_stream('done all visible')
        s.observe_goal.assert_called_once()
        s.accept.assert_called_once_with(1,dict(action='done',intent='all visible'))
        s=await self.run_stream('done all visible\nclick 20,40')
        s.accept.assert_not_called()
