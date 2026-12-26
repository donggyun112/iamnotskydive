"""Notes on results, tied to the replies that made them (SKYDIVE_RESULT_NOTES=1)."""
import asyncio,base64,json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2,numpy as np
import pace,result_notes,rolling
import test_input_contract as contract
from test_pace import ON
from test_results import row,shot

class Attempts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=SimpleNamespace(started=0,goal='copy it',history=[],finished=0,frames=[],out=Path(tmp.name),
                               proposals=SimpleNamespace(rows=[]),screen=(1376,890),events=[])
        self.s.log=lambda event,**k:self.s.events.append((event,k))
        self.asked=[]
        self.answers=asyncio.Queue()
        async def ask(messages):
            self.asked.append(messages)
            answer=await self.answers.get()
            if isinstance(answer,Exception):raise answer
            return answer
        self.notes=result_notes.Notes(ask)
        self.notes.begun=True      # the first task list has its own test

    def reply(self,step,*rows):
        for r in rows:
            self.s.history.append(r)
            self.s.proposals.rows.append(dict(turn=step,input_step=r['step']))

    def screen(self,at,finished,value):
        f=SimpleNamespace(n=len(self.s.frames)+1,at=at/1000,finished=finished,pic=shot(value))
        self.s.frames.append(f)
        self.s.finished=finished
        self.notes.update(self.s)
        return f

    async def settle(self,answer=None):
        if answer is not None:self.answers.put_nowait(answer)
        task=self.notes.task
        if task:await asyncio.wait_for(asyncio.shield(task),5)
        self.notes.update(self.s)

    def told(self,k):
        """What one note request held: its text, and the shade of each picture."""
        parts=self.asked[k][1]['content']
        shades=[int(cv2.imdecode(np.frombuffer(base64.b64decode(p['image_url']['url'].split(',')[1]),np.uint8),1)[9,9,0])
                for p in parts if p['type']=='image_url']
        return '\n'.join(p['text'] for p in parts if p['type']=='text'),shades

    async def test_a_late_note_stays_with_its_own_attempt(self):
        first=self.screen(50,0,10)
        self.reply(1,row(1,'text red',100))
        self.notes.add(self.s,1,first)
        second=self.screen(400,1,20)                 # the red text is on the screen, its note is asked for
        await asyncio.sleep(.05)
        self.reply(2,row(2,'key ctrl+z',500),row(3,'text blue',520))
        self.notes.add(self.s,2,second)
        self.screen(900,3,30)
        await self.settle('add red: too dark')
        self.assertEqual(result_notes.listed(self.notes.notes),'1. [reply 1; ran: text red] red: too dark')      # the newer attempt is not in it
        await self.settle('add blue: too light')
        text,shades=self.told(0)
        self.assertIn('text red',text)
        self.assertNotIn('blue',text)
        self.assertTrue(all(abs(a-b)<3 for a,b in zip(shades,[10,20])),shades)
        text,shades=self.told(1)
        self.assertNotIn('Reply 1 ran',text)
        self.assertTrue(all(abs(a-b)<3 for a,b in zip(shades,[20,30])),shades)
        self.assertIn('red: too dark',text)
        self.assertEqual(result_notes.listed(self.notes.notes),'1. [reply 1; ran: text red] red: too dark\n'
                         '2. [reply 2; ran: key ctrl+z, text blue] blue: too light')
        self.assertEqual(len((self.s.out/'notes.jsonl').read_text().splitlines()),2)

    async def test_the_result_is_the_screen_before_the_next_command(self):
        first=self.screen(50,0,10)
        self.reply(1,row(1,'text red',100),row(2,'click',120))
        self.notes.add(self.s,1,first)
        second=self.screen(150,2,20)                 # not settled yet
        self.assertIsNone(self.notes.task)
        self.reply(2,row(3,'key ctrl+z',200))
        self.notes.add(self.s,2,second)
        self.screen(260,3,30)
        await self.settle('red')
        self.assertTrue(abs(self.told(0)[1][1]-20)<3)

    async def test_a_failed_update_and_an_unseen_result_go_into_the_next_one(self):
        first=self.screen(50,0,10)
        self.reply(1,row(1,'text red',100))
        self.notes.add(self.s,1,first)
        self.reply(2,row(2,'text blue',115))         # no screen between the two commands
        self.notes.add(self.s,2,first)
        second=self.screen(500,2,30)
        await self.settle()
        self.assertEqual(self.asked,[])
        await self.settle(TimeoutError())
        self.assertEqual([e for e,_ in self.s.events],['note_missed','note_failed'])
        self.assertEqual(self.notes.shown(),'')
        self.reply(3,row(3,'text green',600))
        self.notes.add(self.s,3,second)
        self.screen(1100,3,50)
        await self.settle('add all three')
        text,shades=self.told(1)
        self.assertIn('Reply 1 ran: text red\nNo screen shows its result.',text)
        self.assertIn('Reply 2 ran: text blue',text)
        self.assertIn('Reply 3 ran: text green',text)
        self.assertEqual(self.notes.notes[0]['replies'],[1,2,3])

    async def test_preparing_replies_join_the_note_that_follows(self):
        frame=self.screen(50,0,10)
        for step in (1,2):
            self.reply(step,row(step,f'key {step}',step*1000))
            self.notes.add(self.s,step,frame)
            frame=self.screen(step*1000+400,step,step*20)
            await asyncio.sleep(0)
            await self.settle('none' if step==1 else 'add done: same as the goal')
        self.assertEqual(result_notes.listed(self.notes.notes),'1. [replies 1,2; ran: key 1, key 2] done: same as the goal')
        self.assertEqual(len(self.told(1)[1]),3)     # the shared screen is sent once

    def test_notes_grow_and_can_be_corrected(self):
        notes=[]
        result_notes.change(notes,'add white: too bright',[1],['click 30,632'])
        result_notes.change(notes,'add: grey: too dark\nreplace 1 white: too bright, same size\nreplace 9 nothing\nsome text',[4],['click 43,619'])
        self.assertEqual([(n['id'],n['replies'],n['text']) for n in notes],
                         [(1,[1,4],'white: too bright, same size'),(2,[4],'grey: too dark')])
        result_notes.change(notes,'remove 1\nadd between',[5],[])
        self.assertEqual([(n['id'],n['text']) for n in notes],[(2,'grey: too dark'),(3,'between')])
        result_notes.change(notes,'none',[6],[])
        self.assertEqual(len(notes),2)

    def test_merged_notes_keep_their_replies_and_nothing_is_hidden_before(self):
        notes=[]
        for k in range(1,23):result_notes.change(notes,f'add result {k}',[k],[f'text {k}'])
        self.assertIn('1. [reply 1; ran: text 1] result 1\n',result_notes.listed(notes))
        result_notes.change(notes,'merge 1,3, 4 white and grey both miss\nmerge 5 alone\nmerge 6,99 one unknown\nmerge 7,8',[23],[])
        self.assertEqual(len(notes),20)
        self.assertEqual(notes[0],dict(id=1,replies=[1,3,4],commands=['text 1','text 3','text 4'],text='white and grey both miss'))
        asked=lambda count:json.dumps(result_notes.question('g',[],'',(1,1),count))
        self.assertIn('There are 21 notes',asked(21))
        self.assertNotIn('too many',asked(20))

    async def test_the_task_list_is_kept_until_it_is_written_again(self):
        self.notes.begun=False
        first=self.screen(50,0,10)
        await asyncio.sleep(.05)
        self.assertEqual(self.notes.shown(),'')      # the first command request goes out without it
        self.reply(1,row(1,'text red',100))
        self.notes.add(self.s,1,first)
        await self.settle('todo blue sky\ntodo yellow letters\nstate 9 done: nothing')
        self.assertIn('Nothing has been done yet',self.told(0)[0])
        self.assertEqual(self.notes.shown(),result_notes.TASKS.format(0)+'\n1. doing: blue sky\n2. open: yellow letters')
        second=self.screen(900,1,20)
        await asyncio.sleep(.05)
        await self.settle('add red: too dark')
        self.assertIn('Task list so far:\n1. doing: blue sky',self.told(1)[0])
        self.assertEqual([t['state'] for t in self.notes.tasks],['doing','open'])
        self.reply(2,row(2,'text blue',1000))
        self.notes.add(self.s,2,second)
        self.screen(1500,2,30)
        await asyncio.sleep(.05)
        await self.settle('none\nstate 1 done: slightly dark\nstate 2 doing: outlines missing')
        self.assertTrue(self.notes.shown().endswith(result_notes.TASKS.format(2)+'\n1. done: blue sky (slightly dark)\n2. doing: yellow letters (outlines missing)'))

    def test_a_task_keeps_its_words_and_one_is_in_work(self):
        tasks=[]
        self.assertTrue(result_notes.plan(tasks,'todo sky\ntodo head\ntodo title'))
        self.assertFalse(result_notes.plan(tasks,'add red: too dark\ntodo sky\ntodo title'))      # the same list again
        result_notes.plan(tasks,'state 1 done')                        # the next one is in work without a line of its own
        self.assertEqual([t['state'] for t in tasks],['done','doing','open'])
        result_notes.plan(tasks,'state 2 stopped: three ways failed, outline left')
        result_notes.plan(tasks,'state 1 doing: damaged')
        self.assertEqual([(t['text'],t['state']) for t in tasks],[('sky','doing'),('head','stopped'),('title','open')])
        result_notes.plan(tasks,'state 1 done: restored\nstate 3 done: thin')
        self.assertEqual([t['state'] for t in tasks],['done','stopped','done'])

    def test_the_commands_name_the_place(self):
        self.assertEqual(result_notes.used(['move42,632','click','move1,2','drag left','move30,40','release','text 11']),
                         ['click 42,632','drag left 1,2 to 30,40','text 11'])

    async def test_moves_and_commands_that_did_not_run_need_no_note(self):
        first=self.screen(50,0,10)
        self.reply(1,row(1,'move',100,x=1,y=1))
        self.notes.add(self.s,1,first)
        self.assertEqual(self.notes.queue,[])
        self.reply(2,row(2,'click',200,'superseded'))
        self.notes.add(self.s,2,first)
        self.screen(900,2,20)
        await self.settle()
        self.assertEqual((self.asked,self.notes.queue),([],[]))

class Requests(contract.Contract):
    async def test_the_notes_are_on_the_wire_only_and_nothing_waits_for_them(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_RESULT_NOTES='1',TERRA_WS='1')),patch.object(pace.Pace,'update'),\
                patch.object(result_notes.Notes,'shown',return_value='[reply 1] red'):
            s=self.s
            s.stop=s.pace=None
            seen=[]
            class Channel:
                async def post(self,path,body,step):
                    self.s.request_attempt=step
                    seen.append(body)
                    s.stop='done'
                    return dict(choices=[dict(message=dict(content=''))],stream_text=''),0,1
            s.channel=Channel()
            s.channel.chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
            with patch.object(result_notes.Notes,'update'):
                run=asyncio.create_task(rolling.run(s))
                await asyncio.sleep(.05)
                s.notes.queue=[dict(step=1),dict(step=2)]        # two results without a note
                frame=self.capture()
                frame.n,frame.delta=1,dict(pixels=0)
                s.frames.append(frame)
                await asyncio.wait_for(run,5)
            self.assertIn('[reply 1] red',json.dumps(seen[0]['messages'][-1]))
            stored=s.channel.chat.data['turns'][-1]
            self.assertEqual(stored['metrics']['frame'],1)
            self.assertNotIn('[reply 1] red',json.dumps(stored['user']))

for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(Requests,name,None)

if __name__=='__main__':unittest.main()
