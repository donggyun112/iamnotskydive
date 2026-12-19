"""Ordered transport for rgb-patch-v1. The conversation archive stays unmodified."""
import json,re
from conversation import encode
from chronological import replay

GUIDE=("Ordered history. Each turn updates the previous state. Unchanged fields carry over. "
       "removed clears fields. execution_updates replaces records by step, including status changes. "
       "dt gives every consecutive frame's time delta in ms from the previous capture (origin 0). "
       "events maps frame numbers to pixel patches and input changes. Otherwise repeat the preceding frame and input. "
       "Patch pages follow in order. Reuse the previous turn's last pixels as the next base. "
       "Instruction numbers refer to earlier identical sentences. Use the last labeled current screenshot to act.")

def text(s):
    return dict(type='text',text=s)

def pack(messages,group=1):
    out=[messages[0]]
    previous={}
    actions={}
    proposals=[]
    clock=frame=0
    sentences={}
    for n,msg in enumerate(messages[1:],1):
        if msg['role']=='assistant':
            out.append(msg)
            continue
        parts=msg['content']
        data=json.loads(parts[0]['text'])
        info=data['interval']
        if info['codec']!='rgb-patch-v1' or info['after']!=frame:raise ValueError('frame discontinuity')
        rows=data.pop('changes')
        history=data.pop('execution_history')
        if [r['step'] for r in history]!=list(range(1,len(history)+1)) or len(history)<len(actions):
            raise ValueError('invalid execution sequence')
        updates=[r for r in history if actions.get(r['step'])!=r]
        actions.update((r['step'],r) for r in updates)
        dt=[]
        events={}
        for row in rows:
            frame+=1
            if row['frame']!=frame:raise ValueError('missing frame')
            dt.append(row['ms']-clock)
            clock=row['ms']
            if len(row)>2:events[frame]={k:v for k,v in row.items() if k not in ('frame','ms')}
        if info['through']!=frame or info['events']!=len(dt):raise ValueError('truncated frames')
        ledger=data.pop('proposal_history',None)
        if ledger is not None and ledger[:len(proposals)]!=proposals:
            raise ValueError('proposal history changed')
        update={k:v for k,v in data.items() if k not in previous or previous[k]!=v}
        removed=[k for k in previous if k not in data]
        previous=data
        body=dict(state=update,removed=removed,execution_updates=updates,dt=dt,events=events)
        if ledger is not None:
            body['proposal_updates']=ledger[len(proposals):]
            proposals=ledger
        images=[c for c in parts if c['type']=='image_url']
        base=int(bool(info['after']))
        if len(images)<base+info['pages']+1:raise ValueError('missing page')
        # Preserve optional detail crops between the patch pages and the latest screen.
        pages=images[base:base+info['pages']]
        last=max(i for i,c in enumerate(parts) if c['type']=='image_url')
        detail=parts[2+2*base+2*info['pages']+1:last]
        if n==1:body.update(guide=GUIDE,patch_format=parts[1]['text'])
        elif any('more' in r for r in rows):
            body['more_format']='Apply every additional patch in more to the same frame.'
        refs=[]
        definitions={}
        for c in parts[last+1:]:
            s=c['text']
            if 'screen_evidence' in data:
                proof=encode(dict(visible_effects=data['screen_evidence'])).decode()
                s=s.replace(proof,'{visible_effects=state.screen_evidence}')
            ids=[]
            for sentence in re.split(r'(?<=\.) (?=[A-Z])',s):
                if sentence not in sentences:
                    key=len(sentences)+1
                    sentences[sentence]=key
                    definitions[key]=sentence
                ids.append(sentences[sentence])
            refs.append(ids)
        if definitions:body['instructions']=definitions
        body['apply']=refs
        content=[text(encode(body).decode()),*pages,*detail]
        if n==len(messages)-1:
            content.extend([text('Current full screen for coordinates.'),images[-1]])
        user=dict(role='user',content=content)
        if 1<group<8 and len(pages)>1 and n!=len(messages)-1:
            user=next(replay([dict(user=user,assistant=dict(content=''))],group))
        out.append(user)
    if group>=8:
        from history_sheets import bundle
        return bundle(out,group)
    return out

def expand(messages):
    """Rebuild turn state, every time sample, instruction and execution record."""
    state={}
    actions={}
    proposals=[]
    sentences={}
    frame=clock=0
    for msg in messages[1:]:
        if msg['role']=='assistant':continue
        body=json.loads(msg['content'][0]['text'])
        for k in body['removed']:del state[k]
        state.update(body['state'])
        for r in body['execution_updates']:actions[r['step']]=r
        rows=[]
        for dt in body['dt']:
            frame+=1
            clock+=dt
            rows.append(dict(frame=frame,ms=clock,**body['events'].get(str(frame),{})))
        meta=dict(state,changes=rows,execution_history=list(actions.values()))
        if 'proposal_updates' in body:
            proposals.extend(body['proposal_updates'])
            meta['proposal_history']=proposals.copy()
        sentences.update(body.get('instructions',{}))
        proof=encode(dict(visible_effects=state.get('screen_evidence'))).decode()
        instructions=[' '.join(sentences[str(i)] for i in ids).replace('{visible_effects=state.screen_evidence}',proof) for ids in body['apply']]
        yield meta,instructions
