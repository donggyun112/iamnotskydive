import base64,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import cv2 as cv
from temporal import Timeline,decode,restore
from watch import Session
from conversation import Conversation
from scheduling import Replan

class Temporal(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out=Path(d.name)
        self.s=Session(None,self.out,'goal',None)
        self.addCleanup(self.s.logfile.close)
        self.t=self.s.timeline
        self.s.stop=None
        self.s.count=0

    def push(self,n,on=False):
        a=np.zeros((240,320,3),np.uint8)
        if on:a[23:48,77:105]=255
        jpg=cv.imencode('.jpg',a)[1].tobytes()
        self.t.publish(self.t.append(n,n*33,jpg))
        return SimpleNamespace(pic=base64.b64encode(jpg).decode(),n=n,finished=0)

    def test_lossless_delta_skip_and_rollover(self):
        for n in range(1,65):
            f=self.push(n,n%3==0)
            if n in [1,2,3,59,60,61,64]:
                np.testing.assert_array_equal(restore(self.t.root,n),decode(base64.b64decode(f.pic)))
        self.assertFalse((self.t.root/'2.z').exists())
        meta,rows=self.t.window(64)
        self.assertEqual(len(rows),42)
        self.assertEqual(meta['pages'],7)
        self.assertEqual([r['frame'] for r in rows],[n for n in range(2,65) if n%3 in (0,1)])

    def test_transient_in_actual_payload_and_restart(self):
        c=Conversation(self.out,'system','goal',None)
        self.push(1)
        self.t.commit(1)
        self.push(2,True)
        for n in (3,4):
            f=self.push(n)
            state=dict(goal='goal',asset=None,latest_frame=n,history=[])
            self.s.snapshot(1,state,f)
            user=c.prepare(1,state)['messages'][-1]['content']
            self.assertEqual([e['frame'] for e in json.loads(user[0]['text'])['changes']],[2,3])
            pictures=[base64.b64decode(e['image_url']['url'].split(',')[1]) for e in user if e['type']=='image_url']
            self.assertEqual(len(pictures),2)
            self.assertEqual(pictures[1],base64.b64decode(f.pic))
            strip=decode(pictures[0])
            self.assertGreater(strip[24:160,264:].max(),220)
            self.assertLess(strip[184:,:264].min(),50)
        self.push(5,True)
        self.t.commit(4)
        self.assertEqual([e['frame'] for e in self.t.window(5)[1]],[5])

    def test_change_during_generation_invalidates_done(self):
        self.s.snapshot(1,{},self.push(1))
        self.push(2,True)
        with self.assertRaises(Replan):self.s.accept(1,dict(action='done'))
        self.assertIsNone(self.s.stop)

    def test_frame_inputs_are_snapshots_and_history_is_text(self):
        c=Conversation(self.out,'system','goal',None)
        def capture(n,on):
            f=SimpleNamespace(n=n,finished=self.s.finished,obs=self.s.input_snapshot())
            im=np.zeros((96,96,3),np.uint8)
            if on:im[8:37,12:48]=255
            blob=cv.imencode('.jpg',im)[1].tobytes()
            self.t.publish(self.t.append(n,33*n,blob,f.obs))
            f.pic=base64.b64encode(blob).decode()
            state=dict(goal='goal',asset=None,latest_frame=n,latest=f.obs,history=[r.copy() for r in self.s.history])
            self.s.snapshot(n,state,f)
            return state,c.prepare(n,state)
        a,p=capture(1,False)
        c.finish(1,a,p,dict(choices=[dict(message=dict(content='{"action":"down"}'))]),1,2)
        self.t.commit(1)
        self.s.history.append(dict(step=1,action={'action':'down'},status='in flight'))
        self.s.held=True
        b,q=capture(2,True)
        self.s.held=False
        self.s.history[0]['status']='ACK'
        self.s.finished=1
        c.finish(2,b,q,dict(choices=[dict(message=dict(content='{"action":"up"}'))]),2,3)
        self.t.commit(2)
        state,r=capture(3,False)
        self.assertEqual(r['session_id'],p['session_id'])
        self.assertEqual([m['content'] for m in r['messages'] if m['role']=='assistant'],['{"action":"down"}','{"action":"up"}'])
        for m in r['messages'][:-1]:
            if m['role']=='user':self.assertEqual([x['type'] for x in m['content']],['text'])
        delta=json.loads(r['messages'][-1]['content'][0]['text'])['changes'][0]
        self.assertEqual(delta['previous_input']['running'],1)
        self.assertTrue(delta['previous_input']['left_down'])
        self.assertFalse(delta['input']['left_down'])
        self.assertEqual(delta['input']['finished'],1)
        self.assertIsNone(delta['input']['running'])
