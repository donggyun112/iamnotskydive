import asyncio
import math
import time

KEYS=('Enter','Tab','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Space','Backspace','Home','End',
      'ctrl+z','ctrl+a','ctrl+y','ctrl+shift+z','ctrl+shift+a')
KEY_NAMES={k.lower():k for k in KEYS}

def key_name(value):
    key=KEY_NAMES.get(str(value).lower())
    if key is None:raise ValueError('unsupported key')
    return key.replace('ctrl+','Control+').replace('shift+','Shift+')

def input_value(act):
    if act['action']=='key':return key_name(act['value'])
    if act['action']=='type':return str(act['value'])[:500]
    return max(-800,min(800,int(act['dy'])))

def xy(act,keys,screen):
    values=[]
    for key,size in zip(keys,screen,strict=True):
        v=act.get(key)
        if type(v) not in (float,int) or not 0<=v<=1000:
            raise ValueError('invalid pointer coordinate')
        values.append(min(size-1,round(v*size/1000)))
    return tuple(values)

async def send(s,act,record,ready):
    op=act['action']
    page=s.p
    mouse=page.mouse
    dest=xy(act,('x','y'),s.screen) if op in ('click','move','drag') else None
    end=xy(act,('toX','toY'),s.screen) if op=='drag' else None
    if op=='path':
        from pointer_path import samples
        route=samples(act,s.screen)
        dest,end=route[0],route[-1]
    if s.held and op in ('down','click','drag','path'):raise ValueError('button already held')
    if not s.held and op=='up':raise ValueError('button already released')
    approach=None
    if op=='click' and getattr(s,'reactive',False):
        from redirect import Approach
        approach=s.approach=Approach(s,record,dest)
    trace=getattr(s,'trace_pointer',lambda event:None)
    tracker=None
    tracking_frame=None
    def tracking_lost(reason):
        record['tracking_lost']=str(reason)
        s.log('tracking_lost',step=record['step'],held=s.held,reason=str(reason))
        s.detail=dict(center=[act['toX'],act['toY']],reason='Visual anchor lost. Inspect actual outcome before continuing.')
        s.supersede_pending()
    async def move(target,follow=False):
        nonlocal tracking_frame
        start=s.cursor
        n=max(1,math.ceil(math.dist(start,target)/16))
        duration=getattr(s,'min_move_ms',0)/1000
        interval=getattr(s,'move_interval_ms',16)/1000
        n=max(n,math.ceil(duration/interval))
        for i in range(1,n+1):
            if approach and approach.revoked:
                from redirect import brake
                await brake(s,approach,mouse,trace)
                return
            if follow and s.frames[-1].n!=tracking_frame:
                from feedback import pixels
                latest=s.frames[-1]
                tracking_frame=latest.n
                try:
                    moved=tracker.locate(pixels(latest))
                except ValueError as exc:
                    tracking_lost(exc)
                    return
                if moved!=target:
                    s.log('retarget',step=record['step'],frame=latest.n,old=target,new=moved,held=s.held)
                    target=moved
                    record['resolved_end']=list(target)
            pos=tuple(a+(b-a)/(n-i+1) for a,b in zip(s.cursor,target))
            await mouse.move(*pos)
            s.cursor=pos
            trace("mousemove")
            if i==1 and getattr(s,'decision_history',False):
                s.log('move_ack',step=record['step'],xy=pos)
            if i<n:await asyncio.sleep(interval)
    async def press():
        await mouse.down()
        s.held=True
        trace("mousedown")
        s.log('pressed',step=record['step'],xy=s.cursor)
    async def release():
        await mouse.up()
        s.held=False
        trace("mouseup")
        s.log('released',step=record['step'],xy=s.cursor)
    record['status']='in flight'
    started=time.monotonic()
    if getattr(s,'parallel_dsl',False):
        record['start_ms']=round((started-s.started)*1000)
    ready.set_result(started)
    if dest:
        s.log('move_start',step=record['step'],dest=dest)
        if approach:
            try:
                approach.check()
                if not approach.revoked:await move(dest)
                if not await approach.authorize():return
            finally:
                s.approach=None
        else:await move(dest)
    if op=='drag' and act.get('path_mode')=='track':
        from visual_control import Tracker
        from feedback import pixels
        try:
            tracker=Tracker(pixels(s.feedback.sources[record['step']]),end)
            latest=s.frames[-1]
            end=tracker.locate(pixels(latest))
            tracking_frame=latest.n
            record['resolved_end']=list(end)
        except ValueError as exc:
            record['status']='superseded'
            s.feedback.start=None
            s.effects.pending.pop(record['step'],None)
            tracking_lost(exc)
            return
    if getattr(s,'visual_control',False) and op in ('click','drag','path'):
        from visual_control import signature,sample
        s.recent_targets.append((signature(act),sample(s.frames[-1])))
    s.last_dispatch=time.monotonic()
    s.log('dispatch',step=record['step'],op=op,point=dest,end=end)
    if op=='move':return
    if op=='down':await press()
    elif op=='up':await release()
    elif op=='path':
        s.log('path_start',step=record['step'],waypoints=len(act['points']),samples=len(route))
        await press()
        try:
            for pos in route[1:]:
                await mouse.move(*pos)
                s.cursor=pos
                trace('mousemove')
                await asyncio.sleep(getattr(s,'move_interval_ms',16)/1000)
        finally:
            await release()
    elif op in ('click','drag'):
        try:
            await press()
            if end:
                await move(end,tracker is not None)
                if tracker is not None:
                    actual=tuple(round(v) for v in s.cursor)
                    record['resolved_end']=list(actual)
                    s.feedback.points[-1]=actual
        finally:await release()
    elif op=='scroll':await mouse.wheel(0,input_value(act))
    elif op=='wait':await asyncio.sleep(min(3,max(.1,float(act.get('ms',500))/1000)))
    elif op=='type':await page.keyboard.insert_text(input_value(act))
    elif op=='key':await page.keyboard.press(input_value(act))
    else:raise ValueError('unsupported input')
