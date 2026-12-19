import asyncio as aio, time, copy, json, os
from incremental import Buffer

async def result_frame(s,last):
    # finished is sampled before capture. A receipt during capture needs another frame.
    while not s.frames or s.frames[-1].n<=last or s.frames[-1].finished<len(s.history):
        await s.changed.wait()
    return s.frames[-1]

async def run(s):
    s.stop=None
    buf=Buffer(s)
    s.parallel_dsl=os.getenv('PARALLEL_DSL')=='1'
    async def one(i,f):
        v=copy.copy(s)
        v.count=0
        v.accept=lambda turn,act:buf.submit(v,turn,act)
        c=copy.copy(s.channel)
        c.s=v
        c.attempt=i
        v.channel=c
        state=dict(goal=s.goal,asset=s.asset and s.asset.name,history=[row.copy() for row in s.history],saved_files=s.files.copy(),changes=[],latest=f.obs,latest_frame=f.n)
        state.update(journal=s.journal.copy(),journal_seq=len(s.journal),future_plan=buf.plan.copy(),plan_version=buf.version,
            active_turns=[])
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
        (s.out/f'input-{i}.json').write_text(json.dumps(body['messages'][-1]['content'][0]['text'],ensure_ascii=False))
        body.update(stream=True,stream_options={'include_usage':True})
        try:
            obj,sent,received=await c.post('chat/completions',body,i)
        finally:
            buf.finish(i)
        _,metrics=c.chat.finish(i,state,body,obj,sent,received)
        s.log('context',**metrics)
        if hasattr(v,'future'):
            buf.update(v,i,v.future)
            if i==buf.version:s.criteria=v.criteria
        s.reported_inputs=max(s.reported_inputs,v.boundary)
        if f.n>s.timeline.committed:s.timeline.commit(f.n)
    i=last=due=0
    while not s.stop:
        if due>time.monotonic():
            await aio.sleep(due-time.monotonic())
        if s.parallel_dsl:
            f=await result_frame(s,last)
        else:
            while not s.frames or s.frames[-1].n<=last:
                await s.changed.wait()
            f=s.frames[-1]
            due=time.monotonic()+0.7
        last=f.n
        i+=1
        await one(i,f)
    return s.stop
