"""Saving costs the same late in a run as at its start, and nothing is lost."""
import copy,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

import conversation
from conversation import Conversation,load
from saving import Rows
import test_input_contract as contract

def rows(n,**change):
    return [dict(dict(step=i,action=dict(action='move',x=i,y=1),status='ACK'),**(change if i==n else {})) for i in range(1,n+1)]

def turn(step,history):
    return dict(user=dict(role='user',content=[dict(type='text',text=f'화면 {step}')]),assistant=dict(role='assistant',content='click\n'),
                metrics=dict(step=step),history=history,next_prefix='x')

class Saved(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        env=patch.dict(os.environ,dict(ROLLING_TRIAL='1'))
        env.start()
        self.addCleanup(env.stop)

    def chat(self):return Conversation(self.folder,'system','goal',None)

    def add(self,chat,t):
        chat.commit(t)
        chat.data['turns'].append(t)
        chat.data['turns'].sort(key=lambda t:t['metrics']['step'])

    def test_everything_comes_back(self):
        chat=self.chat()
        # Overlapping replies end out of order, so a history can be shorter than the one saved before it.
        histories=[(1,rows(2,status='queued')),(3,rows(5)),(2,rows(3,status='superseded')),(4,rows(6))]
        want={step:copy.deepcopy(h) for step,h in histories}
        for step,h in histories:self.add(chat,turn(step,h))
        chat.data['visual_checkpoint']=2
        self.add(chat,turn(5,rows(6)))
        want[5]=rows(6)
        again=self.chat()
        self.assertEqual(again.data,chat.data)
        self.assertEqual({t['metrics']['step']:t['history'] for t in again.data['turns']},want)
        self.assertEqual(again.data['visual_checkpoint'],2)
        self.add(again,turn(6,rows(7)))                                  # and it can go on from there
        self.assertEqual(self.chat().data['turns'][-1]['history'],rows(7))
        with self.assertRaises(RuntimeError):Conversation(self.folder,'other','goal',None)

    def test_a_line_cut_off_by_a_crash_costs_only_that_turn(self):
        chat=self.chat()
        for step in (1,2):self.add(chat,turn(step,rows(step)))
        whole=chat.path.read_bytes()
        chat.path.write_bytes(whole[:-9])
        again=self.chat()
        self.assertEqual([t['metrics']['step'] for t in again.data['turns']],[1])
        self.add(again,turn(2,rows(2)))
        self.assertEqual(chat.path.read_bytes(),whole)

    def test_a_late_turn_writes_no_more_than_an_early_one(self):
        chat=self.chat()
        sizes=[]
        for step in range(1,301):
            before=chat.path.stat().st_size
            self.add(chat,turn(step,rows(8*step)))
            sizes.append(chat.path.stat().st_size-before)
        self.assertLess(sizes[-1],1.2*sizes[9])
        first,last=(chat.data['turns'][i]['history'] for i in (10,-1))
        self.assertIs(first[0],last[0])                                  # equal rows are held once in memory

    def test_rows_that_change_or_disappear(self):
        out,back=Rows(),Rows()
        for state in ([],[1,2],[1,3,4],[1],[1],[5,6,7]):
            delta=json.loads(json.dumps(out.delta(list(state))))
            self.assertEqual(back.apply(delta),state)
        self.assertEqual(out.delta([5,6,8]),dict(count=3,changed=[[2,8]]))

class Plans(contract.Contract):
    async def test_the_files_together_hold_every_state(self):
        s=self.s
        back={k:Rows() for k in s.planned}
        for step in range(1,4):
            s.history.append(dict(step=step,action=dict(action='move',x=1,y=1),status='ACK',start_ms=1,receipt_ms=2))
            state=dict(goal='test',asset=None,history=[r.copy() for r in s.history],journal=[dict(n=i) for i in range(step)],latest={'cursor':[1,1]})
            frame=self.capture()
            s.snapshot(step,state,frame)
            told=json.loads((s.out/f'plan-{step}.json').read_text())
            self.assertEqual(len(told['history']['changed']),1)
            for k in ('history','journal'):self.assertEqual(back[k].apply(told[k]),json.loads(json.dumps(state[k])))

for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(Plans,name,None)

if __name__=='__main__':unittest.main()
