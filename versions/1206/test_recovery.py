"""PYTHONPATH=versions/1206/code python -m unittest discover -s versions/1206"""
import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2 as cv
import numpy as np

from feedback import Feedback
from incremental import Buffer, record
from integrated_stream import Stream, format_stream
from scheduling import Replan, dependency


def frame(n, change=None, finished=1):
    img = np.zeros((160,160,3), np.uint8)
    if change:
        change(img, (20,20), (140,140), (255,255,255), 2)
    return SimpleNamespace(n=n, at=n, finished=finished, obs={},
                           pic=base64.b64encode(cv.imencode('.png',img)[1]))


class RecoveryTest(unittest.TestCase):
    def test_action_window_prefers_local_click_and_completed_drag_over_motion(self):
        from temporal import ActionWindow
        window=ActionWindow()
        window.begin(1)
        def shot(n,finished,pixels,op=None,local=0,after=None):
            recent=[] if not op else [dict(step=finished,op=op,after=after or n,local_changed_pixels=local)]
            f=SimpleNamespace(n=n,at=n,pic=str(n),finished=finished,
                              delta=dict(pixels=pixels),effects=dict(recent=recent))
            window.observe(f)
            return f
        shot(1,0,25000)
        click=shot(2,1,16,'click',16)
        shot(3,1,12000,'click',16,after=2)
        drag=shot(4,2,80,'drag',40)
        shot(5,3,9000,'click',0)
        self.assertEqual(window.take(shot(6,3,20)),[click,drag])

    def test_action_window_filters_still_frames_and_resets_at_inference(self):
        from temporal import ActionWindow
        window=ActionWindow()
        def shot(n,pixels=0,pointer=False):
            f=SimpleNamespace(n=n,at=n,pic=str(n),finished=0,
                              delta=dict(pixels=pixels,pointer_motion=pointer))
            window.observe(f)
            return f
        window.begin(2)
        shot(1,500)
        shot(2,1)
        shot(3,200,True)
        self.assertEqual(window.take(shot(4)),[])
        window.begin(5)
        shot(5,30)
        self.assertEqual(window.take(shot(6)),[])
        window.begin(7)
        first=shot(7,12)
        window.begin(8)
        for i in range(8,110):shot(i)
        self.assertEqual(window.take(shot(110,45)),[first])
        self.assertEqual(window.take(shot(111,900)),[])

    def test_action_window_preserves_transients_and_orders_distinct_inputs(self):
        from temporal import ActionWindow
        from freefall_input import add_action_frames
        window=ActionWindow()
        window.begin(1)
        def shot(n,pic,finished,pixels):
            f=SimpleNamespace(n=n,at=n,pic=pic,finished=finished,obs={},
                              delta=dict(pixels=pixels))
            window.observe(f)
            return f
        shot(1,'A',0,30)
        shot(2,'B',0,12)
        self.assertEqual([f.pic for f in window.take(shot(3,'A',0,30))],['B'])
        window.begin(4)
        shot(4,'first',0,15)
        shot(5,'second',1,500)
        shot(6,'third',1,350)
        latest=shot(7,'current',2,30)
        frames=window.take(latest)
        def request(images):
            user=dict(content=[dict(type='text',text='meta')]+[
                dict(type='image_url',image_url=dict(url=x)) for x in images])
            add_action_frames(user,frames,latest,0)
            self.assertEqual(user['content'][0]['text'],'meta')
            return [p['image_url']['url'].split(',')[-1] for p in user['content'] if p['type']=='image_url']
        self.assertEqual(request(['current']),['first','second','current'])
        self.assertEqual(request(['zoom','current']),['second','zoom','current'])

    @patch.dict('os.environ',FREEFALL_INPUT='1',INTEGRATED='1',ROLLING_TRIAL='1',PARALLEL_DSL='0')
    def test_json_frame_before_ack_keeps_text_but_not_old_pixels(self):
        from conversation import Conversation,fingerprint
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            chat=Conversation(tmp,'operator','test',None)
            for n in (1,2):
                (chat.path.parent/f'frame-{n}.jpg').write_bytes(base64.b64decode(frame(n).pic))
            row=dict(step=1,status='ACK',receipt_ms=101,action=dict(action='click',x=15,y=20))
            state=dict(goal='test',asset=None,history=[row],receipts_before_capture=0,
                       latest={},latest_frame=1,capture_ms=100,inputs_unfinished_at_capture=[1],
                       fact_history=True,executor_now=dict(finished=1,accepted=1),journal=[])
            first=chat.prepare(1,state)
            self.assertIn('Unresolved in this frame: [1]',first['messages'][-1]['content'][-1]['text'])
            raw='{"decision":{"status":"ongoing","commands":[]}}'
            chat.finish(1,state,first,dict(choices=[dict(message=dict(content=raw))]),0,1)
            state.update(latest_frame=2,capture_ms=102,receipts_before_capture=1,inputs_unfinished_at_capture=[])
            msgs=chat.prepare(2,state)['messages']
            self.assertEqual([m['role'] for m in msgs],['system','user','assistant','user'])
            self.assertEqual(msgs[2]['content'],raw)
            self.assertEqual(fingerprint(msgs[:-1]),chat.data['turns'][0]['next_prefix'])
            self.assertEqual([p['type'] for p in msgs[1]['content']],['text'])
            prior=json.loads(msgs[1]['content'][0]['text'])
            self.assertEqual(prior['capture_ms'],100)
            self.assertNotIn('journal',prior)
            self.assertNotIn('Unresolved in this frame',msgs[-1]['content'][-1]['text'])
            self.assertEqual(sum(p['type']=='image_url' for p in msgs[-1]['content']),1)

    def setUp(self):
        self.feedback = Feedback()
        self.action = dict(action='drag', expected_effect='beyond_path',
                           prediction={'expected':'opaque text'})
        row = dict(step=1, action=self.action, status='ACK')
        self.session = SimpleNamespace(log=Mock(), history=[row], stop=None, finished=1)
        self.feedback.samples.append((frame(1,finished=0), ((20,20),(140,140)), row, 1.1))

    def observe(self, first=None, second=None, finished=1):
        self.feedback.observe(self.session,frame(2,first))
        self.assertFalse(hasattr(self.session,'mismatch_frame'))
        self.feedback.observe(self.session,frame(3,second,finished))

    def test_records_evidence_without_mutating_queue(self):
        s=self.session
        for op in ('drag','drag','path','click','up'):
            s.history.append(dict(action=dict(action=op,independent=True),status='queued'))
        self.observe(cv.line,cv.line)
        self.assertEqual(s.mismatch_frame,3)
        self.assertEqual(s.history[0]['path_effect'],'contradicted')
        self.assertTrue(all(r['status']=='queued' for r in s.history[1:]))
        journal=[]
        for args,kwargs in s.log.call_args_list:
            record(journal,dict(event=args[0],**kwargs))
        self.assertEqual(journal[-1]['event'],'effect_mismatch')
        self.assertEqual(journal[-1]['expected'],'beyond_path')

    def test_free_text_cannot_override_structured_effect(self):
        self.action['expected_effect']='along_path'
        self.action['prediction']['expected']='rectangle circle square 사각형'
        self.observe(cv.line,cv.line)
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_changed_region_outside_path(self):
        self.action['expected_effect']='along_path'
        self.observe(cv.rectangle,cv.rectangle)
        self.assertEqual(self.session.mismatch_frame,3)

    def test_other_has_no_assumed_effect(self):
        self.action['expected_effect']='other'
        self.observe()
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_delayed_effect(self):
        self.observe(None,cv.rectangle)
        self.assertEqual(self.session.history[0]['path_effect'],'verified')
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_receipt_observation_and_no_effect(self):
        row=self.session.history[0]
        self.feedback.observe(self.session,frame(1,finished=0))
        self.assertNotIn('observed_frame',row)
        self.observe()
        self.assertEqual((row['status'],row['observed_frame'],row['path_effect']),('ACK',2,'unknown'))
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_intervening_input(self):
        self.observe(cv.line,cv.line,finished=2)
        self.assertEqual(self.session.history[0]['path_effect'],'unknown')
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_next_input_started_during_capture(self):
        self.feedback.observe(self.session,frame(2,cv.line))
        self.session.history.append(dict(step=2,status='in flight'))
        self.feedback.observe(self.session,frame(3,cv.line))
        self.assertEqual(self.session.history[0]['path_effect'],'unknown')
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_unconfirmed_input_has_no_observation_receipt(self):
        self.session.history[0]['status']='unconfirmed'
        self.observe()
        self.assertNotIn('observed_frame',self.session.history[0])
        self.assertFalse(hasattr(self.session,'mismatch_frame'))

    def test_stale_plan_and_completion_do_not_block_independent_input(self):
        self.observe(cv.line,cv.line)
        s=self.session
        buf=Buffer(s)
        v=SimpleNamespace(source=2,prior=1,count=0,source_view=None,boundary=1,
                          decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
        for op in ('done','blocked'):
            with self.assertRaises(Replan):
                buf.submit(v,1,dict(action=op))
        s.accept=Mock()
        action=dict(action='drag',independent=True)
        buf.submit(v,1,action)
        s.accept.assert_called_once_with(1,action)
        buf.update(v,1,['stale'])
        self.assertEqual(buf.plan,[])
        v.source=3
        buf.update(v,2,['fresh'])
        self.assertEqual(buf.plan,['fresh'])


class DecisionFirstTest(unittest.TestCase):
    def test_order_only_changes_for_ordinary_rolling_turns(self):
        with patch.dict('os.environ',ROLLING_TRIAL='1'):
            for full in (True,False):
                schema=format_stream(compact=True,full=full)['json_schema']['schema']
                order=['observation','decision'] if full else ['decision','observation']
                self.assertEqual(list(schema['properties']),order)
                self.assertEqual(schema['required'],order)

    def test_command_before_observation_and_no_partial_dispatch(self):
        stream=Stream(allow_empty=True,decision_first=True)
        cmd=dict(action='click',x=10,y=20,independent=True)
        decision=json.dumps(dict(decision=dict(status='ongoing',commands=[cmd])))
        prefix=decision[:decision.index(']')]
        self.assertEqual(list(stream.feed(prefix[:-1])),[])
        self.assertEqual(list(stream.feed(prefix[-1])),[cmd])
        with self.assertRaises(ValueError):stream.finish()
        obs=dict(action='observe',visible='target present',criteria=[],future=[])
        tail=']},"observation":'+json.dumps(obs)+'}'
        self.assertEqual([item for char in tail for item in stream.feed(char)],[obs])
        stream.finish()

    def test_completion_requires_trailing_evidence(self):
        for criteria in ([],[dict(name='goal',state='met',evidence='visible')]):
            stream=Stream(allow_empty=True,decision_first=True)
            self.assertEqual(list(stream.feed('{"decision":{"status":"completed"},')),[])
            self.assertIsNone(stream.terminal)
            tail='"observation":'+json.dumps(dict(action='observe',visible='ok',criteria=criteria))+'}'
            if not criteria:
                with self.assertRaises(ValueError):list(stream.feed(tail))
            else:
                list(stream.feed(tail))
                stream.finish()
                self.assertEqual(stream.terminal['action'],'done')


class DuplicateTest(unittest.TestCase):
    def test_outstanding_at_capture_only(self):
        for op,field,old,new,different in [
                ('key','value','ctrl+z','Ctrl+Z','ctrl+y'),
                ('scroll','dy',900,800,-800),
                ('type','value','A'*501,'A'*500,'a'*500)]:
            with self.subTest(op=op):
                row=dict(action={'action':op,field:old},step=4,status='ACK')
                act={'action':op,field:new,'independent':True,'intent':'changed wording'}
                s=SimpleNamespace(history=[None]*3+[row],boundary=3,prior=4,finished=4,
                                  held=False,screen=(1000,1000))
                self.assertEqual(dependency(s,act)[0],4)
                self.assertIsNone(dependency(s,{**act,field:different}))
                s.boundary=4
                self.assertIsNone(dependency(s,act))
                s.boundary=s.prior=3
                self.assertIsNone(dependency(s,act))
                s.prior=4
                row['status']='superseded'
                self.assertIsNone(dependency(s,act))
