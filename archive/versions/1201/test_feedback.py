import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import cv2 as cv
import numpy as np
from feedback import changed_target,needs_review
from scheduling import Replan
from watch import Session


def frame(n, img):
    return SimpleNamespace(n=n,at=n,pic=base64.b64encode(cv.imencode('.png',img)[1]).decode(),finished=0)

class FeedbackTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Session(None,Path(tmp.name),'task',None)
        self.addCleanup(self.s.logfile.close)
        s=self.s
        s.stop=None
        s.reactive=True
        s.screen=(120,120)
        s.count=0
        self.white=np.full((120,120,3),255,np.uint8)
        s.frames.append(frame(1,self.white))
        s.snapshot(1,{},s.frames[-1])

    def test_unrelated_change_and_hover(self):
        a=self.white.copy()
        cv.putText(a,'FOO',(30,66),cv.FONT_HERSHEY_SIMPLEX,.5,(0,0,0))
        b=a.copy()
        b[:15]=0
        self.assertFalse(changed_target(a,b,(50,60)))
        b[48:72]=255-b[48:72]
        self.assertFalse(changed_target(a,b,(50,60)))

    def test_target_vanish_or_jump(self):
        old=self.white.copy()
        cv.circle(old,(40,40),18,(0,60,90),-1)
        self.assertTrue(changed_target(old,self.white,(40,40)))
        new=self.white.copy()
        cv.circle(new,(90,90),18,(0,60,90),-1)
        self.assertTrue(changed_target(old,new,(40,40)))

    async def test_unchanged_drag_preserves_remaining_stream(self):
        s=self.s
        a=dict(action='drag',intent='apply',x=200,y=200,toX=500,toY=500)
        s.accept(1,a)
        s.accept(1,dict(a,x=400))
        s.history[0]['status']='ACK'
        s.feedback.begin(s,a)
        s.feedback.delivered(s.history[0],1.1)
        s.feedback.observe(s,frame(2,self.white))
        self.assertEqual(s.history[1]['status'],'queued')
        s.accept(1,dict(a,x=450))
        state={}
        s.snapshot(2,state,frame(4,self.white))
        self.assertEqual(state['last_gesture']['changed_pixels'],0)
        self.assertEqual(state['last_gesture']['intent'],'apply')
        s.accept(2,dict(action='click',x=10,y=10))

    async def test_delayed_effect_and_continuous_gesture(self):
        s=self.s
        s.feedback.begin(s,dict(action='down'))
        s.cursor=(10,10)
        s.feedback.begin(s,dict(action='move',x=500,y=500))
        self.assertIsNone(s.feedback.last)
        img=self.white.copy()
        img[50:55,50:55]=0
        s.feedback.delivered(dict(step=3,action=dict(action='up')),2.1)
        s.feedback.observe(s,frame(2,self.white))
        self.assertIsNone(s.feedback.last)
        s.feedback.observe(s,frame(3,img))
        self.assertEqual(s.feedback.last['changed_pixels'],25)

    def test_model_rechecks_partial_done(self):
        s=self.s
        obs=dict(action='observe',visible='partial',criteria=[dict(name='x',state='partial',evidence='part')])
        s.observe_goal(1,obs)
        with self.assertRaises(Replan):s.accept(1,dict(action='done'))
        self.assertIsNone(s.stop)
        state={}
        s.snapshot(2,state,frame(2,self.white))
        self.assertIn('completion_review',state)
        s.observe_goal(2,obs)
        s.accept(2,dict(action='blocked'))
        self.assertEqual(s.stop,'blocked')

    def test_expected_effect_compared_to_real_pixels(self):
        from feedback import gesture_result
        a=self.white.copy()
        b=a.copy()
        c=a.copy()
        cv.line(b,(20,20),(80,80),(0,0,0),1)
        cv.rectangle(c,(20,20),(80,80),(0,0,0),1)
        for image,expect,mismatch in [(b,'beyond_path',True),(c,'beyond_path',False),
                (b,'along_path',False),(c,'along_path',True),(b,'other',False)]:
            r=gesture_result(frame(1,a),frame(2,image),[(20,20),(80,80)],
                dict(step=1,action=dict(expected_effect=expect)))
            self.assertEqual(needs_review(r),mismatch)
            self.assertEqual(r['observed_ltrb'],[20,20,81,81])

    def test_schema(self):
        from integrated_stream import format_stream
        options=format_stream()['json_schema']['schema']['properties']['commands']['items']['anyOf']
        for opt in options:
            self.assertEqual('expected_effect' in opt['required'],'drag' in opt['properties']['action']['enum'])

    async def test_twenty_commands_survive_mispredicted_outline(self):
        import json
        from integrated_stream import Stream,format_stream
        from pydantic import ValidationError
        s=self.s
        act=dict(action='drag',intent='create an outline',x=200,y=200,toX=600,toY=600,
                 expected_effect='along_path')
        obs=dict(action='observe',visible='before',criteria=[dict(name='outline',state='missing',evidence='none')])
        stream=Stream()
        for item in stream.feed(json.dumps(dict(observation=obs,commands=[act]*20))):
            if item['action']=='observe':s.observe_goal(1,item)
            else:s.accept(1,item)
        stream.finish()
        self.assertEqual(len(s.history),20)
        s.history[0]['status']='ACK'
        s.feedback.begin(s,act)
        img=self.white.copy()
        cv.rectangle(img,(24,24),(72,72),(0,0,0),1)
        s.feedback.delivered(s.history[0],1.1)
        s.feedback.observe(s,frame(2,img))
        self.assertGreater(s.feedback.last['off_path_pixels'],0)
        self.assertTrue(all(r['status']=='queued' for r in s.history[1:]))
        s.accept(1,dict(action='key',value='Escape'))
        self.assertEqual(len(s.history),21)

    async def test_two_gestures_and_key_run_without_observer(self):
        import asyncio,time
        from unittest.mock import AsyncMock
        s=self.s
        s.fact_history=True
        s.p=SimpleNamespace(mouse=AsyncMock(),keyboard=AsyncMock())
        s.cursor=(10,10)
        for x in (80,100):
            s.accept(1,dict(action='drag',x=x,y=80,toX=120,toY=100))
        s.accept(1,dict(action='key',value='Escape'))
        worker=asyncio.create_task(s.execute())
        try:
            await asyncio.wait_for(s.queue.join(),1)
            self.assertEqual([r['status'] for r in s.history],['ACK']*3)
            self.assertEqual(len(s.feedback.samples),2)
            self.assertIsNone(s.feedback.last)
            f=frame(2,self.white)
            f.at=time.monotonic()
            s.feedback.observe(s,f)
            self.assertEqual([r['visual_result']['frame'] for r in s.history[:2]],[2,2])
        finally:
            worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)

    async def test_done_with_unresolved_forecast_and_no_review(self):
        s=self.s
        s.fact_history=True
        act=dict(action='drag',x=80,y=80,toX=100,toY=100,prediction=dict(expected='shape',unchanged='edges'))
        r=dict(step=1,action=act,proposal_id='P8',status='ACK',expectation='pending')
        s.history=[r]
        s.feedback.begin(s,act)
        s.feedback.delivered(r,1.1)
        s.feedback.last=dict(step=1)
        f=frame(2,self.white)
        f.finished=s.finished=1
        s.snapshot(2,dict(history=[r]),f)
        s.observe_goal(2,dict(action='observe',visible='visible',criteria=[
            dict(name='one',state='met',evidence='visible')]))
        s.accept(2,dict(action='done'))
        self.assertEqual(s.stop,'done')

    async def test_removed_and_added_marks(self):
        from feedback import gesture_result
        black_line=self.white.copy()
        black_line[10:40,12]=0
        a,b=frame(1,self.white),frame(2,black_line)
        row=dict(step=1,action=dict(action='drag'))
        points=[(12,10),(12,40)]
        self.assertEqual(gesture_result(a,b,points,row)['farther_from_local_color'],30)
        self.assertEqual(gesture_result(b,a,points,row)['closer_to_local_color'],30)
