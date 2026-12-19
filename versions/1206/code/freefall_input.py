"""One current full image per request. The complete journal stays local."""
import os


def enabled():
    return os.getenv('FREEFALL_INPUT')=='1'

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
        action={k:v for k,v in row['action'].items() if k not in ('intent','prediction','expected_effect','purposeful_repeat')}
        return dict(step=row['step'],proposal_id=row.get('proposal_id'),status=row['status'],action=action)
    if state.get('parallel_dsl'):
        view['history']=recent
        journal=view.pop('journal',[])
        view.pop('journal_seq',None)
        steps={r['step'] for r in recent}
        view['recent_effect_mismatches']=[r for r in journal if r['event']=='effect_mismatch' and r['step'] in steps]
    else:
        view['history']=rows if 'journal' in state else [command(row) for row in recent]
    feedback=[]
    for p in state.get('proposal_history',[]):
        if p['status']!='queued' and p.get('turn',0)>=state.get('feedback_since',0):
            feedback.append(dict(proposal_id=p['proposal_id'],status=p['status'],reason=p.get('reason'),action=p['action']['action']))
    for item in state.get('observed_predictions',[]):
        feedback.append(dict(item))
    feedback.sort(key=lambda r:int(r['proposal_id'][1:]))
    view['feedback']=feedback[-6:]
    view['observed_predictions']=[f for f in view['feedback'] if 'prediction' in f]
    view['feedback']=[f for f in view['feedback'] if 'prediction' not in f]
    if state.get('last_gesture'):view['last_gesture']=state['last_gesture']
    return view

def build(chat,step,state):
    from integrated_stream import prepare
    view=current(state)
    user=chat.observation_message(step,view,[])
    payload=prepare(chat,user,view)
    assert [m['role'] for m in payload['messages']]==['system','user']
    return payload
