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
    @patch.dict('os.environ',SKYDIVE_ACCUMULATE_IMAGES='full')
    def test_image_history_is_append_only(self):
        from freefall_input import visual_history
        turns=[]
        previous=[]
        for i in range(5):
            user=dict(role='user',content=[dict(type='image_url',image_url={'url':str(j)}) for j in (2*i,2*i+1)])
            reply=dict(role='assistant',content='move10,20' if i%2 else '')
            request=visual_history(turns,user)+[user]
            self.assertEqual(request[:len(previous)],previous)
            self.assertEqual(sum(len(m['content']) for m in request if m['role']=='user'),2*(i+1))
            self.assertEqual([m['content'] for m in request if m['role']=='assistant'],['move10,20']*(i//2))
            turns.append(dict(user=user,assistant=reply))
            previous=request

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',QWEN_JSON='1',QWEN_E='1',QWEN_DSL='0')
    def test_qwen_e(self):
        from freefall_input import build
        from operator_prompt import compose
        system=compose(compact_contract())[0]
        self.assertIn('real newline',system)
        def user(n):
            return dict(role='user',content=[dict(type='text',text=str(n))])
        chat=Mock(data=dict(turns=[dict(user=user(n),assistant=dict(role='assistant',content='old')) for n in (1,2)]))
        chat.observation_message.return_value=user(3)
        messages=[dict(role='system',content=system),user(3)]
        with patch('integrated_stream.prepare',return_value=dict(messages=messages)),patch('freefall_input.current',return_value={}):
            body=build(chat,3,dict(parallel_dsl=True))
        self.assertEqual(messages[1:],[user(2),user(3)])
        self.assertEqual([body[k] for k in ('temperature','top_p','top_k','min_p','presence_penalty','repetition_penalty')],[0.7,0.8,20,0,1.5,1])
        with patch.dict('os.environ',QWEN_E='0'):
            self.assertNotIn('real newline',compose(compact_contract())[0])

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',QWEN_JSON='1')
    def test_json_uses_terra_instructions_and_actions(self):
        prompt=compact_contract()
        with patch.dict('os.environ',QWEN_JSON='0'):
            terra=compact_contract()
        for start,end in [('only for a new','no input is pending'),('Use short names',None)]:
            self.assertIn(terra[terra.index(start):terra.index(end) if end else None],prompt)
        self.assertNotIn('move<column>',prompt)
        parser=Lines()
        for obj,expected in [
            (dict(action='hold',value='Shift'),dict(action='hold',value='Shift')),
            (dict(action='drag',button='right'),dict(action='button_down',button='right')),
            (dict(action='sleep'),dict(action='sleep',ms=32)),
            (dict(action='sleep',ms=12.5),dict(action='sleep',ms=12.5)),
            (dict(action='wait',deadline_ms=2500),dict(action='wait_until',deadline_ms=2500)),
        ]:
            self.assertEqual(list(parser.feed(json.dumps(obj)+'\n')),[expected])
        for op,value,verb in [('memo','list','list'),('history','items','items')]:
            parser=Lines()
            list(parser.feed(json.dumps(dict(action=op,value=value))+'\n'))
            self.assertEqual(parser.terminal['verb'],verb)

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',QWEN_JSON='1')
    def test_pixel_json_stream(self):
        self.assertIn('JSON only',compact_contract())
        parser=Lines((1376,890))
        self.assertEqual(list(parser.feed('{"action":"move","x":1200,')),[])
        self.assertEqual(list(parser.feed('"y":456}\n{"action":"click"}\n')),[
            dict(action='move',x=1200,y=456,image_size=[1376,890]),dict(action='click')])
        self.assertEqual([a['action'] for a in parser.feed('{"action":"drag"}\n{"action":"release"}\n')],['button_down','release'])
        parser.finish()
        for bad in ['move10,20','{"action":"click","x":0,"y":0}']:
            with self.assertRaises(ValueError):list(Lines((1376,890)).feed(bad+'\n'))

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',
                QWEN_DSL='1',QWEN_OBSERVE='1',QWEN_BATCH='1')
    def test_batch_rule_only_for_qwen_hybrid(self):
        rule='Combine independent actions whose targets are visible in this reply.'
        self.assertIn(rule,compact_contract())
        for flag in ('QWEN_DSL','QWEN_OBSERVE','QWEN_BATCH'):
            with patch.dict('os.environ',{flag:'0'}):
                self.assertNotIn(rule,compact_contract())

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

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',FREEFALL_INPUT='1',
                SKYDIVE_EARLY_OBSERVE='1',SKYDIVE_REQUEST_OVERLAP='0',INTEGRATED='1',ROLLING_TRIAL='0')
    def test_early_observe_scopes_withheld_feedback(self):
        from conversation import Conversation
        from proposal_log import Proposals
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'frame-1.jpg').write_bytes(b'image')
            state=dict(goal='draw',asset=None,history=[],receipts_before_capture=0,feedback_since=1,
                       fact_history=True,parallel_dsl=True,latest={},latest_frame=1)
            proposals=Proposals()
            proposals.add(SimpleNamespace(log=Mock()),1,dict(action='move',x=10,y=20),'withheld','changed')
            proposals.snapshot(state)
            def request(**fields):
                body=Conversation(tmp,CONTRACT,'draw',None).prepare(1,dict(state,**fields))
                parts=body['messages'][-1]['content']
                return json.loads(parts[0]['text']),parts[-1]['text']
            meta,text=request()
            self.assertEqual(meta['withheld_inputs'][0]['target']['x'],10)
            self.assertNotIn('Do not retry',text)
            meta,text=request(feedback_since=2)
            self.assertNotIn('withheld_inputs',meta)
            self.assertIn('No input is pending',text)
            row=dict(step=1,action=dict(action='move'),status='queued')
            meta,text=request(history=[row],inputs_unfinished_at_capture=[1])
            self.assertEqual((meta['pending_at_capture'],meta['pending_now']),(1,1))
            meta,text=request(history=[dict(row,status='ACK',start_ms=3)],inputs_unfinished_at_capture=[1])
            self.assertEqual((meta['pending_at_capture'],meta['pending_now']),(1,0))
            self.assertIn('predate',text)
            self.assertIn('User input may have interrupted',request(user_input=[dict(scope='all')])[1])
            with patch.dict('os.environ',SKYDIVE_EARLY_OBSERVE='0'):
                meta,text=request(feedback_since=2)
                self.assertNotIn('pending_now',meta)
                self.assertIn('Do not retry',text)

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
    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',INTEGRATED='1',
                ROLLING_TRIAL='1',FREEFALL_INPUT='1',SKYDIVE_ACCUMULATE_IMAGES='latest',
                FACT_HISTORY='1',DECISION_HISTORY='1',QWEN_E='0',QWEN_JSON='0')
    async def test_latest_adds_one_image_after_empty_reply(self):
        from conversation import Conversation
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.timeline=SimpleNamespace(committed=5)
            def capture(n):
                s.frames.append(SimpleNamespace(n=n,obs={'cursor':[0,0]},finished=0,
                                                pic='YQ==',at=s.started+n))
            capture(1)
            requests=[]
            class Channel:
                async def post(channel,endpoint,body,i):
                    requests.append(body['messages'])
                    if i==3:s.stop='done'
                    else:
                        capture(2*i)
                        capture(2*i+1)
                    return dict(choices=[dict(message=dict(content=''))]),0,0
            s.channel=Channel()
            s.channel.chat=Conversation(s.out,'system',s.goal,None)
            await asyncio.wait_for(run(s),1)
            self.assertIsNone(s.action_window)
            self.assertEqual([t['metrics']['frame'] for t in s.channel.chat.data['turns']],[1,3,5])
            for i,msgs in enumerate(requests,1):
                self.assertEqual(len(msgs),i+1)
                self.assertEqual(sum(p['type']=='image_url' for p in msgs[-1]['content']),1)
                if i>1:self.assertEqual(msgs[:-1],requests[i-2])

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',PARALLEL_DSL='1',QWEN_JSON='0',
                ROLLING_TRIAL='1',SKYDIVE_LINE_TIMEOUT='1',SKYDIVE_REQUEST_OVERLAP='0',FREEFALL_INPUT='1')
    async def test_line_timeout_skips_partial_and_uses_new_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.timeline=SimpleNamespace(committed=2)
            def capture(n):
                s.frames.append(SimpleNamespace(n=n,obs={'cursor':[0,0]},finished=0,pic=''))
            capture(1)
            chat=Mock()
            chat.prepare.return_value=dict(model='openai/gpt-6.1-terra',messages=[{'content':[{'text':'test'}]}])
            chat.finish.return_value=(None,{})
            class Channel:
                async def post(channel,endpoint,body,i):
                    if i==1:
                        capture(2)
                        channel.line_deadline.reschedule(asyncio.get_running_loop().time())
                        await asyncio.sleep(0)
                    s.stop='done'
                    return {},0,0
            s.channel=Channel()
            s.channel.chat=chat
            await asyncio.wait_for(run(s),1)
            self.assertEqual([c.args[1]['latest_frame'] for c in chat.prepare.call_args_list],[1,2])
            self.assertEqual(chat.finish.call_count,1)
            self.assertFalse(s.history)

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_JSON='0')
    async def test_stream_delimiter_before_stop(self):
        for suffix,source in [('\n','newline'),('','stop')]:
            s=await self.run_stream('move20,30'+suffix)
            s.accept.assert_called_once()
            s.log.assert_any_call('first_sse',step=1,attempt=1)
            s.log.assert_any_call('response_headers',step=1,attempt=1,status=200)
            s.log.assert_any_call('line_boundary',step=1,attempt=1,source=source)

    async def test_fast_move_preserves_held_and_timed_motion(self):
        from mouse import send
        for held,ms,steps,skydive in [(False,0,1,False),(True,0,4,False),(False,20,5,False),(True,0,1,True)]:
            pointer=AsyncMock()
            s=SimpleNamespace(p=SimpleNamespace(mouse=pointer),cursor=(0,0),screen=(1000,1000),
                held=held,parallel_dsl=True,skydive_input=skydive,started=0,min_move_ms=ms,move_interval_ms=4,log=Mock())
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
                page=await browser.new_page(viewport=dict(width=1376,height=890))
                await page.set_content('<body style="height:200vh"><button style="position:fixed;top:50%">Test</button>')
                await page.evaluate('scrollTo(0,200)')
                s=Session(page,Path(tmp),'test',None)
                self.addCleanup(s.logfile.close)
                s.screen=(1376,890)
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
                self.assertEqual(sizes,[(660,1024),(890,1376)]*2)
                self.assertTrue(all(f.delta['pixels']==0 for f in s.frames))
                self.assertEqual(s.timeline.last_major,0)
                await page.evaluate('document.body.style.background="black"')
                n=s.frames[-1].n+1
                jpg=await page.screenshot(type='jpeg',quality=78)
                s.timeline.publish(s.timeline.append(n,1000,jpg))
                self.assertEqual(s.timeline.last_major,n)
                self.assertFalse(s.history)
                self.assertEqual(await page.evaluate('[innerWidth,innerHeight,scrollY,document.querySelector("button").getBoundingClientRect().top]'),[1376,890,200,445])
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

    async def test_early_observation_keeps_dispatch_barrier(self):
        from rolling import ready_frame
        s=SimpleNamespace(history=[dict(action=dict(action=a),status='ACK' if i<2 else 'queued')
                                   for i,a in enumerate(('sleep','move','sleep','move'))],
                          frames=[SimpleNamespace(n=10,finished=2)],finished=2,
                          timeline=SimpleNamespace(last_major=0),changed=asyncio.Event(),log=Mock())
        self.assertIsNone(ready_frame(s,9,True))
        self.assertIsNone(ready_frame(s,10,True,early=True))
        self.assertIs(ready_frame(s,9,True,early=True),s.frames[-1])
        v=SimpleNamespace(source=10,boundary=2,prior=4)
        task=asyncio.create_task(check_overlap(s,v,2,'click'))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        for row in s.history[2:]:row['status']='ACK'
        s.finished=4
        s.frames.append(SimpleNamespace(n=11,finished=3))
        self.assertIsNone(ready_frame(s,10,True,early=True))
        s.frames.append(SimpleNamespace(n=12,finished=4))
        s.changed.set()
        await asyncio.wait_for(task,1)
        s.log.assert_called_once_with('overlap_ready',turn=2,frame=12)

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

    async def test_qwen_dsl_click_needs_a_capture_after_receipt(self):
        from rolling import ready_frame
        s=SimpleNamespace(history=[dict(action=dict(action='click'))],finished=0,
                          frames=[SimpleNamespace(n=10,finished=0)])
        with patch.dict('os.environ',QWEN_DSL='0'):
            self.assertIs(ready_frame(s,9,True),s.frames[-1])
        with patch.dict('os.environ',QWEN_DSL='1'):
            self.assertIsNone(ready_frame(s,9,True))
            s.history[-1]['action']['action']='release'
            self.assertIsNone(ready_frame(s,9,True))
            s.history[-1]['action']['action']='move'
            self.assertIs(ready_frame(s,9,True),s.frames[-1])
            s.history[-1]['action']['action']='click'
            s.finished=1
            s.frames.append(SimpleNamespace(n=11,finished=0))
            self.assertIsNone(ready_frame(s,9,True))
            s.frames.append(SimpleNamespace(n=12,finished=1))
            self.assertIs(ready_frame(s,9,True),s.frames[-1])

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
                obj,_,_=await post(channel,'https://example.invalid/test',dict(messages=[]),1)
                s.stream_text=obj['stream_text']
        return s

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_DSL='1',QWEN_INTENT='1',PARALLEL_DSL='1')
    async def test_qwen_intent_is_history_only(self):
        self.assertIn('Before each gesture',compact_contract())
        drag='move1,2\ndrag\nmove3,4\nrelease\n'
        raw='intent first\n'+drag+'intent second\n'+drag
        s=await self.run_stream(raw+'click')
        self.assertEqual(s.stream_text,raw)
        self.assertEqual(s.accept.call_count,8)
        self.assertEqual(s.accept.call_args.args[1],dict(action='release'))
        for flag in ('QWEN_DSL','QWEN_INTENT'):
            with patch.dict('os.environ',{flag:'0'}):
                self.assertNotIn('Before each gesture',compact_contract())
                with self.assertRaises(ValueError):list(Lines().feed(raw))

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_DSL='1',QWEN_OBSERVE='1',PARALLEL_DSL='1')
    async def test_qwen_observation_before_dsl(self):
        from freefall_input import skydive_input
        meta=dict(criterion_names=['target'],future_plan=['check'])
        self.assertEqual(skydive_input(meta)['future_plan'],['check'])
        header=json.dumps(dict(visible='target',criteria=[dict(name='target',state='met',evidence='visible')],future=[]))
        parser=Lines()
        self.assertEqual(list(parser.feed(header[:13])),[])
        self.assertEqual(list(parser.feed(header[13:]+'\n'))[0]['action'],'observe')
        s=await self.run_stream(header+'\nmove2,3\nclick')
        s.observe_goal.assert_called_once()
        self.assertEqual([c.args[1]['action'] for c in s.accept.call_args_list],['move','click'])
        s=await self.run_stream(header+'\ndone target visible')
        s.observe_goal.assert_called_once()
        self.assertEqual(s.accept.call_args.args[1]['action'],'done')
        for text in (header,''):
            s=await self.run_stream(text)
            s.accept.assert_not_called()
            s.log.assert_any_call('observe_only',step=1)
        for text in ('click','{}\nclick','{"future":"bad"}\nclick'):
            s=await self.run_stream(text)
            s.accept.assert_not_called()
            self.assertTrue(s.protocol_error)
        with patch.dict('os.environ',QWEN_DSL='0'):
            self.assertNotIn('JSON observation on line 1',compact_contract())
            self.assertNotIn('future_plan',skydive_input(meta))

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_DSL='1',QWEN_OBSERVE='1',QWEN_DECISION='1',PARALLEL_DSL='1')
    async def test_hybrid_decision(self):
        def header(choice):
            return json.dumps(dict(visible='target',criteria=[dict(name='target',state='met',evidence='visible')],
                                   future=[],decision=choice))
        self.assertIn('"decision":"act"',compact_contract())
        s=await self.run_stream(header('act')+'\nmove2,3\nclick')
        self.assertEqual([c.args[1]['action'] for c in s.accept.call_args_list],['move','click'])
        self.assertNotIn('decision',s.observe_goal.call_args.args[1])
        for text in (header('act'),header('act')+'\ndone target',header('observe')+'\nclick',
                     header('done')+'\nclick',header('unknown')+'\nclick',header(None)):
            s=await self.run_stream(text)
            s.accept.assert_not_called()
            self.assertTrue(s.protocol_error)
        for text in ('',header('observe')):
            s=await self.run_stream(text)
            s.accept.assert_not_called()
            s.log.assert_any_call('observe_only',step=1)
        s=await self.run_stream(header('done'))
        s.accept.assert_called_once_with(1,dict(action='done',intent='target'))
        with patch.dict('os.environ',QWEN_DSL='0'):
            self.assertNotIn('"decision":"act"',compact_contract())

    async def test_blocked_cannot_end_dsl_session(self):
        self.assertNotIn('blocked',CONTRACT)
        s=await self.run_stream('blocked The requested image-editing app is not available.')
        s.accept.assert_not_called()
        self.assertTrue(s.protocol_error)
        s.observe_goal.assert_not_called()

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_DSL='1')
    async def test_qwen_drag_checkpoint(self):
        drag='move1,2\ndrag\nmove3,4\nrelease\n'
        for text,n in [(drag*3,2),(''.join(drag.replace('3,4',f'{x},4') for x in range(5)),4)]:
            s=await self.run_stream(text+'click')
            self.assertEqual(s.accept.call_count,4*n)
            self.assertEqual(s.stream_text,'release\n'.join(text.split('release\n')[:n])+'release\n')
            self.assertEqual(s.accept.call_args.args[1]['action'],'release')
            s.log.assert_any_call('drag_checkpoint',step=1,drags=n,repeated=n==2)
        with patch.dict('os.environ',QWEN_DSL='0'):
            self.assertEqual((await self.run_stream(drag*5)).accept.call_count,20)
        self.assertEqual((await self.run_stream('hold shift\nrelease\n'*5)).accept.call_count,10)

    async def test_rejected_sequence_stops_stream(self):
        s=await self.run_stream('move20,40\nclick\nmove30,50\ndrag\nmove90,90\nrelease',
                                error=[None,Replan('target changed')])
        self.assertEqual(s.accept.call_count,2)
        s.log.assert_any_call('dsl_interrupted',step=1,attempt=1,reason='target changed')

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_JSON='1')
    async def test_qwen_json_cycle_closes_stream_without_dispatching_tail(self):
        block=''.join('{"action":"move","x":470,"y":%d}\n{"action":"sleep","ms":100}\n'%y for y in (180,910))
        s=await self.run_stream(block*4+'{"action":"click"}')
        self.assertEqual(s.accept.call_count,12)
        self.assertEqual(s.stream_text,block*3)
        s.log.assert_any_call('repeat_cycle',step=1,period=4,accepted=12)
        s=await self.run_stream(block*2+block.replace('910','911')+'{"action":"click"}')
        self.assertEqual(s.accept.call_count,13)
        with patch.dict('os.environ',QWEN_JSON='0'):
            self.assertEqual((await self.run_stream('move470,180\nsleep100\n'*5)).accept.call_count,10)

    @patch.dict('os.environ',INPUT_CONTRACT='skydive',QWEN_JSON='1',PARALLEL_DSL='1',FREEFALL_INPUT='1')
    async def test_cycle_replans_from_new_post_receipt_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.timeline=SimpleNamespace(committed=4)
            def capture(n,finished):
                s.frames.append(SimpleNamespace(n=n,obs={'cursor':[0,0]},finished=finished,pic=''))
                s.changed.set()
                s.changed=asyncio.Event()
                if n==3:
                    s.finished=1
                    s.history[0]['status']='ACK'
                    asyncio.get_running_loop().call_soon(capture,4,1)
            capture(1,0)
            chat=Mock()
            chat.prepare.return_value={'messages':[{'content':[{'text':'test'}]}]}
            chat.finish.return_value=(None,{})
            class Channel:
                async def post(channel,endpoint,body,i):
                    if i==1:
                        s.history.append(dict(step=1,action=dict(action='move'),status='in flight'))
                        capture(2,0)
                        asyncio.get_running_loop().call_soon(capture,3,0)
                        return {'repeat_cycle':2},0,0
                    s.stop='done'
                    return {},0,0
            s.channel=Channel()
            s.channel.chat=chat
            await asyncio.wait_for(run(s),1)
            self.assertEqual([c.args[1]['latest_frame'] for c in chat.prepare.call_args_list],[1,4])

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

    async def test_ctrl_shortcuts_use_command_on_a_mac(self):
        from mouse import key_name
        self.assertEqual(key_name('ctrl+a'),'ControlOrMeta+a')      # Control+a does not select a field's text there
        self.assertEqual(key_name('ctrl+shift+z'),'ControlOrMeta+Shift+z')
        self.assertEqual(key_name('Enter'),'Enter')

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
