import asyncio as aio, time, copy, json, os
from incremental import Buffer
from scheduling import Replan, StaleContext
from collections import deque
from statistics import median

def previous_timing(samples,history,turn):
    """Use the frozen history at request construction, never later receipts."""
    rows=[]
    delays=[]
    for sample in samples:
        if sample['turn']>=turn or not 1<=sample['step']<=len(history):continue
        record=history[sample['step']-1]
        row=dict(sample,status=record['status'])
        for field in ('start_ms','receipt_ms'):
            if field in record:row[field]=record[field]
        rows.append(row)
        if 'start_ms' in row and row['status']!='superseded':
            delays.append(row['start_ms']-row['capture_ms'])
    summary=dict(n=len(delays),few_samples=len(delays)<3)
    if delays:
        summary.update(median=median(delays),min=min(delays),max=max(delays))
    return dict(commands=rows,capture_to_start_ms=summary,receipt_is='executor result only, not visual completion')

def input_delay(samples,history,turn):
    """Median capture-to-start time of the last 5 first commands that ran, None below 3."""
    rows=previous_timing(samples,history,turn)['commands']
    recent=[r['start_ms']-r['capture_ms'] for r in rows if 'start_ms' in r and r['status']!='superseded'][-5:]
    return round(median(recent)) if len(recent)>=3 else None

def no_wait():
    return os.getenv("SKYDIVE_REQUEST_OVERLAP")=="1" and os.getenv("SKYDIVE_NO_WAIT")=="1"

def only_moves(s,rows):
    # Outside a hold, moves do not depend on each other: only the newest target matters.
    return (not s.held and not s.held_keys and all(r["action"]["action"]=="move" and
            r["status"] in ("ACK","queued","in flight","superseded") for r in rows))

def ready_frame(s,last,overlap,*,early=False):
    if no_wait() and s.frames and s.frames[-1].n>last and only_moves(s,s.history[s.frames[-1].finished:]):
        return s.frames[-1]
    # finished is sampled before capture. A receipt during capture needs another frame.
    if overlap and s.history and os.getenv('QWEN_DSL')=='1' and s.history[-1]['action']['action'] in ('click','release'):
        overlap=False
    required=0 if early and overlap else len(s.history)-int(overlap)
    if s.frames and s.frames[-1].n>last and s.frames[-1].finished>=max(required,s.finished):
        return s.frames[-1]

async def result_frame(s,last,*,overlap=False,early=False):
    while (frame:=ready_frame(s,last,overlap,early=early)) is None:
        await s.changed.wait()
    return frame

async def check_overlap(s,v,i,op=None):
    if no_wait() and op=="move" and only_moves(s,s.history[v.boundary:v.prior]):return True
    frame=await result_frame(s,v.source)
    pending=s.history[v.boundary:v.prior]
    changed=s.timeline.last_major>v.source
    if (changed and op=='move' and getattr(s,'skydive_input',False)
            and not s.held and not s.held_keys
            and len(pending)==1 and pending[0]['status']=='ACK' and pending[0]['action']['action']=='move'):
        relaxed=os.getenv('SKYDIVE_MOVE_OVERLAP')=='1'
        expiry=os.getenv('SKYDIVE_MOVE_EXPIRY','off')
        now=time.monotonic()
        age=(now-v.source_view.at)*1000
        reason=None if relaxed else 'screen_changed'
        if relaxed and expiry=='age' and age>=1000:reason='frame_age'
        if relaxed and expiry=='visual':
            from visual_control import continuity_loss
            reason=continuity_loss(s.frames,v.source_view)
        s.log('move_check',turn=i,frame=v.source,latest=frame.n,age_ms=age,
              check_ms=(time.monotonic()-now)*1000,reason=reason)
        if not reason:
            s.log('overlap_move',turn=i,frame=v.source,latest=frame.n)
            return True
        if relaxed:raise StaleContext('recheck movement on a fresh frame: '+reason)
    failed=any(r['status']!='ACK' for r in pending)
    if failed or changed:
        s.log('obsolete',turn=i,frame=v.source,reason='overlap_changed',latest=frame.n)
        error=Replan if failed else StaleContext
        raise error('previous input failed or the screen changed during inference')
    s.log('overlap_ready',turn=i,frame=frame.n)

def input_gate(s,v,i):
    """What an input waits for while earlier ones are unseen. None: nothing."""
    from freefall_input import never_wait
    if not never_wait():return lambda op:check_overlap(s,v,i,op)
    if not s.pace or s.pace.state!='track':return None
    async def gate(op):
        # Overlapping replies repeat a click before its result shows. Moves only replace each other.
        return True if op=='move' else await check_overlap(s,v,i,op)
    return gate

async def overlapping_requests(s,one):
    uncapped=os.getenv('SKYDIVE_UNCAPPED_REQUESTS')=='1'
    interval=int(os.getenv('SKYDIVE_REQUEST_INTERVAL_MS','700'))/1000
    if interval<=0:raise ValueError('SKYDIVE_REQUEST_INTERVAL_MS must be positive')
    limit=4 if interval<.7 else 2
    active=set()
    step=last=revision=0
    due=0
    try:
        while not s.stop:
            delay=max(0,due-time.monotonic())
            if active:
                timeout=None if s.detail or (not uncapped and len(active)>=limit) else delay
                done,_=await aio.wait(active,timeout=timeout,return_when=aio.FIRST_COMPLETED)
                if done:
                    for task in done:
                        active.remove(task)
                        task.result()
                    continue
            elif delay:
                await aio.sleep(delay)
            if s.detail:
                s.high_res_requested=True
                await s.fresh(time.monotonic())
            overlap=len(s.history)>revision and s.history[-1]['action']['action']!='wait_until'
            if active:
                # A running stream can still enqueue inputs. Recheck on each frame.
                frame=ready_frame(s,last,overlap)
                if frame is None:
                    await aio.wait(active,timeout=.01)
                    continue
            else:
                frame=await result_frame(s,last,overlap=overlap and not s.detail)
            step+=1
            last=frame.n
            revision=len(s.history)
            s.log('request_window',step=step,frame=last,active=sorted(int(t.get_name()) for t in active))
            due=time.monotonic()+interval
            active.add(aio.create_task(one(step,frame),name=str(step)))
        return s.stop
    finally:
        for task in active:
            if not task.done():task.cancel()
        await aio.gather(*active,return_exceptions=True)

async def adaptive_requests(s,one):
    pace=s.pace
    interval=int(os.getenv('SKYDIVE_REQUEST_INTERVAL_MS','250'))/1000
    if interval<=0:raise ValueError('SKYDIVE_REQUEST_INTERVAL_MS must be positive')
    active=set()
    step=getattr(s,'resume_step',0)
    last=0
    sent=asked_at=measured=came=0
    newest=measuring=None
    try:
        while True:
            if measuring and measuring.done():
                measuring.result()
                measuring=None
            for task in [t for t in active if t.done()]:
                active.remove(task)
                task.result()
            if s.stop:return s.stop
            pace.update(s)
            if s.results:s.results.update(s)
            if s.notes:s.notes.update(s)
            if s.frames and s.frames[-1] is not newest:newest,came=s.frames[-1],time.monotonic()
            if s.detail:
                if active:
                    await aio.wait(active,return_when=aio.FIRST_COMPLETED)
                    continue
                s.high_res_requested=True
                await s.fresh(time.monotonic())
            tracking=pace.state=='track'
            # On its own clock, so that fewer requests do not mean fewer samples.
            if tracking and measuring is None and time.monotonic()>=measured+.25:
                measured=time.monotonic()
                measuring=aio.create_task(aio.to_thread(pace.measure,list(s.frames)[-12:]))
            gap=pace.interval(interval)
            # The model chose this pause itself.
            paused=any(r['action']['action']=='wait_until' for r in s.history[s.finished:])
            free=len(active)<(4 if tracking else 1) and (not tracking or time.monotonic()>=sent+gap)
            frame=None
            if free and not paused and (s.detail or not pace.resting(asked_at)):
                frame=ready_frame(s,last,True,early=True)
            # The next screen is closer than this one is old. Sending this one only adds delay.
            if tracking and frame and not s.detail and time.monotonic()>came+.02:frame=None
            if frame is None:
                screen=aio.ensure_future(s.changed.wait())
                try:await aio.wait({screen,*active},timeout=.05,return_when=aio.FIRST_COMPLETED)
                finally:screen.cancel()
                continue
            step+=1
            last=frame.n
            asked_at=frame.at
            sent=time.monotonic()
            pace.observing_since=None
            s.log('request_window',step=step,frame=last,active=sorted(int(t.get_name()) for t in active),pace=pace.state,
                  interval_ms=round(1000*gap) if tracking else None)
            active.add(aio.create_task(one(step,frame),name=str(step)))
    finally:
        if s.notes:await s.notes.close()
        if measuring:active.add(measuring)
        for task in active:
            if not task.done():task.cancel()
        await aio.gather(*active,return_exceptions=True)

async def run(s):
    s.stop=None
    from pace import Pace,adaptive,check_options
    s.pace=None
    if adaptive():
        check_options()
        s.pace=Pace()
    from results import Results,show_results,with_results
    s.results=Results() if s.pace and show_results() else None
    import result_notes
    import skydive_prompt
    s.desk=skydive_prompt.Desk(s.goal,s.out) if skydive_prompt.enabled() else None
    if s.desk and not s.pace:raise ValueError('SKYDIVE_PROMPT needs SKYDIVE_ADAPTIVE=1')
    s.notes=result_notes.Notes(lambda m:result_notes.ask(s.channel.socket,m)) if s.pace and result_notes.result_notes() else None
    buf=Buffer(s)
    s.parallel_dsl=os.getenv('PARALLEL_DSL')=='1'
    from parallel_dsl import skydive_mode
    s.skydive_input=skydive_mode()
    if s.skydive_input and os.getenv('SKYDIVE_MOVE_EXPIRY','off') not in ('off','age','visual'):
        raise ValueError('unknown SKYDIVE_MOVE_EXPIRY')
    if s.skydive_input and not s.parallel_dsl:raise ValueError('Skydive input requires --parallel-dsl')
    if s.skydive_input and os.getenv('SKYDIVE_TASK_DB'):
        from task_notes import archive,database
        shared_db=database(s.out)
    else:shared_db=None
    paired=s.skydive_input and os.getenv('SKYDIVE_ACCUMULATE_IMAGES')=='paired'
    if (not s.parallel_dsl or s.skydive_input) and os.getenv('FREEFALL_INPUT')=='1':
        from temporal import ActionWindow
        from freefall_input import add_action_frames,paired_frames
        latest_only=s.skydive_input and os.getenv('SKYDIVE_ACCUMULATE_IMAGES')=='latest'
        s.action_window=None if latest_only or paired else ActionWindow()
        if os.getenv('RECENT_INPUT_TIMING')=='1' and s.fact_history:
            # Superseded moves never start, so keep more samples than the 5 that count.
            s.timing_samples=deque(maxlen=20 if s.skydive_input else 5)
    task_result=None
    latest_reply=0
    async def one(i,f):
        nonlocal task_result,latest_reply
        v=copy.copy(s)
        v.count=0
        def accept(turn,act):
            nonlocal task_result
            if act['action']=='desk':
                if s.notes:s.desk.parts(s.notes.tasks,s.notes.planned)
                s.log('desk',turn=turn,op=act['op'],value=act['value'],result=s.desk.run(act,s.channel.chat.data['turns']))
                return
            if s.skydive_input and act['action'] in ('memo','history'):
                if s.stop or turn<buf.last or turn<latest_reply or task_result is not None:
                    raise Replan('newer turn already accepted')
                from task_notes import lookup
                task_result=lookup(s.out,s.channel.chat,act)
                return
            buf.submit(v,turn,act)
        v.accept=accept
        if s.skydive_input:v.input_buffer=buf
        c=copy.copy(s.channel)
        c.s=v
        c.attempt=i
        v.channel=c
        state=dict(goal=s.goal,asset=s.asset and s.asset.name,history=[row.copy() for row in s.history],saved_files=s.files.copy(),changes=[],latest=f.obs,latest_frame=f.n)
        state.update(journal=s.journal.copy(),journal_seq=len(s.journal),future_plan=buf.plan.copy(),plan_version=buf.version,
            active_turns=[])
        s.log('plan',step=i,frames=[f.n],revision=len(s.history),seq=len(s.journal),version=buf.version)
        v.snapshot(i,state,f)
        if s.desk:
            task_result=s.desk.taken() or None
            state['told'],s.desk.told=s.desk.told,s.finished
        if task_result is not None:
            if isinstance(task_result,dict) and 'image' in task_result:state['task_image']=task_result.pop('image')
            state['task_result']=task_result
            task_result=None
        observe=v.observe_goal
        def read(turn,act,*,completed=False):
            clean=dict(act)
            future=clean.pop('future',None)
            observe(turn,clean,completed=completed,after_inputs=True)
            if isinstance(future,list) and all(isinstance(x,str) for x in future):
                v.future=future
        v.observe_goal=read
        if v.parallel_dsl:
            state['parallel_dsl']=True
            if v.boundary<v.prior:
                s.log('overlap',turn=i,frame=f.n,finished=v.boundary,prior=v.prior)
                c.before_input=input_gate(s,v,i)
            if (not s.skydive_input and s.history and s.history[-1]['status']=='ACK' and s.history[-1]['action']['action']=='move'
                  and not s.held and not s.detail and f.delta.get('pixels')):
                from visual_control import motion_cues
                cues=motion_cues(s.frames,f)
                if cues:state['motion_cues']=cues
            if getattr(v,'plan_only',False):
                state['previous_plan_only']=True
                v.plan_only=False
            v.protocol_error=None  # The snapshot already includes the previous error.
            s.detail=v.detail=None
        if getattr(s,'timing_samples',None) is not None:
            if s.skydive_input:state['input_delay_ms']=input_delay(s.timing_samples,state['history'],i)
            else:state['previous_input_timing']=previous_timing(s.timing_samples,state['history'],i)
        if s.pace:
            # The Skydive prompt expects every earlier screen where it was received.
            if s.desk:state['observation_limit']=0
            else:state['input_limit']=s.pace.input_limit(int(os.getenv('SKYDIVE_REQUEST_INTERVAL_MS','250'))/1000)
            s.pace.delay_ms=state.get('input_delay_ms')
        body=c.chat.prepare(i,state)
        if paired and os.getenv('FREEFALL_INPUT')=='1':
            frames=paired_frames(s.frames,f)
            if frames:
                add_action_frames(body['messages'][-1],frames,f,s.started,skydive=True,size=v.image_size)
                s.log('action_frames',step=i,frames=[frames[0].n],latest=f.n)
        elif getattr(s,'action_window',None) is not None:
            window=s.action_window
            start=window.start
            frames=window.take(f)
            if s.skydive_input and start is not None and f.finished<len(s.history):
                # The request can use a capture taken before the input even started.
                window.begin(max(start,f.at))
            if frames:
                add_action_frames(body['messages'][-1],frames,f,s.started,skydive=s.skydive_input,size=v.image_size if s.skydive_input else None)
                s.log('action_frames',step=i,frames=sorted(x.n for x in frames),latest=f.n)
        (s.out/f'input-{i}.json').write_text(json.dumps(body['messages'][-1]['content'][0]['text'],ensure_ascii=False))
        body.update(stream=True,stream_options={'include_usage':True})
        # Split only on the wire. Keep one stored turn per inference for replay.
        outgoing=body
        if s.skydive_input and os.getenv('SKYDIVE_SPLIT_OBSERVATIONS')=='1':
            from freefall_input import split_observations
            outgoing=dict(body,messages=split_observations(body['messages']))
            s.log('split_observations',step=i,messages=len(outgoing['messages']),
                  added=len(outgoing['messages'])-len(body['messages']))
        if s.desk and s.notes:s.desk.parts(s.notes.tasks,s.notes.planned)
        shown=s.notes.shown(tasks=not s.desk) if s.notes and s.pace.state!='track' else ''
        if s.desk:
            outgoing=skydive_prompt.on_wire(outgoing,s.desk,shown)
        if s.results and s.pace.state!='track' and (jpeg:=s.results.jpeg()):
            outgoing=with_results(outgoing,jpeg)
            (s.out/f'results-{i}.jpg').write_bytes(jpeg)
        if shown and not s.desk:outgoing=result_notes.with_notes(outgoing,shown)
        try:
            if (os.getenv('SKYDIVE_LINE_TIMEOUT')=='1' and os.getenv('ROLLING_TRIAL')=='1'
                    and s.skydive_input and v.parallel_dsl and not state.get('detail_request')
                    and outgoing.get('model')=='openai/gpt-6.1-terra'
                    and os.getenv('SKYDIVE_REQUEST_OVERLAP')!='1' and 'task_result' not in state
                    and not s.held_buttons and not s.held_keys and len(s.history)==s.finished):
                deadline=aio.timeout(4)
                c.line_deadline=deadline
                try:
                    async with deadline:
                        obj,sent,received=await c.post('chat/completions',outgoing,i)
                except TimeoutError:
                    if not deadline.expired():raise
                    s.log('first_line_timeout',step=i,frame=f.n)
                    return
            else:
                try:obj,sent,received=await c.post('chat/completions',outgoing,i)
                except TimeoutError:
                    # Other requests go on. A second stall in a row means the service is not answering.
                    if (os.getenv('SKYDIVE_REQUEST_OVERLAP')!='1' or not s.skydive_input or getattr(s,'stalled',False)
                            or 'task_result' in state or state.get('detail_request')):raise
                    s.stalled=True
                    s.log('request_dropped',step=i,frame=f.n)
                    return
                s.stalled=False
        finally:
            buf.finish(i)
        if v.parallel_dsl and i>latest_reply:
            latest_reply=i
            s.protocol_error=v.protocol_error
            s.plan_only=getattr(v,'plan_only',False)
        raw,metrics=c.chat.finish(i,state,body,obj,sent,received)
        if shared_db is not None:
            archive(shared_db,s.goal,obj.get('stream_text',raw))
        s.log('context',**metrics)
        if s.notes and s.pace.state!='track':s.notes.add(s,i,f)
        if s.pace and i==latest_reply:s.pace.replied('' if raw is None else raw)
        if hasattr(v,'future') and not (v.parallel_dsl and v.boundary<v.prior and not v.count):
            buf.update(v,i,v.future)
            if i==buf.version:s.criteria=v.criteria
        s.reported_inputs=max(s.reported_inputs,v.boundary)
        if f.n>s.timeline.committed:s.timeline.commit(f.n)
        if s.desk and s.desk.over and not s.stop:
            # Commands sent before the last task was stopped still run.
            while s.finished<len(s.history):await aio.sleep(.02)
            from mouse import release_holds
            await release_holds(s)
            s.stop=s.desk.over
        return obj.get('repeat_cycle')
    if s.pace:return await adaptive_requests(s,one)
    if s.skydive_input and os.getenv('SKYDIVE_REQUEST_OVERLAP')=='1':
        return await overlapping_requests(s,one)
    from freefall_input import early_observe
    early=early_observe()
    i=last=due=0
    overlap=False
    while not s.stop:
        if due>time.monotonic():
            await aio.sleep(due-time.monotonic())
        if s.parallel_dsl:
            if s.detail:
                s.high_res_requested=True
                await s.fresh(time.monotonic())
            f=await result_frame(s,last,overlap=overlap and not s.detail,early=early)
        else:
            while not s.frames or s.frames[-1].n<=last:
                await s.changed.wait()
            f=s.frames[-1]
            due=time.monotonic()+0.7
        last=f.n
        i+=1
        prior=len(s.history)
        cycle=await one(i,f)
        if cycle:
            # Start again from a new capture after the accepted inputs have settled.
            last=s.frames[-1].n
            overlap=False
            continue
        # Observation-only turns may continue while inputs drain. check_overlap
        # still needs a post-receipt frame before dispatching new commands.
        overlap=(len(s.history)>prior or (early and len(s.history)>s.finished)) and s.history[-1]['action']['action']!='wait_until'
    return s.stop
