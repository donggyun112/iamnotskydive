import unittest
from types import SimpleNamespace as N
from rolling import Buffer
from incremental import Replan,record
from freefall_input import current
class Test(unittest.TestCase):
 def setUp(self):
    self.j=[]
    s=N(history=[],stop=None,log=lambda event,**kw:self.j.append((event,kw)))
    def accept(i,a):
        s.history.append(a)
        s.count+=1
    s.accept=accept
    self.b=Buffer(s)
 def view(self):return N(prior=len(self.b.s.history),count=0,source=1,source_view=None,boundary=0,decision=None,criteria=[],intent_source=None,request_attempt=1,detail=None)
 def test_first_and_late(self):
    a=self.view();v=self.view()
    self.b.submit(v,2,dict(action='click'))
    self.assertEqual(len(self.b.s.history),1)
    with self.assertRaises(Replan):self.b.submit(a,1,dict(action='click'))
    self.b.submit(v,2,dict(action='move'))
    self.assertEqual(len(self.b.s.history),2)
 def test_future(self):
    v=self.view();b=self.b
    b.update(v,1,['A','B']);b.update(v,3,['A','D'])
    self.assertEqual(self.j[-1][1]['keep'],1)
    b.update(v,2,['C']);self.assertEqual(b.plan,['A','D'])
 def test_log(self):
    rows=[dict(step=i,action=dict(action='click',intent=str(i))) for i in range(1,19)]
    j=[];r=dict(event='observation',goal=dict(visible='first'))
    record(j,r);r['goal']['visible']='new'
    meta=current(dict(history=rows,receipts_before_capture=18,journal=j))
    self.assertEqual(meta['history'],rows)
    self.assertEqual(meta['journal'][0]['goal']['visible'],'first')
