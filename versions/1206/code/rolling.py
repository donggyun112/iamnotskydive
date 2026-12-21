import asyncio as aio, time, copy, json, os
from incremental import Buffer
from scheduling import Replan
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

async def result_frame(s,last,*,overlap=False):
    # finished is sampled before capture. A receipt during capture needs another frame.
    required=len(s.history)-int(overlap)
    while not s.frames or s.frames[-1].n<=last or s.frames[-1].finished<max(required,s.finished):
        await s.changed.wait()
    return s.frames[-1]

async def check_overlap(s,v,i,op=None):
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
        if relaxed:raise Replan('recheck movement on a fresh frame: '+reason)
    if any(r['status']!='ACK' for r in pending) or changed:
        s.log('obsolete',turn=i,frame=v.source,reason='overlap_changed',latest=frame.n)
        raise Replan('previous input failed or the screen changed during inference')
    s.log('overlap_ready',turn=i,frame=frame.n)

async def run(s):
    s.stop=None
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
    if not s.parallel_dsl and os.getenv('FREEFALL_INPUT')=='1':
        from temporal import ActionWindow
        from freefall_input import add_action_frames
        s.action_window=ActionWindow()
        if os.getenv('RECENT_INPUT_TIMING')=='1' and s.fact_history:
            s.timing_samples=deque(maxlen=5)
    task_result=None
    async def one(i,f):
        nonlocal task_result
        v=copy.copy(s)
        v.count=0
        def accept(turn,act):
            nonlocal task_result
            if s.skydive_input and act['action'] in ('memo','history'):
                from task_notes import lookup
                task_result=lookup(s.out,s.channel.chat,act)
                return
            buf.submit(v,turn,act)
        v.accept=accept
        c=copy.copy(s.channel)
        c.s=v
        c.attempt=i
        v.channel=c
        state=dict(goal=s.goal,asset=s.asset and s.asset.name,history=[row.copy() for row in s.history],saved_files=s.files.copy(),changes=[],latest=f.obs,latest_frame=f.n)
        state.update(journal=s.journal.copy(),journal_seq=len(s.journal),future_plan=buf.plan.copy(),plan_version=buf.version,
            active_turns=[])
        s.log('plan',step=i,frames=[f.n],revision=len(s.history),seq=len(s.journal),version=buf.version)
        v.snapshot(i,state,f)
        if task_result is not None:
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
                c.before_input=lambda op:check_overlap(s,v,i,op)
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
            state['previous_input_timing']=previous_timing(s.timing_samples,state['history'],i)
        body=c.chat.prepare(i,state)
        if getattr(s,'action_window',None) is not None:
            add_action_frames(body['messages'][-1],s.action_window.take(f),f,s.started)
        (s.out/f'input-{i}.json').write_text(json.dumps(body['messages'][-1]['content'][0]['text'],ensure_ascii=False))
        body.update(stream=True,stream_options={'include_usage':True})
        try:
            obj,sent,received=await c.post('chat/completions',body,i)
        finally:
            buf.finish(i)
        if v.parallel_dsl:
            s.protocol_error=v.protocol_error
            s.plan_only=getattr(v,'plan_only',False)
        raw,metrics=c.chat.finish(i,state,body,obj,sent,received)
        if shared_db is not None:
            archive(shared_db,s.goal,obj.get('stream_text',raw))
        s.log('context',**metrics)
        if hasattr(v,'future') and not (v.parallel_dsl and v.boundary<v.prior and not v.count):
            buf.update(v,i,v.future)
            if i==buf.version:s.criteria=v.criteria
        s.reported_inputs=max(s.reported_inputs,v.boundary)
        if f.n>s.timeline.committed:s.timeline.commit(f.n)
    i=last=due=0
    overlap=False
    while not s.stop:
        if due>time.monotonic():
            await aio.sleep(due-time.monotonic())
        if s.parallel_dsl:
            if s.detail:
                s.high_res_requested=True
                await s.fresh(time.monotonic())
            f=await result_frame(s,last,overlap=overlap and not s.detail)
        else:
            while not s.frames or s.frames[-1].n<=last:
                await s.changed.wait()
            f=s.frames[-1]
            due=time.monotonic()+0.7
        last=f.n
        i+=1
        prior=len(s.history)
        await one(i,f)
        # At most one speculative turn per new batch, even when the model returns wait.
        overlap=len(s.history)>prior and s.history[-1]['action']['action']!='wait_until'
    return s.stop
