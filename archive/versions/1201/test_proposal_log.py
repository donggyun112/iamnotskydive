import json,tempfile,unittest
from pathlib import Path
import numpy as np
from watch import Session
from scheduling import Replan
from visual_control import signature,sample
from test_visual_control import frame
from history_codec import pack,expand

class ProposalTest(unittest.IsolatedAsyncioTestCase):
    async def test_hold_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'goal',None)
            self.addCleanup(s.logfile.close)
            s.visual_control=True
            s.stop=None;s.count=0;s.source=1
            f=frame(1,np.zeros((240,320,3),np.uint8))
            s.frames.append(f)
            act=dict(action='drag',x=395,y=215,toX=525,toY=145,path_mode='track')
            s.recent_targets.extend([(signature(act),sample(f))]*2)
            msgs=[dict(role='system',content='test')]
            for i in range(1,8):
                s.request_attempt=i
                with self.assertRaisesRegex(Replan,'Repeated input'):
                    s.accept(25+i,dict(act,intent=str(i)))
                self.assertTrue(s.queue.empty())
                self.assertEqual(s.history,[])
                state=dict(changes=[],execution_history=[],interval=dict(codec='rgb-patch-v1',after=0,through=0,events=0,pages=0))
                s.proposals.snapshot(state)
                msgs.append(dict(role='user',content=[dict(type='text',text=json.dumps(state)),dict(type='text',text='guide'),dict(type='image_url',image_url={})]))
            compressed=pack(msgs)
            for i,(meta,_) in enumerate(expand(compressed),1):
                self.assertEqual(meta,json.loads(msgs[i]['content'][0]['text']))
                rows=json.loads(compressed[i]['content'][0]['text'])['proposal_updates']
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]['consecutive'],i)
                self.assertEqual(rows[0]['proposal_id'],f'P{i}')
                self.assertEqual(rows[0]['status'],'withheld')
            s.accept(33,dict(action='click',x=100,y=100))
            self.assertEqual(s.history[0]['proposal_id'],'P8')
            self.assertEqual(s.proposals.last['input_step'],1)
            self.assertFalse(s.proposals.methods)
