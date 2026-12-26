import asyncio
import math
import os
import time

KEYS=('Enter','Tab','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Space','Backspace','Home','End',
      'ctrl+z','ctrl+a','ctrl+y','ctrl+shift+z','ctrl+shift+a')
KEY_NAMES={k.lower():k for k in KEYS}
MODIFIERS=('Shift','Control','Alt','Meta')
BUTTONS=('left','right','middle')
MORE_KEYS=MODIFIERS+('Delete','PageUp','PageDown')+tuple(f'F{n}' for n in range(1,13))  # only offered by SKYDIVE_PROMPT
HOLDS=MODIFIERS+tuple(k for k in KEYS if '+' not in k)

def extra(value):
    """Single characters and MORE_KEYS, accepted only when the Skydive prompt offers them."""
    return bool(os.getenv('SKYDIVE_PROMPT')) and isinstance(value,str) and (value in MORE_KEYS or len(value)==1 and '!'<=value<='~')

def check_clipboard(key,held):
    """The clipboard is the user's own, and every screen goes to the model."""
    if key.lower() in ('c','v','x') and any(k in held for k in ('Control','Meta')):raise ValueError('clipboard keys are not available')

def hold_name(value):
    if extra(value):return value
    for name in HOLDS:
        if isinstance(value,str) and name.lower()==value.lower():return name
    raise ValueError('unsupported hold')

def starts_press(act):
    return act['action'] in ('down','click','drag','path','button_down')

def conflicts(scope,act,pressed=False):
    if scope=='pointer':return starts_press(act) and not pressed
    return starts_press(act) or act['action'] in ('move','scroll','type','key','hold')

TEXT_FIELD="""()=>{
  let e=document.activeElement;
  for(;;){
    if(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;
    else if(e&&/^I?FRAME$/.test(e.nodeName)){
      if(!e.contentDocument)return null;  // another origin, cannot tell
      e=e.contentDocument.activeElement;
    }else break;
  }
  if(!e)return false;
  if(e.isContentEditable||e.ownerDocument.designMode==='on')return true;
  if(e.nodeName==='INPUT')return !/^(button|checkbox|color|file|image|radio|range|reset|submit)$/.test(e.type)&&!e.readOnly;
  return e.nodeName==='TEXTAREA'&&!e.readOnly;
}"""

async def text_field_focused(page):
    """True or False, or None when it cannot be told. Never stops the typing."""
    try:return await page.evaluate(TEXT_FIELD)
    except Exception:return None

class InterruptedInput(Exception):
    pass

def check_input(record):
    if record.get('code')=='user_input':raise InterruptedInput

async def release_holds(s):
    """Release only inputs owned by this session. Keep failed releases visible."""
    async with s.release_lock:
        errors=[]
        for button in sorted(s.held_buttons):
            try:
                await s.p.mouse.up(button=button)
                s.held_buttons.remove(button)
                s.trace_pointer('mouseup')
            except Exception as exc:errors.append(exc)
        for key in reversed(tuple(s.held_keys)):
            try:
                await s.p.keyboard.up(key)
                del s.held_keys[key]
            except Exception as exc:errors.append(exc)
        if errors:raise errors[0]

def key_name(value):
    if extra(value):return value
    key=KEY_NAMES.get(str(value).lower())
    if key is None:raise ValueError('unsupported key')
    return key.replace('ctrl+','ControlOrMeta+').replace('shift+','Shift+')  # a Mac selects and undoes with Command

def input_value(act):
    if act['action']=='key':return key_name(act['value'])
    if act['action']=='type':return str(act['value'])[:500]
    return max(-800,min(800,int(act['dy'])))

def xy(act,keys,screen):
    values=[]
    pixels=act.get('image_size') if act.get('action')=='move' else None
    for key,size,extent in zip(keys,screen,pixels or (1000,1000),strict=True):
        v=act.get(key)
        if type(v) not in (float,int) or not 0<=v<=extent or (pixels and v==extent):
            raise ValueError('invalid pointer coordinate')
        values.append(min(size-1,round(v*size/extent)))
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
    # Skydive mode runs every command the model sent. Its own previous click often changes how the next target looks.
    if op=='click' and getattr(s,'reactive',False) and not getattr(s,'skydive_input',False):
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
        # Every step waits for the page, so short steps make a drag crawl. A straight line stays the same line.
        n=max(1,math.ceil(math.dist(start,target)/(64 if getattr(s,'skydive_input',False) else 16)))
        duration=getattr(s,'min_move_ms',0)/1000
        interval=getattr(s,'move_interval_ms',16)/1000
        n=max(n,math.ceil(duration/interval))
        # A bare tracking move needs only its destination. Preserve held gestures and timed moves.
        if getattr(s,'parallel_dsl',False) and op=='move' and not s.held and not duration and not act.get('prediction') and not act.get('intent'):
            n=1
        for i in range(1,n+1):
            check_input(record)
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
    button={} if act.get('button','left')=='left' or op!='click' else dict(button=act['button'])
    async def press():
        check_input(record)
        await mouse.down(**button)
        s.held=True
        trace("mousedown")
        s.log('pressed',step=record['step'],xy=s.cursor)
    async def release():
        await mouse.up(**button)
        s.held=False
        trace("mouseup")
        s.log('released',step=record['step'],xy=s.cursor)
    record['status']='in flight'
    started=time.monotonic()
    if getattr(s,'parallel_dsl',False) or getattr(s,'fact_history',False):
        record['start_ms']=round((started-s.started)*1000)
    ready.set_result(started)
    if dest:
        stationary=op=='click' and act.get('at_cursor')
        if stationary and dest!=tuple(round(v) for v in s.cursor):raise ValueError('pointer changed before click')
        if not stationary:s.log('move_start',step=record['step'],dest=dest)
        if approach:
            try:
                approach.check()
                if not stationary and not approach.revoked:await move(dest)
                if not await approach.authorize():return
            finally:
                s.approach=None
        elif not stationary:await move(dest)
    check_input(record)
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
    elif op=='release':
        await release_holds(s)
    elif op=='up':await release()
    elif op=='button_down':
        held=act['button']
        if held not in BUTTONS:raise ValueError('unsupported button')
        if held not in s.held_buttons:
            check_input(record)
            await mouse.down(button=held)
            s.held_buttons.add(held)
            trace('mousedown')
            if record.get('scope')=='pointer':
                await mouse.up(button=held)
                s.held_buttons.discard(held)
                trace('mouseup')
    elif op=='hold':
        key=hold_name(act['value'])
        check_clipboard(key,s.held_keys)
        if key not in s.held_keys:
            await page.keyboard.down(key)
            s.held_keys[key]=None
    elif op=='path':
        s.log('path_start',step=record['step'],waypoints=len(act['points']),samples=len(route))
        await press()
        try:
            for pos in route[1:]:
                check_input(record)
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
    elif op=='scroll':await mouse.wheel(max(-800,min(800,act.get('dx',0))),input_value(act))
    elif op=='wait':await asyncio.sleep(min(3,max(.1,float(act.get('ms',500))/1000)))
    elif op=='sleep':await asyncio.sleep(act['ms']/1000)
    elif op=='wait_until':
        remaining=s.started+act['deadline_ms']/1000-time.monotonic()
        if remaining>0:await asyncio.sleep(remaining)
    elif op=='type':
        if await text_field_focused(page) is False:record['text_field_focused']=False  # told to the model, still typed
        check_input(record)
        # Real key presses, for pages that listen for keys. With a key held they would be shortcuts.
        write=page.keyboard.insert_text if getattr(s,'held_keys',{}) else page.keyboard.type
        await write(input_value(act))
    elif op=='key':
        key=input_value(act)
        if any(k in getattr(s,'held_keys',{}) for k in key.split('+')):
            raise ValueError('release overlapping held key before press')
        check_clipboard(key,getattr(s,'held_keys',{}))
        await page.keyboard.press(key)
    else:raise ValueError('unsupported input')
