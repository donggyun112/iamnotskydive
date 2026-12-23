"""Requests and moves that do not wait for earlier replies or moves (SKYDIVE_NO_WAIT=1)."""
import asyncio,json,os,time,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

import test_input_contract as contract
from scheduling import Duplicate,Replan

ON=dict(SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NEWER_MOVE='1',SKYDIVE_REPLACE_QUEUED_MOVE='1',SKYDIVE_NO_WAIT='1')


@patch.dict(os.environ,INPUT_CONTRACT='skydive',PARALLEL_DSL='1',COMMAND_JSONL='0',
            INPUT_CAUSALITY='1',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',
            COMPACT_PROGRESS='1',ROLLING_TRIAL='1',VISUAL_CONTROL='0',REACTIVE='0')
class NoWait(contract.Contract):
    def two(self):
        self.begin()
        old=self.v,self.turn
        self.begin()
        return old,(self.v,self.turn)

    @patch.dict(os.environ,ON)
    async def test_newest_screen_wins(self):
        (old,first),(new,second)=self.two()
        self.buf.submit(old,first,dict(action='move',x=11,y=20))
        self.buf.submit(new,second,dict(action='move',x=33,y=20))
        with self.assertRaises(Replan):self.buf.submit(old,first,dict(action='move',x=12,y=20))
        self.buf.finish(first)
        self.assertEqual(self.buf.owner,second)
        self.buf.finish(second)
        await self.drain()
        self.assertEqual([r['action']['x'] for r in self.s.history if r['status']=='ACK'][-1],33)

    async def test_newer_move_off_keeps_the_sent_move_until_a_reply_knows_it(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_NEWER_MOVE='0')):
            (old,first),(blind,second)=self.two()
            self.buf.submit(old,first,dict(action='move',x=11,y=20))
            with self.assertRaises(Replan):self.buf.submit(blind,second,dict(action='move',x=33,y=20))
            self.buf.finish(first)
            self.buf.finish(second)
            with self.assertRaises(Replan):self.buf.submit(blind,second,dict(action='move',x=33,y=20))
            self.begin()                                        # this request lists the first move
            self.buf.submit(self.v,self.turn,dict(action='move',x=44,y=20,independent=True))  # as wire.py sends it
            self.assertEqual([r['action']['x'] for r in self.s.history],[11,44])

    async def test_one_stalled_request_does_not_end_the_session(self):
        for stalls,ends in ((1,False),(2,True)):
            with self.subTest(stalls=stalls),patch.dict(os.environ,dict(ON,SKYDIVE_REQUEST_INTERVAL_MS='20')):
                if self.s.history or stalls>1:await self.asyncSetUp()
                s,seen=self.s,[]
                class Channel:
                    async def post(self,path,body,step):
                        seen.append(step)
                        if step<=stalls:raise TimeoutError
                        await asyncio.sleep(.02)
                        return dict(choices=[dict(message=dict(content=''))],stream_text=''),0,1
                s.channel=Channel()
                s.channel.chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
                async def camera():
                    while True:
                        self.turn+=1
                        s.frames.append(self.capture())
                        s.changed.set()
                        s.changed=asyncio.Event()
                        await asyncio.sleep(.01)
                import rolling
                shots,loop=asyncio.create_task(camera()),asyncio.create_task(rolling.run(s))
                await asyncio.sleep(.5)
                done=loop.done()
                for t in (shots,loop):t.cancel()
                result=(await asyncio.gather(shots,loop,return_exceptions=True))[1]
                self.assertEqual(done,ends,result)
                if ends:self.assertIsInstance(result,TimeoutError)
                else:self.assertGreater(len(seen),4)

    async def test_off_by_default(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_NO_WAIT='0')):
            (old,first),(new,second)=self.two()
            self.buf.submit(old,first,dict(action='move',x=11,y=20))
            with self.assertRaises(Replan):self.buf.submit(new,second,dict(action='move',x=33,y=20))

    @patch.dict(os.environ,ON)
    async def test_other_inputs_are_not_taken_over(self):
        for held,later in (('down','move'),('move','click')):
            with self.subTest(held=held,later=later):
                await self.asyncSetUp() if self.s.history else None
                (old,first),(new,second)=self.two()
                self.buf.submit(old,first,dict(action=held,x=11,y=20))
                with self.assertRaises(Replan):self.buf.submit(new,second,dict(action=later,x=33,y=20))

    async def blind(self,first='move100,100\nclick',cancel=True):
        """A second reply, asked before the first one's click was cancelled and from the screen that cancelled it."""
        if self.s.history:
            await self.stop_worker()
            await self.asyncSetUp()
        s=self.s
        (old,one),(new,two)=self.two()
        s.reactive=True
        s.frames.append(self.capture())
        async def fresh(after):
            s.timeline.last_major=new.source
            return s.frames[-1]
        s.fresh=fresh
        with patch('redirect.changed_target',return_value=cancel):
            for act in contract.parse(first):self.buf.submit(old,one,act)
            self.buf.finish(one)
            await self.drain()
        return new,two

    IGNORE=dict(ON,SKYDIVE_IGNORE_UNPRESSED='1')

    @patch('redirect.pixels',Mock())
    async def test_cancelled_click_does_not_drop_the_reply_that_saw_why(self):
        for changed,ends,adaptive in ((False,'ACK','0'),(True,'superseded','0'),(False,'ACK','1')):
            with self.subTest(changed=changed,adaptive=adaptive),patch.dict(os.environ,dict(self.IGNORE,SKYDIVE_ADAPTIVE=adaptive)):
                new,turn=await self.blind()
                self.page.mouse.down.assert_not_awaited()
                with patch('redirect.changed_target',return_value=changed):
                    for act in contract.parse('move400,400\nclick'):self.buf.submit(new,turn,act)
                    self.buf.finish(turn)
                    await self.drain()
                self.assertEqual([(r['action']['action'],r['status']) for r in self.s.history],
                                 [('move','ACK'),('click','superseded'),('move','ACK'),('click',ends)])
                self.assertEqual(self.page.mouse.down.await_count,int(not changed))

    @patch('redirect.pixels',Mock())
    async def test_unseen_input_that_ran_still_drops_the_reply(self):
        move=dict(action='move',x=400,y=400)
        cases=[(dict(cancel=False),move,None,None),(dict(first='move100,100\nkey Enter'),move,None,None)]
        cases+=[({},contract.parse(text)[0],None,None) for text in ('click','key Enter','drag','release')]
        cases+=[({},move,row,None) for row in (dict(code='user_input'),dict(status='unconfirmed x'),dict(status='in flight'))]
        cases+=[({},move,None,-1)]                              # its screen is older than the change
        for setup,act,row,age in cases:
            with self.subTest(setup=setup,act=act,row=row,age=age),patch.dict(os.environ,self.IGNORE):
                new,turn=await self.blind(**setup)
                if row:self.s.history[1].update(row)
                if age:new.source+=age
                with self.assertRaises(Replan):self.buf.submit(new,turn,act)
        with patch.dict(os.environ,ON):                         # off by default
            new,turn=await self.blind()
            with self.assertRaises(Replan):self.buf.submit(new,turn,move)

    @patch.dict(os.environ,IGNORE)
    @patch('redirect.pixels',Mock())
    async def test_reply_let_through_is_dropped_once_another_input_arrives(self):
        new,turn=await self.blind()
        self.buf.submit(new,turn,dict(action='move',x=400,y=400))
        with self.assertRaises(Replan):self.buf.submit(new,turn,dict(action='key',value='Enter'))
        self.buf.finish(turn)
        self.begin()
        self.buf.submit(self.v,self.turn,dict(action='move',x=700,y=700,independent=True))
        self.buf.finish(self.turn)
        with self.assertRaises(Replan):self.buf.submit(new,turn,dict(action='click'))

    @patch.dict(os.environ,ON)
    async def test_unfinished_move_does_not_delay_the_next_look(self):
        from rolling import check_overlap,ready_frame
        row=lambda op:dict(action=dict(action=op),status='in flight')
        frame=SimpleNamespace(n=5,finished=0)
        s=SimpleNamespace(frames=[frame],finished=0,held=False,held_keys={},history=[row('move'),row('move')])
        self.assertIs(ready_frame(s,4,True),frame)
        self.assertIsNone(ready_frame(s,5,True))
        self.assertTrue(await check_overlap(s,SimpleNamespace(boundary=0,prior=2),1,'move'))
        s.history[0]=row('click')
        self.assertIsNone(ready_frame(s,4,True))
        s.history[0]=row('move')
        s.held=True
        self.assertIsNone(ready_frame(s,4,True))

    async def test_single_inference_never_waits_for_results(self):
        import rolling
        for flag in ('0','1'):
            with self.subTest(no_wait=flag),patch.dict(os.environ,dict(ON,SKYDIVE_REQUEST_OVERLAP='0',SKYDIVE_NO_WAIT=flag,
                    SKYDIVE_ACCUMULATE_IMAGES='latest')):
                await self.asyncSetUp() if self.s.history else None
                s=self.s
                pressed,release,second=asyncio.Event(),asyncio.Event(),asyncio.Event()
                async def slow(**k):
                    pressed.set()
                    await release.wait()
                self.page.mouse.down.side_effect=slow
                seen=[]
                class Channel:
                    async def post(self,path,body,step):
                        self.s.request_attempt=step
                        if step==1:text='click'
                        elif step==2:
                            seen.append((getattr(self,'before_input',None),json.loads(body['messages'][-1]['content'][0]['text'])))
                            text='move300,300\nclick\nkey Enter'
                        else:
                            second.set()
                            await asyncio.sleep(10)
                        if step==1 or flag=='1':
                            for act in contract.parse(text):self.s.accept(step,act)
                            if step==2:
                                with self.assertRaises(Replan):self.s.accept(step,dict(action='done'))
                        if step==1:await pressed.wait()
                        return dict(choices=[dict(message=dict(content=text))],stream_text=text),0,1
                channel=Channel()
                channel.assertRaises=self.assertRaises
                channel.chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
                s.channel=channel
                async def camera():
                    while True:
                        self.turn+=1
                        s.frames.append(self.capture())
                        s.changed.set()
                        s.changed=asyncio.Event()
                        await asyncio.sleep(.005)
                shots=asyncio.create_task(camera())
                loop=asyncio.create_task(rolling.run(s))
                await asyncio.wait([loop,asyncio.create_task(second.wait())],timeout=2,return_when=asyncio.FIRST_COMPLETED)
                if loop.done():await loop
                before,meta=seen[0]
                self.assertEqual(before is None,flag=='1')
                self.assertEqual(meta.get('pending_now'),1 if flag=='1' else None)
                self.assertEqual(s.history[0]['status'],'in flight')
                self.assertEqual([r['action']['action'] for r in s.history],['click','move','click','key'] if flag=='1' else ['click'])
                loop.cancel()
                shots.cancel()
                await asyncio.gather(loop,shots,return_exceptions=True)
                self.page.mouse.down.side_effect=None
                release.set()
                await self.drain()
                self.assertEqual({r['status'] for r in s.history},{'ACK'})
                await self.stop_worker()

    async def test_duplicates_are_dropped_one_line_at_a_time(self):
        from test_parallel_dsl import Transport
        cases=[('move100,100','move100,100\nclick',['move','click']),           # the click survives the repeated move
               ('move100,100\nmove200,200','move100,100',['move','move','move']),  # going back is not a repeat
               ('move100,100\nclick','move100,100\nclick\nkey Enter',['move','click','key']),
               ('move100,100\nclick','move300,300\nclick',['move','click','move','click']),
               ('move100,100\ndrag\nmove200,200\nrelease','move100,100\ndrag\nmove200,200\nrelease',
                ['move','button_down','move','release','move','move','release']),  # no second press
               ('key Enter','key Enter\nkey Tab',['key','key'])]
        for first,second,expected in cases:
            with self.subTest(first=first,second=second),patch.dict(os.environ,dict(ON,SKYDIVE_REQUEST_OVERLAP='0')):
                await self.asyncSetUp() if self.turn else None
                gate=asyncio.Event()
                async def guard(page,act):await gate.wait()
                self.s.command_hold=guard      # nothing finishes until the second reply was read
                for reply in (first,second):
                    self.begin()
                    self.v.accept=lambda step,act:self.buf.submit(self.v,self.turn,act)
                    await Transport().run_stream(reply+'\n',session=self.v)
                    self.buf.finish(self.turn)
                self.assertEqual([r['action']['action'] for r in self.s.history],expected)
                gate.set()
                await self.drain()
                self.assertEqual({r['status'] for r in self.s.history},{'ACK'})
                self.assertFalse(self.s.held)
                await self.stop_worker()

    @patch.dict(os.environ,ON)
    async def test_overlap_can_move_back_to_an_earlier_target(self):
        views=[]
        for _ in range(4):         # four screens, all taken before any of the moves below
            self.begin()
            views.append((self.v,self.turn))
        def reply(k,text):
            self.v,self.turn=views[k]
            self.submit(text)
        reply(0,'move100,50')
        reply(1,'move200,50')
        with self.assertRaises(Duplicate):reply(2,'move200,50')
        reply(3,'move100,50')
        await self.drain()
        self.assertEqual([r['action']['x'] for r in self.s.history][-1],100)
        self.assertEqual(self.s.history[-1]['status'],'ACK')

    @patch.dict(os.environ,ON)
    async def test_interval_sets_pace_and_limit(self):
        import rolling
        async def run(interval):
            starts,most=[],0
            s=SimpleNamespace(stop=None,detail=None,frames=[],history=[],finished=0,held=False,held_keys={},log=lambda *a,**k:None)
            s.changed=asyncio.Event()
            running=0
            async def one(step,frame):
                nonlocal running,most
                running+=1
                most=max(most,running)
                starts.append(time.monotonic())
                try:await asyncio.sleep(10)
                finally:running-=1
            async def capture():
                n=0
                while True:
                    n+=1
                    s.frames=[SimpleNamespace(n=n,finished=0)]
                    s.changed.set()
                    s.changed=asyncio.Event()
                    await asyncio.sleep(.005)
            camera=asyncio.create_task(capture())
            with patch.dict(os.environ,SKYDIVE_REQUEST_INTERVAL_MS=interval):
                task=asyncio.create_task(rolling.overlapping_requests(s,one))
                await asyncio.sleep(.4)
                if task.done():await task
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            camera.cancel()
            return starts,most
        starts,most=await run('50')
        self.assertEqual(most,4)
        self.assertTrue(all(b-a>=.045 for a,b in zip(starts,starts[1:])))
        self.assertEqual((await run('700'))[1],1)
        with self.assertRaises(ValueError):await run('0')

    @patch.dict(os.environ,SKYDIVE_APPEND_HISTORY='1',SKYDIVE_REQUEST_OVERLAP='1',
                SKYDIVE_ACCUMULATE_IMAGES='latest',SKYDIVE_DELTA_HISTORY='0',SKYDIVE_HISTORY_MAX='2')
    async def test_history_max_keeps_the_newest(self):
        chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
        for i in range(1,5):
            body=chat.prepare(i,self.begin())
            turns=[json.loads(m['content'][0]['text'])['observation_turn'] for m in body['messages'][1:] if m['role']=='user']
            self.assertEqual(turns,list(range(max(1,i-1),i+1)))


for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(NoWait,name,None)

if __name__=='__main__':unittest.main()
