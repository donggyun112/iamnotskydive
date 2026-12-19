import asyncio as aio, time, copy, json, os
from incremental import Buffer
from inference_progress import Progress, victim

async def run(s):
    s.stop=None
    buf=Buffer(s)
    s.parallel_dsl=os.getenv('PARALLEL_DSL')=='1'
    if s.parallel_dsl:
        from operator_prompt import compose
        from parallel_dsl import CONTRACT
        dsl_system,digest=compose(CONTRACT)
        s.log('dsl_prompt',sha256=digest)
    active=set()
    progress={}
    replacing=None
    async def one(i,f):
        if s.parallel_dsl and buf.needs_review():
            s.parallel_dsl=False
            s.log('json_review',step=i,frame=f.n)
        v=copy.copy(s)
        v.count=0
        v.accept=lambda turn,act:buf.submit(v,turn,act)
        c=copy.copy(s.channel)
        c.s=v
        c.progress=progress[i]
        c.attempt=i
        v.channel=c
        state=dict(goal=s.goal,asset=s.asset and s.asset.name,history=[row.copy() for row in s.history],saved_files=s.files.copy(),changes=[],latest=f.obs,latest_frame=f.n)
        state.update(journal=s.journal.copy(),journal_seq=len(s.journal),future_plan=buf.plan.copy(),plan_version=buf.version,
            active_turns=sorted(int(j.get_name()) for j in active if not j.done() and j!=aio.current_task()))
        s.log('plan',step=i,frames=[f.n],revision=len(s.history),seq=len(s.journal),version=buf.version)
        v.snapshot(i,state,f)
        observe=v.observe_goal
        def read(turn,act,*,completed=False):
            clean=dict(act)
            future=clean.pop('future',None)
            observe(turn,clean,completed=completed,after_inputs=True)
            if isinstance(future,list) and all(isinstance(x,str) for x in future):
                v.future=future
        v.observe_goal=read
        if v.parallel_dsl:state['parallel_dsl']=True
        body=c.chat.prepare(i,state)
        if v.parallel_dsl:body['messages'][0]=dict(role='system',content=dsl_system)
        (s.out/f'input-{i}.json').write_text(json.dumps(body['messages'][-1]['content'][0]['text'],ensure_ascii=False))
        body.update(stream=True,stream_options={'include_usage':True})
        obj,sent,received=await c.post('chat/completions',body,i)
        _,metrics=c.chat.finish(i,state,body,obj,sent,received)
        s.log('context',**metrics)
        if hasattr(v,'future'):
            buf.update(v,i,v.future)
            if i==buf.version:s.criteria=v.criteria
        s.reported_inputs=max(s.reported_inputs,v.boundary)
        if f.n>s.timeline.committed:s.timeline.commit(f.n)
    try:
        i=0
        last=0
        due=0
        while not s.stop:
            for job in list(active):
                if job.done():
                    active.remove(job)
                    progress.pop(int(job.get_name()))
                    if job is replacing:
                        replacing=None
                        if not job.cancelled():
                            job.result()
                    else:
                        job.result()
            if replacing is None and len(active)==2 and s.frames and s.frames[-1].n>last:
                now=time.monotonic()
                old=victim(list(progress.values()),now)
                if old:
                    replacing=next(j for j in active if int(j.get_name())==old.step)
                    s.log('replace_inference',step=old.step,frame=s.frames[-1].n,
                          reasons={p.step:p.reason(now) for p in progress.values()},
                          age=round(now-old.sent,3))
                    replacing.cancel()
                    due=now
            if len(active)<2 and time.monotonic()>=due and s.frames and s.frames[-1].n>last:
                i+=1
                f=s.frames[-1]
                last=f.n
                due=time.monotonic()+0.7
                progress[i]=Progress(i)
                active.add(aio.create_task(one(i,f),name=str(i)))
            await aio.sleep(.01)
        return s.stop
    finally:
        for job in active:
            if not job.done():
                s.log('close_inflight',step=int(job.get_name()))
                job.cancel()
        await aio.gather(*active,return_exceptions=True)
