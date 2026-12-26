from unittest import TestCase
from unittest.mock import patch
from freefall_input import current
import os
class Tests(TestCase):
 def test_bounded(self):
    rows=[dict(step=n,action=dict(action='click',x=100,y=200),status='ACK' if n<16 else 'in flight') for n in range(1,17)]
    view=current(dict(history=rows,receipts_before_capture=15,goal='example',interval={},changes=[1],proposal_history=[dict(proposal_id=f'P{x}',status='withheld',action=dict(action='click')) for x in range(1,20)]))
    self.assertEqual([r['step'] for r in view['history']],list(range(4,17)))
    self.assertEqual(len(view['feedback']),6)
    self.assertEqual(len(rows),16)
    for k in ('interval','changes','proposal_history'):self.assertNotIn(k,view)
