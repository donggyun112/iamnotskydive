"""Build operator requests from current observations and recent input evidence."""
import base64
import io
import json
import math
import os
from functools import lru_cache


def enabled():
    return os.getenv('FREEFALL_INPUT')=='1'

def single_skydive():
    return os.getenv('INPUT_CONTRACT')=='skydive' and os.getenv('SKYDIVE_REQUEST_OVERLAP')!='1'

def never_wait():
    # The model hears what is pending instead of the executor holding its commands.
    from pace import adaptive
    return (single_skydive() or adaptive()) and os.getenv('SKYDIVE_NO_WAIT')=='1'

def early_observe():
    return never_wait() or single_skydive() and os.getenv('SKYDIVE_EARLY_OBSERVE')=='1'

def paired_frames(frames,latest):
    if getattr(latest,'full_jpg',None):return []
    prior=next((f for f in reversed(frames) if f.at<=latest.at-.65),None)
    return [prior] if prior and prior.pic!=latest.pic else []

def add_action_frames(user,frames,latest,started,*,skydive=False,size=None):
    parts=user['content']
    slots=3-sum(p['type']=='image_url' for p in parts)
    if slots<=0 or not frames:return
    context=[]
    for f in sorted(frames[:slots],key=lambda frame:frame.n):
        ms=round((f.at-started)*1000)
        pic=f.pic
        if skydive:
            label=f'Intermediate capture_ms={ms}'
            if os.getenv('QWEN_E')=='1':label+=f' frame={f.n}'
            if hasattr(f,'native_cursor'):
                import base64
                from watch import pointer_image
                cursor=f.native_cursor
                if size:
                    cursor=[min(d-1,round(x*d/w)) for x,d,w in zip(cursor,size,f.obs['screen'])]
                pic=base64.b64encode(pointer_image(base64.b64decode(pic),cursor,size)).decode()
        else:
            label=f'Historical F{f.n} at {ms}ms, finished through #{f.finished}, running={f.obs.get("running")}.'
        context.append(dict(type='text',text=label))
        context.append(dict(type='image_url',image_url=dict(url='data:image/jpeg;base64,'+pic)))
    current=round((latest.at-started)*1000)
    suffix=f' frame={latest.n}' if os.getenv('QWEN_E')=='1' else ''
    context.append(dict(type='text',text=f'Current capture_ms={current}{suffix}' if skydive else
        f'Current F{latest.n} at {current}ms. Compare transient changes with what persisted. Use only the last full screen for targets.'))
    parts[1:1]=context

def input_action(action):
    return {k:v for k,v in action.items() if k not in ('intent','prediction','expected_effect','purposeful_repeat')}

def skydive_input(meta):
    from parallel_dsl import hybrid_mode
    result={k:meta[k] for k in ('goal','capture_ms','current_ms','input_delay_ms','current_utc','browser_capture_rtt_ms',
            'user_input','task_result',
            'previous_format_error','saved_files') if meta.get(k) not in (None,[],{},'')}
    latest=meta.get('latest',{})
    if os.getenv('QWEN_E')=='1':result['latest_frame']=meta['latest_frame']
    if hybrid_mode():
        result.update({k:meta[k] for k in ('criterion_names','future_plan') if k in meta})
    result['latest']=dict(screen=latest.get('screen'),held_modifiers=latest.get('held_modifiers',[]))
    if hybrid_mode() and os.getenv('QWEN_HELD_BUTTONS')=='1' and 'held_buttons' in latest:
        result['latest']['held_buttons']=latest['held_buttons']
    confirmed=[]
    failures=[]
    changed=[]
    for row in meta.get('execution_history',[]):
        if row['status'] in ('queued','in flight'):continue
        line=row.get('command',row['action']['action'])
        if row['status']=='ACK':
            entry=dict(start_ms=row['start_ms'],command=line)
            if os.getenv('QWEN_DSL')=='1' and row['action']['action']=='move':
                entry['source_screen']=row['action'].get('image_size',[1000,1000])
            if row.get('text_field_focused') is False:entry['text_field_focused']=False
            confirmed.append(entry)
        elif row.get('code')=='stale_context':
            if row.get('told'):continue
            failures.append(dict(command=line,status='skipped',code='stale_context'))
            if row.get('press_skipped'):
                target=input_action(row['action'])
                if target.pop('at_cursor',None):  # stored on a 1000 grid, the model thinks in image pixels
                    target.update({k:round(target[k]*size/1000) for k,size in zip('xy',latest.get('screen') or (1000,1000))})
                changed.append(dict(target=target,
                                    reason='the target looked different from the screen you saw'))
        else:
            failures.append(dict(command=line,**{k:row[k] for k in
                ('status','start_ms','code','nack','release_error') if k in row}))
    for item in meta.get('feedback',[]):
        if item.get('code')=='stale_context':
            failures.append(dict(action=item['action'],status='skipped',code='stale_context',turn=item['turn']))
        elif item.get('reason') in ('same pointer input outstanding at capture','same input outstanding at capture'):
            failures.append(dict(action=item['action'],status='skipped',code='pending_at_capture'))
        else:
            failures.append({k:item[k] for k in ('action','status','reason') if k in item})
    if confirmed:result['confirmed_commands']=confirmed
    if failures:result['command_results']=failures
    if early_observe():
        result['pending_at_capture']=len(meta.get('inputs_unfinished_at_capture',[]))
        result['pending_now']=sum(r['status'] in ('queued','in flight') for r in meta.get('execution_history',[]))
        withheld=changed+(meta.get('withheld_inputs') or [])
        if withheld:result['withheld_inputs']=withheld
    return result

def dsl_input(meta):
    """Project the operator request without changing the local execution records."""
    if os.getenv('INPUT_CONTRACT')=='skydive':return skydive_input(meta)
    fields=('goal','asset','saved_files','capture_ms','current_ms','future_plan',
            'feedback','withheld_inputs','inputs_unfinished_at_capture','previous_format_error',
            'motion_cues','detail_request','user_input','task_result')
    result={k:meta[k] for k in fields if k in meta and meta[k] not in (None,[],{},'')}
    latest=dict(meta.get('latest',{}))
    end=latest.pop('after_capture',None)
    start={k:v for k,v in latest.items() if k!='screen'}
    if end is not None and end!=start:latest['after_capture']=end
    result['latest']=latest
    if meta.get('executor_now') and meta['executor_now']!=(end or start):
        result['executor_now']=meta['executor_now']
    history=[]
    for row in meta.get('execution_history',[]):
        record={k:row[k] for k in ('step','proposal_id','status','start_ms','receipt_ms','code','nack','release_error') if k in row}
        record['action']=input_action(row['action'])
        history.append(record)
    if history:result['execution_history']=history
    return result

def current(state):
    drop={'history','proposal_history','changes','interval','full_history','decision_history',
          'reconsider','screen_evidence','last_gesture','observed_predictions','feedback_since'}
    view={k:v for k,v in state.items() if k not in drop}
    rows=state['history']
    cut=state['receipts_before_capture']
    recent=rows[state.get('told',max(0,cut-12)):]
    import prerequisite
    if prerequisite.enabled():
        view['unobserved_inputs']=prerequisite.describe(rows,cut)
    def command(row):
        action=input_action(row['action'])
        return dict(step=row['step'],proposal_id=row.get('proposal_id'),status=row['status'],action=action)
    if state.get('parallel_dsl'):
        view['history']=recent
        view.pop('journal',None)
        view.pop('journal_seq',None)
        # Rejections can outlive one turn when the next reply only updates the plan.
        blocked={r['id'] for r in state.get('reconsider',{}).get('withheld',[])}
        if blocked:
            attempts=[p for p in state['proposal_history'] if p['proposal_id'] in blocked]
            if attempts and attempts[-1]['same_withheld']>=2:
                view['future_plan']=[]
            early=early_observe()
            if early:
                attempts=[p for p in attempts if p.get('turn',0)>=state.get('feedback_since',0)]
            if attempts:
                view['withheld_inputs']=[dict(target=input_action(p['action']) if early else p['action'],
                                              count=p['same_withheld'],reason=p.get('reason')) for p in attempts[-3:]]
    else:
        view['history']=rows if 'journal' in state else [command(row) for row in recent]
    feedback=[]
    for p in state.get('proposal_history',[]):
        if p['status']!='queued' and p.get('feedback_turn',p.get('turn',0))>=state.get('feedback_since',0):
            item=dict(proposal_id=p['proposal_id'],status=p['status'],reason=p.get('reason'),action=p['action']['action'])
            if p.get('code'):item.update(code=p['code'],turn=p['turn'])
            feedback.append(item)
    if not state.get('parallel_dsl'):
        for item in state.get('observed_predictions',[]):
            feedback.append(dict(item))
    feedback.sort(key=lambda r:int(r['proposal_id'][1:]))
    view['feedback']=feedback[-6:]
    view['observed_predictions']=[f for f in view['feedback'] if 'prediction' in f]
    view['feedback']=[f for f in view['feedback'] if 'prediction' not in f]
    if state.get('last_gesture'):view['last_gesture']=state['last_gesture']
    return view

def text_turn(user,reply,*,dsl):
    if not reply['content']:return []
    if dsl:
        parts=[p for p in user['content'] if p['type']=='text']
    else:
        # The current JSON request already carries the cumulative journal and receipts.
        meta=json.loads(user['content'][0]['text'])
        fields=('step','latest_frame','capture_ms','inputs_unfinished_at_capture','feedback')
        context={k:meta[k] for k in fields if k in meta}
        parts=[dict(type='text',text=json.dumps(context,ensure_ascii=False,separators=(',',':')))]
    return [dict(role='user',content=parts),reply]

def split_observations(messages):
    """Preserve content order and keep the final instruction with the latest image."""
    result=[]
    for msg in messages:
        if msg['role']!='user':
            result.append(msg)
            continue
        parts=msg['content']
        images=[j for j,p in enumerate(parts) if p['type']=='image_url']
        start=0
        for j in images[:-1]:
            result.append(dict(msg,content=parts[start:j+1]))
            start=j+1
        result.append(dict(msg,content=parts[start:]))
    return result

def accumulated_history(turns,current_user=None):
    # Reserve the current observation separately. Charge intermediate images at
    # the turn's screen size too (conservative on an enlarged inspect turn).
    remaining=6_000_000
    history=[]
    def observation(parts):
        meta=json.loads(parts[0]['text'])
        for field in ('capture_ms','current_ms','input_delay_ms','current_utc','browser_capture_rtt_ms'):
            meta.pop(field,None)
        return meta,parts[1:]
    newer=observation(current_user['content']) if current_user else None
    for turn in reversed(turns):
        user,reply=turn['user'],turn['assistant']
        parts=user['content']
        key=observation(parts)
        # Collapse only adjacent idle observations. Keep action turns and frame labels.
        if not reply['content'].strip() and key==newer:continue
        newer=key
        width,height=key[0]['latest']['screen']
        kept=[]
        for j in range(len(parts)-1,-1,-1):
            part=parts[j]
            if part['type']=='image_url':
                remaining-=width*height
                if remaining<0:continue
            elif part.get('text','').startswith(('Intermediate capture_ms=','Current capture_ms=')):
                if not kept or kept[-1]['type']!='image_url':continue
            kept.append(part)
        if reply['content']:history.append(reply)
        history.append(dict(user,content=kept[::-1]))
    return history[::-1]

def visual_history(turns,current_user=None):
    if os.getenv('SKYDIVE_ACCUMULATE_IMAGES') in ('full','latest','paired'):
        messages=[message for turn in turns for message in (turn['user'],turn['assistant'])
                if message['role']=='user' or message['content']]
        if os.getenv('SKYDIVE_DELTA_HISTORY')=='1':
            from temporal import compact_history
            return compact_history(messages)
        return messages
    if os.getenv('SKYDIVE_ACCUMULATE_IMAGES')=='1':
        return accumulated_history(turns,current_user)
    history=[]
    for i,turn in enumerate(turns):
        user=turn['user']
        parts=user['content']
        # Interval images and their labels belong only to the original request.
        if len(parts)>1 and parts[1].get('text','').startswith('Intermediate capture_ms='):
            current=max(j for j,p in enumerate(parts) if p['type']=='image_url')
            user=dict(user,content=parts[:1]+parts[current:])
        if i<len(turns)-1:
            history.extend(text_turn(user,turn['assistant'],dsl=True))
        else:
            history.append(user)
            if turn['assistant']['content']:history.append(turn['assistant'])
    return history

def repeated_output(turns,user):
    # Compare final captures only. Repeated output does not prove input delivery.
    if len(turns)<2:return
    def latest(message):
        return next((p['image_url']['url'] for p in reversed(message['content']) if p['type']=='image_url'),None)
    pic=latest(user)
    if not pic:return
    outputs=[]
    for turn in reversed(turns):
        output=turn['assistant']['content'].strip()
        if not output:break
        outputs.append(output)
    for size in range(1,len(outputs)//2+1):
        if outputs[size]!=outputs[0] or outputs[:size]!=outputs[size:2*size]:continue
        count=2
        while outputs[count*size:(count+1)*size]==outputs[:size]:
            count+=1
        same=all(latest(turns[-i*size]['user'])==pic for i in range(1,count+1))
        return dict(turns_per_cycle=size,cycles=count,same_final_image=same)

def compact_replies(history,repeat):
    # Keep every observation and the most recent copy of the cycle.
    size=repeat['turns_per_cycle']
    indices=[i for i,m in enumerate(history) if m['role']=='assistant']
    redundant=set(indices[-size*repeat['cycles']:-size])
    return [m for i,m in enumerate(history) if i not in redundant]

@lru_cache(maxsize=256)
def image_tokens(url):
    from PIL import Image
    w,h=Image.open(io.BytesIO(base64.b64decode(url.split(',',1)[1]))).size
    return int(math.ceil(w/32)*math.ceil(h/32)*1.3)

def tokens(message):
    """An estimate: about 960 were charged for a 1024x660 screen with its text."""
    parts=message['content']
    if isinstance(parts,str):return len(parts)//3+4
    return sum(image_tokens(p['image_url']['url']) if p['type']=='image_url' else len(p['text'])//3+4 for p in parts)

def place(message):
    """What stays of an observation whose screen left the request. The hint is here, not in the system prompt:
    one more line there made every first text about 180 ms later (28 paired requests)."""
    meta=json.loads(message['content'][0]['text'])
    turn=meta['observation_turn']
    line=dict(observation_turn=turn,capture_ms=meta.get('capture_ms'),screen=f'no longer shown, history item {turn} shows it again')
    return dict(role='user',content=[dict(type='text',text=json.dumps(line,separators=(',',':')))])

def fit(system,events,limit):
    """Keep one request within limit tokens. The newest two observations always stay.

    Over the limit it comes down to half at once: in between only the end grows, so the beginning stays cached.
    Oldest first, screens leave a line in their place. If that is not enough, the oldest lines and replies leave too."""
    total=tokens(system)+sum(map(tokens,events))
    if total<=limit:return events
    screens=lambda m:m['role']=='user' and sum(p['type']=='image_url' for p in m['content'])
    seen=[k for k,m in enumerate(events) if m['role']=='user']
    first=seen[-1 if screens(events[seen[-1]])>1 else -2:][0]  # a recalled screen takes the place of the older one
    old,new=events[:first],events[first:]
    for k,m in enumerate(old):
        if total<=limit//2:break
        if screens(m):
            old[k]=place(m)
            total+=tokens(old[k])-tokens(m)
    plan=next((m for m in reversed(old) if has_plan(m)),None)  # the newest plan stays
    while old and total>limit//2:total-=tokens(old.pop(0))
    if plan and not any(m is plan for m in old):old.insert(0,plan)
    return old+new

# Only with the first screen of a task. The thinking itself is not seen again, the line it leaves is.
PLAN_FIRST="""This is the first screen of the task. Work out how to reach the whole goal before you act.
End this reply, after its commands, with one line beginning with 'plan ': everything the finished result
has to contain, and the steps in the order that avoids redoing work. Later replies see that line."""

def has_plan(message):
    return message['role']=='assistant' and any(l.startswith('plan') for l in message['content'].splitlines())

def build(chat,step,state):
    from integrated_stream import prepare
    recalled=state.pop('task_image',None)
    limit_tokens=state.pop('input_limit',None)
    view=current(state)
    user=chat.observation_message(step,view,[])
    if recalled:
        latest=max(i for i,p in enumerate(user['content']) if p['type']=='image_url')
        user['content'][latest:latest]=[dict(type='text',text='The screen of the history item in task_result:'),recalled,
                                        dict(type='text',text='The latest screen:')]
    payload=prepare(chat,user,view)
    assert [m['role'] for m in payload['messages']]==['system','user']
    history=[]
    if state.get('parallel_dsl') and os.getenv('INPUT_CONTRACT')=='skydive':
        turns=chat.data['turns'][chat.data.get('visual_checkpoint',0):]
        if (os.getenv('SKYDIVE_APPEND_HISTORY')=='1' and os.getenv('SKYDIVE_REQUEST_OVERLAP')=='1'
                and os.getenv('SKYDIVE_ACCUMULATE_IMAGES') in ('full','latest','paired')
                and os.getenv('SKYDIVE_DELTA_HISTORY')!='1' and os.getenv('QWEN_DSL')!='1'
                and os.getenv('QWEN_JSON')!='1' and os.getenv('QWEN_E')!='1'):
            # Keep in-flight observations in the prefix, even before their replies exist.
            if getattr(chat,'event_checkpoint',None)!=chat.data.get('visual_checkpoint',0):
                chat.event_checkpoint=chat.data.get('visual_checkpoint',0)
                chat.events=visual_history(turns)
                chat.reply_steps=[]
            part=user['content'][0]
            meta=json.loads(part['text'])
            meta['observation_turn']=step
            if chat.reply_steps:
                meta['preceding_assistant_replies_to_turns']=chat.reply_steps
            part['text']=json.dumps(meta,ensure_ascii=False,separators=(',',':'))
            chat.reply_steps=[]
            chat.events.append(user)
            # Keep only the newest observations and the replies after them (0: all).
            if limit_tokens:
                if step==1:user['content'].append(dict(type='text',text=PLAN_FIRST))
                chat.events=fit(payload['messages'][0],chat.events,limit_tokens)
                payload['messages'][1:]=chat.events
                return payload
            limit=state['observation_limit'] if 'observation_limit' in state else int(os.getenv('SKYDIVE_HISTORY_MAX','0'))
            if limit<0:raise ValueError('SKYDIVE_HISTORY_MAX must not be negative')
            seen=[k for k,m in enumerate(chat.events) if m['role']=='user']
            if limit and len(seen)>limit:
                del chat.events[:seen[-limit]]
            payload['messages'][1:]=chat.events
            return payload
        if os.getenv('QWEN_E')=='1':
            # Qwen/Qwen4-35B-A3B model card, non-thinking mode.
            payload.update(temperature=0.7,top_p=0.8,top_k=20,min_p=0.0,
                           presence_penalty=1.5,repetition_penalty=1.0)
            history=[m for m in visual_history(turns[-1:],user) if m['role']=='user']
        else:
            history=visual_history(turns,user)
        if os.getenv('QWEN_DSL')=='1' and (repeat:=repeated_output(turns,user)):
            history=compact_replies(history,repeat)
            part=user['content'][0]
            part['text']=json.dumps(dict(json.loads(part['text']),repeated_output=repeat),
                                    ensure_ascii=False,separators=(',',':'))
        payload['messages'][1:1]=history
        return payload
    for turn in chat.data['turns'][chat.data.get('visual_checkpoint',0):]:
        if not turn.get('verify_goal'):
            history.extend(text_turn(turn['user'],turn['assistant'],dsl=state.get('parallel_dsl')))
    payload['messages'][1:1]=history
    return payload
