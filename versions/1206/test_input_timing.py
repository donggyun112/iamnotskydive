import json
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rolling import previous_timing


class InputTimingTest(unittest.TestCase):
    @patch.dict('os.environ',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',ROLLING_TRIAL='1',PARALLEL_DSL='0')
    def test_flag_at_transport_boundary(self):
        import asyncio
        import base64
        import os
        import cv2 as cv
        import numpy as np
        from unittest.mock import AsyncMock
        from conversation import Conversation
        from rolling import run
        from watch import Session

        class StopBeforeNetwork(Exception):
            pass

        jpeg=cv.imencode('.jpg',np.zeros((160,160,3),np.uint8))[1]
        for flag,geometry in ((None,'0'),('0','0'),('1','0'),('0','1')):
            with self.subTest(flag=flag,no_geometry=geometry),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,QWEN_NO_GEOMETRY=geometry):
                os.environ.pop('RECENT_INPUT_TIMING',None)
                if flag is not None:os.environ['RECENT_INPUT_TIMING']=flag
                s=Session(None,Path(tmp),'test',None)
                self.addCleanup(s.logfile.close)
                s.frames.append(SimpleNamespace(at=s.started,n=1,finished=0,obs={},pic=base64.b64encode(jpeg)))
                post=AsyncMock(side_effect=StopBeforeNetwork)
                s.channel=SimpleNamespace(chat=Conversation(tmp,'operator','test',None),post=post)
                with patch('visual_geometry.regions',return_value=[dict(ltrb=[1,2,3,4])]) as regions, \
                     patch('visual_geometry.nearby_edges',return_value=[[1,2]]) as edges, \
                     self.assertRaises(StopBeforeNetwork):
                    asyncio.run(run(s))
                instruction=post.await_args.args[1]['messages'][-1]['content'][-1]['text']
                self.assertEqual(regions.called,geometry=='0')
                self.assertEqual(edges.called,geometry=='0')
                self.assertEqual('rectangular surfaces' in instruction,geometry=='0')
                self.assertEqual('Nearby separate edges' in instruction,geometry=='0')
                meta=json.loads(post.await_args.args[1]['messages'][-1]['content'][0]['text'])
                self.assertEqual('previous_input_timing' in meta,flag=='1')

    def test_sparse_and_in_flight(self):
        samples=[dict(step=1,turn=1,capture_ms=12,ready_ms=92)]
        row=dict(status='in flight',start_ms=94)
        self.assertEqual(previous_timing(samples,[row],1)['commands'],[])
        snap=previous_timing(samples,[row.copy()],2)
        row.update(status='ACK',receipt_ms=150)
        self.assertNotIn('receipt_ms',snap['commands'][0])
        self.assertTrue(snap['capture_to_start_ms']['few_samples'])
        self.assertEqual(snap['capture_to_start_ms']['median'],82)

    def test_variation_and_missing_start(self):
        samples=[dict(step=i+1,turn=i+1,capture_ms=100*i,ready_ms=100*i+8) for i in range(5)]
        history=[dict(status='ACK',start_ms=t) for t in (10,135,220)]
        history.extend([dict(status='superseded',receipt_ms=311),dict(status='queued')])
        snap=previous_timing(samples,history,6)
        self.assertEqual(snap['capture_to_start_ms'],dict(n=3,few_samples=False,min=10,median=20,max=35))
        self.assertNotIn('start_ms',snap['commands'][3])
        self.assertNotIn('receipt_ms',snap['commands'][4])

    @patch.dict('os.environ',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',ROLLING_TRIAL='1',PARALLEL_DSL='0')
    def test_request_smoke(self):
        from watch import Session
        from conversation import Conversation
        with tempfile.TemporaryDirectory() as tmp:
            s=Session(None,Path(tmp),'test',None)
            self.addCleanup(s.logfile.close)
            s.timing_samples=deque(maxlen=5)
            s.source_view=SimpleNamespace(at=s.started+.01)
            with patch('watch.time.monotonic',return_value=s.started+.20):
                s.log('ready',turn=1,step=1,action=dict(action='move'))
            self.assertEqual(s.timing_samples[0],dict(turn=1,step=1,capture_ms=10,ready_ms=200))
            chat=Conversation(tmp,'operator','test',None)
            (Path(tmp)/'frame-1.jpg').write_bytes(b'frame')
            state=dict(goal='test',asset=None,history=[],receipts_before_capture=0,
                       latest={},latest_frame=1,capture_ms=5,journal=[])
            def request():
                chat.issued=0
                return chat.prepare(1,state)['messages']
            before=request()
            state['previous_input_timing']=previous_timing([],[],1)
            after=request()
            self.assertEqual(before[:-1],after[:-1])
            self.assertEqual(before[-1]['content'][1:],after[-1]['content'][1:])
            meta=json.loads(after[-1]['content'][0]['text'])
            self.assertEqual(meta.pop('previous_input_timing')['capture_to_start_ms']['n'],0)
            self.assertEqual(meta,json.loads(before[-1]['content'][0]['text']))
