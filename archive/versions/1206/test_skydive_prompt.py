"""SKYDIVE_PROMPT: the commands, tasks, notes and wording of the Skydive prompt on our executor."""
import asyncio,json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import result_notes,results,rolling,skydive_prompt as sp
import test_input_contract as contract
from test_pace import ON

PROMPT='You are Skydive.\nSession capabilities (data):\n```json\n{"capabilities": ["drawing"]}\n```\nRest\n'

def parse(text,**session):
    s=SimpleNamespace(**dict(dict(image_size=(500,500),screen=(1000,1000),cursor=(100,100),history=[]),**session))
    reader=sp.Commands(s)
    acts=[a for part in (text[:7],text[7:]) for a in reader.feed(part)]
    reader.finish()
    return acts

class Reading(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(parse('move10,20\nclick right\ndrag\nrelease\nhold cmd\npress z\nenter\nscroll-120,5\nsleep\nsleep12.5\nwait 1.5\ninspect\n'),[
            dict(action='move',x=10,y=20,image_size=[500,500]),dict(action='click',button='right'),
            dict(action='button_down',button='left'),dict(action='release'),dict(action='hold',value='Meta'),
            dict(action='key',value='z'),dict(action='key',value='Enter'),dict(action='scroll',dy=120,dx=5),
            dict(action='sleep',ms=32),dict(action='sleep',ms=12.5),dict(action='wait_until',deadline_ms=1500),dict(action='inspect')])

    def test_text_is_literal_and_long_text_is_whole(self):
        self.assertEqual(parse('text  a "b" \n'),[dict(action='type',value=' a "b" ')])
        self.assertEqual(''.join(a['value'] for a in parse('text '+'x'*1200+'\n')),'x'*1200)

    def test_a_signed_axis_counts_from_the_last_move_in_screen_points(self):
        row=dict(action=dict(action='move',x=50,y=50,image_size=[500,500]),status='queued')
        self.assertEqual(parse('move+10,+0\n',history=[row]),[dict(action='move',x=110,y=100,image_size=[1000,1000])])
        self.assertEqual(parse('move200,-500\n'),[dict(action='move',x=400,y=0,image_size=[1000,1000])])

    def test_a_move_past_the_screen_stops_at_its_edge(self):
        self.assertEqual(parse('drag\nmove500,687\nrelease\n')[1:],[dict(action='move',x=499,y=499,image_size=[500,500]),dict(action='release')])

    def test_what_this_session_cannot_do_is_an_error(self):
        for line in ('pen red 1,1 2,2','spotlight','fn','press é','move1,2 500','confirm cancel','sleep10001','done ok'):
            with self.subTest(line),self.assertRaises(ValueError):parse(line+'\n')

    def test_only_the_capabilities_change_in_the_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'p.md'
            path.write_text(PROMPT)
            with patch.dict(os.environ,SKYDIVE_PROMPT=str(path)):text=sp.system()
            self.assertTrue(text.startswith('You are Skydive.') and text.endswith('Rest'))
            self.assertEqual(json.loads(text.split('```json\n')[1].split('\n```')[0]),sp.CAPABILITIES)
            path.write_text('no block')
            with patch.dict(os.environ,SKYDIVE_PROMPT=str(path)),self.assertRaises(ValueError):sp.system()

class Keys(unittest.TestCase):
    def test_more_keys_only_with_the_skydive_prompt_and_never_the_clipboard(self):
        from mouse import key_name,hold_name,check_clipboard
        for name in (key_name,hold_name):
            with patch.dict(os.environ,SKYDIVE_PROMPT=''):
                for value in ('v','F5','Delete'):
                    with self.assertRaises(ValueError):name(value)
            with patch.dict(os.environ,SKYDIVE_PROMPT='/p.md'):self.assertEqual(name('v'),'v')
        for key in 'cvxV':
            for held in ('Meta','Control'):
                with self.assertRaises(ValueError):check_clipboard(key,{held:None})
        check_clipboard('v',{});check_clipboard('z',{'Meta':None})

class Desk(unittest.TestCase):
    def setUp(self):self.desk=sp.Desk('draw')
    def do(self,line,turns=()):
        return self.desk.run(parse(line+'\n')[0],turns)

    def test_note_files(self):
        self.assertIn('saved',self.do('write task1/progress.md one'))
        self.do('append task1/progress.md two')
        self.do('append task1/progress.md three')
        self.assertEqual(self.do('read task1/progress.md offset -2 limit 1'),'two')
        self.assertEqual(self.do('list'),'task1/')
        self.assertEqual(self.do('list / recursive'),'task1/progress.md')
        self.assertEqual(self.do('search / tw'),'task1/progress.md: two')
        self.assertIn('three',self.do('task task1'))
        for line in ('read ../x','read none.md','write /../../etc/x y'):self.assertTrue(self.do(line).startswith('error'))
        self.assertEqual(len(self.desk.taken()),11)
        self.assertEqual(self.desk.taken(),[])

    def test_patch_is_all_or_nothing(self):
        self.do('write a.md one')
        change='patch *** Begin Patch\n*** Update File: a.md\n*** Move to: b.md\n@@\n-one\n+two\n*** Add File: c.md\n+new\n*** End Patch'
        self.assertEqual(self.do(change),'ok')
        self.assertEqual(self.desk.files,{'b.md':'two','c.md':'new'})
        self.assertTrue(self.do(change.replace('a.md','b.md')).startswith('error'))
        self.assertEqual(self.desk.files,{'b.md':'two','c.md':'new'})

    def test_the_last_stopped_task_ends_the_session(self):
        self.assertTrue(self.do('stop task2').startswith('error'))
        self.do('title task1 Poster')
        self.assertEqual(self.do('tasks active'),'task1 [active] Poster: draw')
        self.assertIsNone(self.desk.over)
        self.do('stop task1 success')
        self.assertEqual((self.desk.over,self.do('tasks active')),('done','none'))

    def test_parts_are_tasks_that_the_worker_ends(self):
        rows=[dict(text='sky',state='done',remark='blue'),dict(text='title',state='open',remark='')]
        self.desk.parts(rows,3)
        self.assertEqual(self.desk.shown()[1:],['task2 [queued] Part of task1: sky (check after reply 3: done, blue)','task3 [queued] Part of task1: title'])
        self.do('activate task2')
        for line in ('stop task1 success','stop task2 success'):self.do(line)
        self.desk.parts(rows,4)                                        # a later check changes no state
        self.assertEqual((self.desk.tasks['task2']['state'],self.desk.over),('done',None))
        self.do('stop task3')
        self.assertEqual(self.desk.over,'stopped')

    def test_the_model_decides_when_to_end(self):
        self.assertEqual(self.do('stop task1 success'),'ok')
        self.assertEqual(self.desk.over,'done')
        self.do('hangup')
        self.assertEqual(self.desk.over,'hangup')

    def test_history(self):
        turns=[dict(user=dict(content=[dict(type='text',text='{"capture_ms":1500}')]),assistant=dict(content='move1,2\nclick'))]
        self.assertIn('2 items',self.do('history windows',turns))
        self.assertEqual(self.do('history item session1/window0/item000002 text',turns),'move1,2\nclick')
        self.assertEqual(self.do('history items role assistant lines 0 click',turns),'session1/window0/item000002 assistant')
        self.assertIn('Frame time: 1.500',self.do('history item item1 text',turns))

    def test_what_was_sent_stays_as_it_was_and_no_picture_is_added(self):
        def say(turn):return dict(role='user',content=[dict(type='text',text=json.dumps(dict(capture_ms=turn,observation_turn=turn))),dict(type='image_url',image_url=dict(url=f'screen{turn}'))])
        messages=[dict(role='system',content='s')]
        before=None
        for turn in (1,2,3):
            messages.append(say(turn))
            sent=sp.on_wire(dict(messages=messages),self.desk)['messages']
            self.assertEqual([p['image_url']['url'] for m in sent[1:] if m['role']=='user' for p in m['content'][1:]],[f'screen{n}' for n in range(1,turn+1)])
            if before:self.assertEqual(sent[:len(before)],before)
            before=sent
            messages.append(dict(role='assistant',content='click'))
            before=[*before,messages[-1]]
            self.do(f'title task1 step {turn}')      # the task list changes, the earlier observation does not
        turns=[dict(user=say(1),assistant=messages[2])]
        self.assertNotIn('screen1',str(self.do('history item item1 text',turns)))

class Requests(contract.Contract):
    async def test_a_whole_reply_runs_and_the_wire_has_the_prompt_wording(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'p.md').write_text(PROMPT)
            with patch.dict(os.environ,dict(ON,FREEFALL_INPUT='1',INTEGRATED='1',SKYDIVE_ACCUMULATE_IMAGES='latest',TERRA_WS='1',SKYDIVE_PROMPT=d+'/p.md',SKYDIVE_SHOW_RESULTS='1',SKYDIVE_RESULT_NOTES='1')),\
                    patch.object(results.Results,'update'),patch.object(results.Results,'jpeg',return_value=b'after'),\
                    patch.object(result_notes.Notes,'update'),patch.object(result_notes.Notes,'shown',return_value='1. open: sky'):
                from operator_prompt import compose
                import wire
                s=self.s
                s.stop=s.pace=None
                seen=[]
                replies=['move10,20\nclick right\nhold cmd\npress z\nwrite task1/a.md seen\npen red 1,1\nmove5,5\n','move30,30\nstop task1 success\n']
                class Socket:
                    def stream(self,body,step):
                        seen.append(body)
                        class Reply:
                            status_code,is_error=200,False
                            async def __aenter__(self):return self
                            async def __aexit__(self,*a):pass
                            def raise_for_status(self):pass
                            async def aiter_lines(self):
                                yield 'data: '+json.dumps(dict(choices=[dict(delta=dict(content=replies[step-1]),finish_reason='stop')]))
                                yield 'data: [DONE]'
                        return Reply()
                from watch import Channel
                system,_=compose('unused')
                with patch('steering.api_key',return_value='test'):s.channel=Channel(s,system)
                s.channel.socket=Socket()
                run=asyncio.create_task(rolling.run(s))
                for n in range(1,40):
                    await asyncio.sleep(.06)
                    if run.done():break
                    frame=self.capture()
                    frame.n,frame.delta=n,dict(pixels=0)
                    s.frames.append(frame)
                    s.changed.set();s.changed.clear()
                self.assertEqual(await asyncio.wait_for(run,5),'done')
        self.assertEqual(seen[0]['messages'][0],dict(role='system',content=system))
        self.assertEqual([p['type'] for p in seen[0]['messages'][-1]['content']],['text','image_url']*2)
        self.assertEqual(json.dumps(seen[-1]['messages']).count(results.LABEL),1)   # only with the newest screen
        self.assertIn('task1 [active] test',seen[0]['messages'][-1]['content'][0]['text'])
        told='\n'.join(m['content'][0]['text'] for m in seen[-1]['messages'] if m['role']=='user')
        self.assertRegex(told,r'Confirmed commands:\n[0-9.]+ move10,20\n[0-9.]+ click right\n[0-9.]+ hold cmd\n[0-9.]+ press z')
        self.assertEqual(len(seen),2)                                  # its stop ends the session at once
        self.assertEqual([(r['action'].get('x'),r['status']) for r in s.history if r['action']['action']=='move'][-1],(30,'ACK'))   # and the move before it still runs
        self.assertIn('Held modifiers: cmd',told)
        self.assertIn('write task1/a.md seen -> saved, 4 characters',told)
        self.assertIn('not a command of this session: pen red 1,1',told)
        self.assertEqual(told.count('task1 [active]'),told.count('Tasks:'))  # each observation as it was sent
        self.assertEqual(told.count('1. open: sky'),1)                 # the list goes with the newest screen only
        self.page.mouse.down.assert_awaited_once_with(button='right')
        self.page.keyboard.press.assert_awaited_once_with('z')
        self.page.keyboard.up.assert_awaited_once_with('Meta')          # held keys are released at the end

for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(Requests,name,None)

if __name__=='__main__':unittest.main()
