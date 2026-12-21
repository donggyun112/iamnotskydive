"""Build operator requests from current observations and recent input evidence."""
import json
import os


def enabled():
    return os.getenv('FREEFALL_INPUT')=='1'

def add_action_frames(user,frames,latest,started):
    parts=user['content']
    slots=3-sum(p['type']=='image_url' for p in parts)
    if slots<=0 or not frames:return
    context=[]
    for f in sorted(frames[:slots],key=lambda frame:frame.n):
        ms=round((f.at-started)*1000)
        context.append(dict(type='text',text=f'Historical F{f.n} at {ms}ms, finished through #{f.finished}, running={f.obs.get("running")}.'))
        context.append(dict(type='image_url',image_url=dict(url='data:image/jpeg;base64,'+f.pic)))
    context.append(dict(type='text',text=f'Current F{latest.n} at {round((latest.at-started)*1000)}ms. Compare transient changes with what persisted. Use only the last full screen for targets.'))
    parts[1:1]=context

def input_action(action):
    return {k:v for k,v in action.items() if k not in ('intent','prediction','expected_effect','purposeful_repeat')}

def skydive_input(meta):
    result={k:meta[k] for k in ('goal','capture_ms','current_ms','user_input','task_result',
            'previous_format_error','saved_files') if meta.get(k) not in (None,[],{},'')}
    latest=meta.get('latest',{})
    result['latest']=dict(screen=latest.get('screen'),held_modifiers=latest.get('held_modifiers',[]))
    confirmed=[]
    failures=[]
    for row in meta.get('execution_history',[]):
        if row['status'] in ('queued','in flight'):continue
        line=row.get('command',row['action']['action'])
        if row['status']=='ACK':
            confirmed.append(dict(start_ms=row['start_ms'],command=line))
        else:
            failures.append(dict(command=line,**{k:row[k] for k in
                ('status','start_ms','code','nack','release_error') if k in row}))
    for item in meta.get('feedback',[]):
        failures.append({k:item[k] for k in ('action','status','reason') if k in item})
    if confirmed:result['confirmed_commands']=confirmed
    if failures:result['command_results']=failures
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
    recent=rows[max(0,cut-12):cut]+rows[cut:]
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
            attempts=[dict(target=p['action'],count=p['same_withheld'],reason=p.get('reason'))
                      for p in state['proposal_history'] if p['proposal_id'] in blocked]
            if attempts:
                view['withheld_inputs']=attempts[-3:]
                if attempts[-1]['count']>=2:
                    view['future_plan']=[]
    else:
        view['history']=rows if 'journal' in state else [command(row) for row in recent]
    feedback=[]
    for p in state.get('proposal_history',[]):
        if p['status']!='queued' and p.get('turn',0)>=state.get('feedback_since',0):
            feedback.append(dict(proposal_id=p['proposal_id'],status=p['status'],reason=p.get('reason'),action=p['action']['action']))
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

def visual_history(turns):
    history=[]
    for turn in turns[:-1]:
        history.extend(text_turn(turn['user'],turn['assistant'],dsl=True))
    if turns:
        last=turns[-1]
        history.append(last['user'])
        if last['assistant']['content']:history.append(last['assistant'])
    return history

def build(chat,step,state):
    from integrated_stream import prepare
    view=current(state)
    user=chat.observation_message(step,view,[])
    payload=prepare(chat,user,view)
    assert [m['role'] for m in payload['messages']]==['system','user']
    history=[]
    if state.get('parallel_dsl') and os.getenv('INPUT_CONTRACT')=='skydive':
        payload['messages'][1:1]=visual_history(chat.data['turns'][chat.data.get('visual_checkpoint',0):])
        return payload
    for turn in chat.data['turns'][chat.data.get('visual_checkpoint',0):]:
        if not turn.get('verify_goal'):
            history.extend(text_turn(turn['user'],turn['assistant'],dsl=state.get('parallel_dsl')))
    payload['messages'][1:1]=history
    return payload
