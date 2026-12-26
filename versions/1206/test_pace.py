"""Work, observe and track (SKYDIVE_ADAPTIVE=1)."""
import asyncio,json,os,time,unittest
from types import SimpleNamespace
from unittest.mock import patch

import pace,rolling
import test_input_contract as contract

ON=dict(SKYDIVE_ADAPTIVE='1',SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NO_WAIT='1',SKYDIVE_NEWER_MOVE='1',SKYDIVE_APPEND_HISTORY='1',
        SKYDIVE_REQUEST_INTERVAL_MS='50',INPUT_CONTRACT='skydive',PARALLEL_DSL='1')

def session():
    s=SimpleNamespace(stop=None,detail=None,frames=[],history=[],finished=0,held=False,held_keys={},started=0,events=[],
                      changed=asyncio.Event(),pace=pace.Pace(),results=None,notes=None)
    s.log=lambda event,**k:s.events.append((event,k))
    return s

def shoot(s,n,at,pixels):
    s.frames.append(SimpleNamespace(n=n,at=at,finished=s.finished,delta=dict(pixels=pixels)))
    s.changed.set()
    s.changed=asyncio.Event()


class Detect(unittest.TestCase):
    def play(self,changes,history=(),finished=0,step=.05):
        s=session()
        s.history=list(history)
        s.finished=finished
        states=[]
        for i,changed in enumerate(changes):
            shoot(s,i+1,1+i*step,int(changed)*500)
            s.pace.update(s)
            states.append(s.pace.state)
        return states

    def test_starts_soon_and_ends_after_stillness(self):
        states=self.play([1]*12+[0]*30)
        self.assertIn(states.index('track'),(8,9))         # 0.4 s, one frame of rounding
        self.assertEqual(states[12:30],['track']*18)        # a short rest does not end it
        self.assertEqual(states[-1],'work')

    def test_still_or_blinking_screens_stay_in_work(self):
        self.assertEqual(set(self.play([0]*40)),{'work'})
        self.assertEqual(set(self.play(([1]+[0]*9)*6)),{'work'})

    def test_closer_requests_are_smaller(self):
        p=pace.Pace()
        self.assertEqual(p.input_limit(.25),20000)          # still: one at a time
        p.state='track'
        self.assertEqual(p.input_limit(.25),4166)           # 240 a minute stay within a million tokens
        with patch.object(p,'interval',return_value=5):self.assertEqual(p.input_limit(.25),20000)

    def test_own_input_is_not_motion(self):
        click=dict(action=dict(action='click'),status='in flight')
        self.assertEqual(set(self.play([1]*20,[click])),{'work'})
        done=dict(click,status='ACK',receipt_ms=1500)       # the screen settles 0.2 s after the receipt
        states=self.play([1]*30,[done],1)
        self.assertIn(states.index('track'),(14+8,14+9))
        waiting=dict(action=dict(action='wait_until'),status='in flight')
        self.assertIn('track',self.play([1]*20,[waiting]))  # changes during a pause are not ours

    def test_speed_is_measured_from_the_images(self):
        import base64,cv2,numpy as np
        def play(speed,shots=60):                            # a square crossing a 1000 px screen, px per second
            p,frames=pace.Pace(),[]
            p.delay_ms=750
            for i in range(shots):
                at=i*.067
                image=np.zeros((600,1000,3),np.uint8)
                x=int(100+abs((speed*at+700)%1400-700))
                cv2.rectangle(image,(x,280),(x+24,304),(255,255,255),-1)
                frames.append(SimpleNamespace(n=i+1,at=at,pic=base64.b64encode(cv2.imencode('.jpg',image)[1]).decode()))
                if i>2:p.measure(frames[-12:])
            return p
        self.assertAlmostEqual(play(300).speed(),.3,delta=.03)
        self.assertEqual(play(700).interval(.25),.25)        # too fast to follow: ask as often as allowed
        self.assertIsNone(play(300,12).speed())              # too few samples

    def test_interval_follows_the_measured_speed(self):
        p=pace.Pace()
        self.assertEqual(p.interval(.25),.25)                # nothing measured yet
        def at(speed,delay=750):
            p.delay_ms=delay
            p.speeds.clear()
            p.speeds.extend((i,speed) for i in range(16))
            return round(p.interval(.25),3)
        self.assertEqual(at(1.2),.25)                        # never below the configured interval
        self.assertEqual(at(.5),.3)
        self.assertEqual(at(.3),.5)
        self.assertEqual(at(.01),.75)                        # one reply at a time
        self.assertEqual(at(.01,100),.25)
        at(.14)
        p.speeds.append((16,.6))                             # something fast starts after a slow while
        self.assertEqual(p.interval(.25),.25)
        at(.01)
        p.onsets.extend(i*1.2 for i in range(5))             # slow motion, but something new every 1.2 s
        self.assertEqual(round(p.interval(.25),3),.45)       # what a 0.75 s reply leaves of that
        self.assertEqual(at(1.2),.25)
        self.assertEqual(at(0),.45)                          # changes in place, nothing travels
        p.onsets.clear()
        p.onsets.extend((0,1.2,4.8,8.4,9.6,12))              # the same period with more than half the events missed
        self.assertEqual(at(0),.45)
        for period,gap in ((.8,.25),(5,.75)):                # no time to spare, and plenty of it
            p.onsets.clear()
            p.onsets.extend(i*period for i in range(5))
            self.assertEqual(at(0),gap)
        p.onsets.clear()
        self.assertEqual(at(0),.25)                          # change nobody can explain

    def test_new_events_stand_out_from_steady_motion(self):
        def onsets(pixels,history=()):
            s=session()
            s.history=list(history)
            s.pace=p=pace.Pace()
            for i,n in enumerate(pixels):
                shoot(s,i+1,i*.067,n)
                p.update(s)
            return len(p.onsets)
        self.assertEqual(onsets([900,1100]*40),0)
        self.assertEqual(onsets(([1000]*11+[4000])*6),6)
        self.assertEqual(onsets(([0]*11+[300])*6),6)         # a number that updates in place
        self.assertEqual(onsets(([0]*11+[300])*6,[dict(action=dict(action='move'),status='in flight')]),0)

    def test_options_and_replies(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_NO_WAIT='0')),self.assertRaisesRegex(ValueError,'SKYDIVE_NO_WAIT=1'):
            pace.check_options()
        with patch.dict(os.environ,ON):pace.check_options()
        self.assertTrue(pace.only_observes('') and pace.only_observes('wait\n'))
        self.assertFalse(pace.only_observes('move1,2\n') or pace.only_observes('memo list'))


class Launch(unittest.TestCase):
    def options(self,**env):
        # Without DOT_ENV the launcher stops right after it has set the options.
        import contextlib,io,runpy,sys
        from pathlib import Path
        with patch.dict(os.environ,env,clear=True),patch.object(sys,'argv',['launch.py','pong']):
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
                runpy.run_path(str(Path(__file__).resolve().parents[2]/'launch.py'))
            if os.getenv('SKYDIVE_ADAPTIVE')=='1':pace.check_options()
            return os.getenv('SKYDIVE_ADAPTIVE'),os.getenv('SKYDIVE_PREDICT_HOLD')

    def test_the_launcher_follows_the_screen_by_default(self):
        self.assertEqual(self.options(),('1','1'))
        self.assertEqual(self.options(SKYDIVE_ADAPTIVE='0',SKYDIVE_PREDICT_HOLD='0'),('0','0'))
        self.assertEqual(self.options(SKYDIVE_REQUEST_OVERLAP='0'),(None,None))     # single inference stays as it was
        self.assertEqual(self.options(INPUT_CONTRACT='legacy'),(None,None))


@patch.dict(os.environ,ON)
class Loop(unittest.IsolatedAsyncioTestCase):
    async def play(self,reply,changed,seconds,setup=None,think=.1,speed=2,every=.02):
        s=session()
        s.started=time.monotonic()
        if setup:setup(s)
        starts,most,running=[],0,0
        self.ages=[]
        async def one(step,frame):
            nonlocal most,running
            running+=1
            most=max(most,running)
            starts.append(time.monotonic()-s.started)
            if s.pace.state=='track':self.ages.append(time.monotonic()-frame.at)
            await asyncio.sleep(think)
            running-=1
            s.pace.replied(reply)
        s.pace.measure=lambda frames:s.pace.speeds.append((frames[-1].at,speed))
        async def camera():
            n=0
            while True:
                n+=1
                now=time.monotonic()
                shoot(s,n,now,500 if changed(now-s.started) else 0)
                await asyncio.sleep(every)
        shots=asyncio.create_task(camera())
        loop=asyncio.create_task(rolling.adaptive_requests(s,one))
        await asyncio.sleep(seconds)
        if loop.done():await loop
        for t in (loop,shots):t.cancel()
        await asyncio.gather(loop,shots,return_exceptions=True)
        return starts,most

    async def test_work_asks_one_at_a_time_and_motion_overlaps(self):
        starts,most=await self.play('move1,2',lambda t:False,.7)
        self.assertEqual(most,1)
        self.assertGreater(len(starts),3)
        starts,most=await self.play('move1,2',lambda t:True,1.2,think=.4)
        self.assertGreater(most,2)
        def measured(s):
            s.pace.delay_ms=400
            s.pace.speeds.extend((0,.001) for _ in range(16))
        slower,most=await self.play('move1,2',lambda t:True,1.2,measured,.4,speed=.001)
        self.assertLessEqual(most,2)                         # slow motion: about one reply at a time
        self.assertLess(len(slower),len(starts)/2)

    async def test_tracking_sends_a_screen_that_has_just_arrived(self):
        starts,_=await self.play('',lambda t:True,3,think=.4,every=.067)
        self.assertGreater(len(self.ages),6)
        self.assertLess(max(self.ages),.035)
        self.assertLess((starts[-1]-starts[-6])/5,.31)      # and not less often

    async def test_observing_rests_until_the_screen_changes(self):
        starts,_=await self.play('wait',lambda t:.7<t<.76,1.2)
        self.assertEqual(len(starts),3)       # the first change, then the result of the later ones
        self.assertTrue(.7<=starts[1]<.8<=starts[2]<.95)
        with patch.object(pace,'RECHECK',.4):
            starts,_=await self.play('',lambda t:False,.8)
        self.assertEqual(len(starts),2)
        self.assertGreater(starts[1],.45)

    async def test_tracking_does_not_rest_and_an_absolute_wait_holds(self):
        starts,_=await self.play('',lambda t:True,1)
        self.assertGreater(len(starts),6)
        def pause(s):s.history=[dict(action=dict(action='wait_until'),status='in flight')]
        starts,_=await self.play('',lambda t:True,.3,pause)
        self.assertEqual(starts,[])


@patch.dict(os.environ,PARALLEL_DSL='1',COMMAND_JSONL='0',INPUT_CAUSALITY='1',FREEFALL_INPUT='1',INTEGRATED='1',FACT_HISTORY='1',
            COMPACT_PROGRESS='1',ROLLING_TRIAL='1',VISUAL_CONTROL='0',REACTIVE='0',SKYDIVE_ACCUMULATE_IMAGES='latest',
            SKYDIVE_DELTA_HISTORY='0',SKYDIVE_HISTORY_MAX='2',INPUT_CONTRACT='skydive')
class Request(contract.Contract):
    async def test_input_stays_within_the_limit_and_history_brings_a_screen_back(self):
        from freefall_input import tokens
        from task_notes import lookup,parse_request
        with patch.dict(os.environ,dict(ON,SKYDIVE_TASK_DB='')),patch('freefall_input.image_tokens',return_value=900):   # not real images
            chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
            sent=[]
            def ask(i,limit,**more):
                state=dict(self.begin(),input_limit=limit,**more)
                body=chat.prepare(i,state)
                chat.finish(i,state,body,dict(choices=[dict(message=dict(content=f'move{i},1'))]),0,1)
                sent.append(json.dumps(body['messages'][:-1]))
                self.assertNotIn('input_limit',body['messages'][-1]['content'][0]['text'])
                return body['messages'],sum(map(tokens,body['messages']))
            first,start=ask(1,10**6)
            step=ask(2,10**6)[1]-start
            limit=2*start+4*step                            # room for a few more, and half of it for two
            sizes=[ask(i,limit)[1] for i in range(3,40)]
            self.assertLessEqual(max(sizes),limit)
            grew=sum(b.startswith(a[:-1]) for a,b in zip(sent,sent[1:]))
            self.assertGreater(grew,len(sent)/2)            # mostly only the end changes, so the rest is cached
            messages,_=ask(40,start+2*step)
            seen=[m for m in messages if m['role']=='user']
            self.assertEqual([sum(p['type']=='image_url' for p in m['content']) for m in seen][-2:],[1,1])
            self.assertLessEqual(sum(p['type']=='image_url' for m in seen for p in m['content']),2)
            found=lookup(self.s.out,chat,parse_request('history','item 1'))
            self.assertEqual(found['items'][0]['output'],'move1,1')
            image=found.pop('image')
            self.assertEqual(image,[p for p in first[-1]['content'] if p['type']=='image_url'][-1])
            messages,_=ask(41,start+2*step,task_result=found,task_image=image)
            shown=[p for p in messages[-1]['content'] if p['type']=='image_url']
            self.assertEqual((len(shown),shown[0]),(2,image))   # the recalled screen, then the latest one
            self.assertIn('task_result',messages[-1]['content'][0]['text'])
            self.assertEqual(sum(p['type']=='image_url' for m in messages if m['role']=='user' for p in m['content']),2)

    async def test_a_line_keeps_the_place_of_an_old_screen(self):
        from freefall_input import fit
        picture='data:image/jpeg;base64,'+self.picture()
        look=lambda i:dict(role='user',content=[dict(type='text',text=json.dumps(dict(observation_turn=i,capture_ms=i*100))),
                                                dict(type='image_url',image_url=dict(url=picture))])
        events=[m for i in range(1,11) for m in (look(i),dict(role='assistant',content=f'move{i},1'))]
        kept=fit(dict(role='system',content='x'),events,6000)
        self.assertEqual(len(kept),len(events))
        self.assertEqual(json.loads(kept[0]['content'][0]['text']),dict(observation_turn=1,capture_ms=100,screen='no longer shown, history item 1 shows it again'))
        self.assertEqual(kept[-4:],events[-4:])
        events[1]=dict(role='assistant',content='move1,1\nplan first a, then b')
        kept=fit(dict(role='system',content='x'),events,2500)
        self.assertEqual(kept,[events[1]]+events[-4:])          # the plan outlives everything else

    async def test_only_the_first_request_asks_for_a_plan(self):
        with patch.dict(os.environ,ON),patch('freefall_input.image_tokens',return_value=900):
            chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
            for i in (1,2):
                state=dict(self.begin(),input_limit=20000)
                body=chat.prepare(i,state)
                chat.finish(i,state,body,dict(choices=[dict(message=dict(content='move1,1'))]),0,1)
                self.assertEqual('first screen of the task' in json.dumps(body['messages'][-1]),i==1)

    def picture(self):
        import base64,cv2,numpy as np
        return base64.b64encode(cv2.imencode('.jpg',np.zeros((660,1024,3),np.uint8))[1]).decode()

    async def test_run_switches_state_and_rests(self):
        with patch.dict(os.environ,ON),patch.object(pace,'RECHECK',30),patch.object(pace.Pace,'measure'),\
             patch('freefall_input.image_tokens',return_value=900):
            s=self.s
            s.pace=None
            seen=[]
            moving=False
            class Channel:
                async def post(self,path,body,step):
                    self.s.request_attempt=step
                    seen.append((s.pace.state,sum(p['type']=='image_url' for m in body['messages'] if m['role']=='user' for p in m['content'])))
                    await asyncio.sleep(.03)
                    text=f'move{step}0,50' if step<8 else 'wait'
                    for act in contract.parse(text):self.s.accept(step,act)
                    return dict(choices=[dict(message=dict(content=text))],stream_text=text),0,1
            s.channel=Channel()
            s.channel.chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
            async def camera():
                while True:
                    self.turn+=1
                    frame=self.capture()
                    frame.delta=dict(pixels=500 if moving else 0)
                    s.frames.append(frame)
                    s.changed.set()
                    s.changed=asyncio.Event()
                    await asyncio.sleep(.02)
            shots=asyncio.create_task(camera())
            loop=asyncio.create_task(rolling.run(s))
            await asyncio.sleep(1.2)
            if loop.done():await loop
            self.assertEqual(seen,[('work',k) for k in range(1,9)])   # eight looks, all within the limit, then rest
            moving=True
            await asyncio.sleep(1)
            if loop.done():await loop
            for task in (loop,shots):task.cancel()
            await asyncio.gather(loop,shots,return_exceptions=True)
            self.assertEqual(seen[-1],('track',2))
            self.assertGreater(len(seen),12)

    async def test_system_prompt_is_english_and_guidance_is_optional(self):
        with patch.dict(os.environ,dict(ON,SKYDIVE_PREDICT_HOLD='1',RECENT_INPUT_TIMING='1')):
            text=contract.compact_contract()
            self.assertIn('while\nthat prediction holds',text)
            self.assertIn('There is always a delay',text)
            for word in ('ball','bounce','rebound','paddle','landing','stroke'):    # the guidance must fit any task
                self.assertNotIn(word,text.lower())
            self.assertTrue(text.isascii() or not any('\uac00'<=c<='\ud7a3' for c in text))
        with patch.dict(os.environ,dict(ON,SKYDIVE_PREDICT_HOLD='0')):
            self.assertNotIn('that prediction holds',contract.compact_contract())

    async def test_prompt_and_waiting_follow_the_option(self):
        from freefall_input import never_wait
        with patch.dict(os.environ,ON):
            self.assertIn('asked again when the screen changes',contract.compact_contract())
            self.assertTrue(never_wait())
        with patch.dict(os.environ,dict(ON,SKYDIVE_ADAPTIVE='0')):
            self.assertNotIn('asked again when the screen changes',contract.compact_contract())
            self.assertFalse(never_wait())


    async def test_only_tracking_clicks_wait_for_results(self):
        s=session()
        s.timeline=SimpleNamespace(last_major=0)
        s.history=[dict(action=dict(action='click'),status='in flight')]
        s.skydive_input=True
        shoot(s,1,1,0)
        view=SimpleNamespace(source=1,boundary=0,prior=1,source_view=s.frames[-1])
        with patch.dict(os.environ,ON):
            self.assertIsNone(rolling.input_gate(s,view,2))
            s.pace.state='track'
            gate=rolling.input_gate(s,view,2)
            self.assertTrue(await asyncio.wait_for(gate('move'),.1))
            click=asyncio.create_task(gate('click'))
            await asyncio.sleep(.05)
            self.assertFalse(click.done())
            s.history[0]['status']='ACK'
            s.finished=1
            shoot(s,2,2,0)
            await asyncio.wait_for(click,.5)
        with patch.dict(os.environ,dict(ON,SKYDIVE_ADAPTIVE='0')):
            self.assertIsNotNone(rolling.input_gate(s,view,2))


for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(Request,name,None)

if __name__=='__main__':unittest.main()
