import tempfile,unittest
from pathlib import Path
from watch import Session
from scheduling import Replan
from goal_state import Goal

class GoalTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s=Session(None,Path(folder.name),'generic',None)
        self.addCleanup(self.s.logfile.close)
        self.s.stop=None
        self.s.count=0
        self.s.source=7

    def state(self,status):
        return dict(action='observe',visible='sample',criteria=[dict(name='a',state='met',evidence='visible'),dict(name='b',state=status,evidence='result')])

    def test_inconsistent_done(self):
        self.s.observe_goal(1,self.state('missing'))
        with self.assertRaises(Replan):self.s.accept(1,dict(action='done'))
        self.assertEqual(self.s.history,[])
        self.assertIsNone(self.s.stop)
        self.s.decision=None
        self.s.observe_goal(2,self.state('met'))
        self.s.accept(2,dict(action='done'))
        self.assertEqual(self.s.stop,'done')

    def test_cannot_drop_goal(self):
        self.s.observe_goal(1,self.state('missing'))
        self.s.decision=None
        obj=self.state('met')
        obj['criteria'].pop()
        with self.assertRaises(ValueError):self.s.observe_goal(2,obj)
        obj['criteria']=[]
        with self.assertRaises(ValueError):Goal.model_validate(obj)
