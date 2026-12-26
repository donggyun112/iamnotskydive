import unittest,json
from pathlib import Path
from prerequisite import reason,describe
class TestPrerequisite(unittest.TestCase):
 def test_boundary(self):
    a=dict(action='click',intent='select mode')
    rows=[dict(step=1,status='ACK',action=a)]
    self.assertTrue(reason(rows,0,dict(action='path',intent='edit',independent=False)))
    self.assertTrue(reason(rows,0,dict(a,independent=True)))
    self.assertFalse(reason(rows,0,dict(action='click',intent='unrelated',independent=True)))
    self.assertFalse(reason(rows,1,a))
    self.assertFalse(reason(rows,0,dict(action='up')))
    rows[0]['status']='superseded'
    self.assertFalse(describe(rows,0))
 def test_in_flight(self):
    rows=[dict(step=1,status='in flight',action=dict(action='click',intent='select'))]
    self.assertTrue(reason(rows,0,dict(action='type',intent='write')))
    self.assertFalse(reason(rows,0,dict(action='move',intent='move',independent=True)))
