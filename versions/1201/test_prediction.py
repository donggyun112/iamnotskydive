import unittest,json
from types import SimpleNamespace
from unittest.mock import Mock
from integrated_stream import format_stream,Stream
from prediction import batch

class TestPrediction(unittest.TestCase):
    def setUp(self):
        self.act=dict(action='click',x=1,y=2,intent='choose',purposeful_repeat=False,
                      prediction=dict(expected='selection changes',unchanged='document'))
        self.h=[dict(proposal_id='P'+str(i),step=i,action=self.act,status=status)
                for i,status in enumerate(['ACK','superseded','ACK','ACK','queued'],1)]
    def test_capture(self):
        self.assertEqual([r['proposal_id'] for r in batch(self.h,0,3,8)],['P1','P3'])
        self.assertEqual(batch(self.h,3,3,9),[])
        self.assertEqual([r['input_step'] for r in batch(self.h,3,4,10)],[4])
    def test_evidence(self):
        self.h[0]['visual_result']=dict(frame=7,changed_pixels=0)
        rows=batch(self.h,0,1,8)
        self.assertEqual(rows[0]['prediction'],self.act['prediction'])
        self.assertEqual(rows[0]['visual_result']['changed_pixels'],0)
        self.assertNotIn('comparison',self.h[0])
    def test_stream(self):
        schema=format_stream(compact=True,visual=True,targets=batch(self.h,0,3,8))['json_schema']['schema']
        self.assertNotIn('comparisons',schema['properties']['observation']['properties'])
        self.assertNotIn('gesture_review',schema['properties']['observation']['properties'])
        for branch in schema['properties']['decision']['anyOf'][2]['properties']['commands']['items']['anyOf']:
            self.assertEqual('prediction' in branch['required'],branch['properties']['action']['enum'][0] not in ('inspect','defer'))
        stream=Stream(allow_empty=True)
        prefix='{"observation":{"action":"observe","visible":"test","criteria":[]},"decision":{"status":"ongoing","commands":['
        self.assertEqual(list(stream.feed(prefix+json.dumps(self.act)))[-1],self.act)
        list(stream.feed(']}}'))
        stream.finish()
