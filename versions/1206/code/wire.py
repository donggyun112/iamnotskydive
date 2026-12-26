from scheduling import Replan, Duplicate, StaleContext
import json,time,os
from conversation import encode,fingerprint

class SeparatorGuard:
    """Track JSON separators across chunks without counting whitespace in string values."""
    def __init__(self):
        self.quoted=False
        self.escaped=False
        self.count=0
        self.lines=0

    def feed(self,text):
        for ch in text:
            if self.quoted:
                if self.escaped:self.escaped=False
                elif ch==chr(92):self.escaped=True
                elif ch=='"':self.quoted=False
                continue
            if ch in ' \t\r\n':
                self.count+=1
                self.lines+=ch=='\n'
                if self.lines>=64 or self.count>=256:return True
            else:
                self.count=self.lines=0
                self.quoted=ch=='"'
        return False

class Decoder:
    def __init__(self):
        self.pending=''
    def feed(self,delta):
        self.pending+=delta
        while self.pending.strip():
            self.pending=self.pending.lstrip()
            if self.pending.startswith(chr(96)):
                if chr(10) not in self.pending:break
                marker,self.pending=self.pending.split(chr(10),1)
                if marker.strip() not in ('```','```json','```jsonl','```ndjson'):raise ValueError('invalid fence')
                continue
            if not self.pending.startswith('{'):raise ValueError('expected object')
            try:act,n=json.JSONDecoder().raw_decode(self.pending)
            except json.JSONDecodeError:break
            self.pending=self.pending[n:]
            normalized={k.strip():v for k,v in act.items()}
            if len(normalized)!=len(act):raise ValueError('ambiguous field')
            if set(normalized)=={'observation','command'}:
                obs,cmd=normalized['observation'],normalized['command']
                if not isinstance(obs,dict) or obs.get('action')!='observe':raise ValueError('invalid observation')
                yield obs
                if not isinstance(cmd,dict) or not isinstance(cmd.get('action'),str):raise ValueError('invalid command')
                yield cmd
                continue
            act=normalized
            if type(act.get('action'))!=str:raise ValueError('missing action')
            yield act
    def finish(self):
        if self.pending.strip() not in ('','```'):raise ValueError('incomplete command')

def repeated_cycle(actions):
    # Match three full cycles, ending outside a press/release gesture.
    for size in range(2,min(8,len(actions)//3)+1):
        block=actions[-size:]
        if actions[-3*size:]==block*3:
            if block[-1]['action']!='release' and any(a['action'] in ('hold','button_down') for a in block):
                continue
            return size

async def post(self,endpoint,body,step):
    sent=None
    async def trace(name,info):
        nonlocal sent
        if name.endswith('send_request_body.complete'):
            sent=time.monotonic()
            self.s.log('sent',step=step,endpoint=endpoint,attempt=self.attempt,reasoning_enabled=body.get('reasoning',{}).get('enabled'),message_digest=fingerprint(body['messages']))
            if getattr(getattr(self.s,'timeline',None),'all_frames',False):
                self.s.log('packet_sent',step=step,attempt=self.attempt,digest=fingerprint(body['messages'][-1]['content']))
    def reply():
        return dict(choices=[dict(message=dict(content=committed(accepted)))],usage=usage,provider=provider,stream_text=raw)
    pending_completion=None
    accepted=[]
    repeated=False
    compact=getattr(self.s,'compact_progress',False)
    dsl=compact and getattr(self.s,'parallel_dsl',False)
    stopped=False
    move_only=False
    guard=SeparatorGuard() if compact and not dsl else None
    previous=None;repeats=0
    if dsl:
        from parallel_dsl import Lines
        desk=getattr(self.s,'desk',None)
        if desk:
            from skydive_prompt import Commands
            parser=Commands(self.s)
        else:parser=Lines(getattr(self.s,'image_size',(1000,1000)))
    elif getattr(getattr(self,'chat',None),'integrated',False):
        from integrated_stream import Stream
        schema=body.get('response_format',{}).get('json_schema',{}).get('schema',{})
        parser=Stream(allow_empty=compact,decision_first=compact and schema.get('required')==['decision','observation'])
    else:parser=Decoder()
    check_drags=dsl and parser.skydive and os.getenv('QWEN_DSL')=='1'
    check_cycles=dsl and parser.skydive and os.getenv('QWEN_JSON')=='1'
    recent=[]
    boundary=drags=0
    last_drag=None
    self.s.request_attempt=self.attempt
    invalid=None;raw='';usage={};provider=None;done=False;draining=False
    if hasattr(self,'gateway_http'):
        client=self.gateway_http
        data=self.chat.data
        outgoing=encode(dict(state=json.loads(self.request_state),after=self.s.timeline.committed,
            group=data.get('patch_group',1),replies=[t['assistant']['content'] for t in data['turns']],
            session=data['session_id'],step=step,attempt=self.attempt,system=data['config']['system'],
            digest=fingerprint(body)))
        self.s.log('control',attempt=self.attempt,bytes=len(outgoing),digest=fingerprint(body),
                   images=outgoing.count(b'data:image/'))
    elif not hasattr(self,'socket'):
        client=self.http
        outgoing=encode(body)
    if hasattr(self,'socket'):
        transport=self.socket.stream(body,step)
    else:
        transport=client.stream('POST',endpoint,content=outgoing,headers={'content-type':'application/json'},extensions={'trace':trace})
    async with transport as response:
        if hasattr(self,'socket'):await trace('ws.send_request_body.complete',{})
        self.s.log('response_headers',step=step,attempt=self.attempt,status=response.status_code)
        first_data=True
        if response.is_error:
            await response.aread()
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.startswith('data:'):continue
            if first_data:
                self.s.log('first_sse',step=step,attempt=self.attempt)
                first_data=False
            data=line[5:].strip()
            if data=='[DONE]':
                done=True
                break
            event=json.loads(data)
            if event.get('error'):raise RuntimeError('stream failed')
            usage=event.get('usage') or usage
            provider=event.get('provider') or provider
            for choice in event.get('choices',[]):
                delta=choice.get('delta',{}).get('content')
                flush=dsl and choice.get('finish_reason')=='stop'
                if dsl and ((flush and not stopped) or (delta and '\n' in delta)):
                    if getattr(self,'line_deadline',None) is not None:
                        self.line_deadline.reschedule(None)
                        self.line_deadline=None
                    self.s.log('line_boundary',step=step,attempt=self.attempt,
                               source='newline' if delta and '\n' in delta else 'stop')
                if not delta and not flush:continue
                if delta:
                    if not raw:self.s.log('first_delta',step=step,attempt=self.attempt)
                    raw+=delta
                    self.s.log('delta',step=step,attempt=self.attempt,size=len(delta),fragment=delta)
                stopped=stopped or flush
                if guard and guard.feed(delta):
                    self.s.log('whitespace_recovery',step=step,attempt=self.attempt,
                               newlines=guard.lines,separators=guard.count,accepted=len(accepted))
                    self.s.protocol_error='Output compact JSON, with no repeated whitespace.'
                    return reply(),sent,time.monotonic()
                if invalid or (draining and not compact):continue
                try:
                    for act in parser.feed((delta or '')+'\n' if flush else delta):
                        if compact and act['action']!='observe':
                            physical={k:v for k,v in act.items() if k not in ('intent','prediction')} if dsl else act
                            repeats=repeats+1 if physical==previous and not getattr(parser,'desk',False) else 1
                            previous=physical
                            if (draining or repeats>=4) and hasattr(self.s,'proposals'):
                                self.s.proposals.add(self.s,step,act,'skipped','prior command held' if draining else 'stream repetition')
                            if repeats>=4:
                                self.s.log('repeat_recovery',step=step,attempt=self.attempt,
                                           repeats=repeats,accepted=len(accepted),draining=draining)
                                self.s.protocol_error='Repeated identical command. Reassess current pixels and execution history.'
                                return reply(),sent,time.monotonic()
                        if draining:continue
                        if act['action']=='observe':
                            # Status follows observation in the compact stream. Only defer a
                            # mismatched completion candidate until its status is known.
                            if (compact and getattr(parser,'all_met',False) and self.s.criteria
                                    and [c.get('name') for c in act['criteria']]!=self.s.criteria):
                                pending_completion=act
                                continue
                            self.s.observe_goal(step,act)
                            if dsl and parser.hybrid:continue
                            accepted.insert(0,act if getattr(self.s,"decision_history",False) else self.s.decision.model_dump())
                            continue
                        direct=dsl or getattr(getattr(self,'chat',None),'direct',False)
                        if direct and act['action']=='done' and self.s.decision is None:
                            self.s.observe_goal(step,dict(action='observe',visible=act.get('visible'),criteria=act.get('criteria')))
                        if not direct and not getattr(self,'replaying',False) and self.s.decision is None and not getattr(parser,'decision_first',False):
                            raise ValueError('First line must be observe with visible and criteria.')
                        if getattr(self,'review',None):await self.review.gate(act)
                        if dsl and getattr(self,'before_input',None) and act['action']!='release':
                            if move_only:raise Replan('observe again after overlapping movement')
                            if not accepted or accepted[-1]['action']=='release':
                                move_only=await self.before_input(act['action'])
                            if act['action'] in ('move','click','drag','path','down','button_down'):
                                act=dict(act,independent=True)
                            elif act['action'] not in ('up','inspect'):
                                raise Replan('wait for observed input results before non-pointer actions')
                        if dsl and parser.skydive and hasattr(self.s,'input_buffer'):
                            await self.s.input_buffer.wait_for_capacity(step,act)
                        history=getattr(self.s,'history',()) if dsl and parser.skydive else ()
                        before=len(history)
                        try:self.s.accept(step,act)
                        except Duplicate:
                            repeated=True  # valid, only already in effect
                            continue
                        if len(history)>before:
                            history[before]['command']=parser.source_line
                        accepted.append(act)
                        if check_cycles:
                            recent=recent[-23:]+[physical]
                            if period:=repeated_cycle(recent):
                                if parser.pending:raw=raw.removesuffix(parser.pending)
                                self.s.log('repeat_cycle',step=step,period=period,accepted=len(accepted))
                                return dict(reply(),repeat_cycle=period),sent,time.monotonic()
                        if check_drags and act['action']=='release':
                            batch=accepted[boundary:]
                            boundary=len(accepted)
                            if not any(a['action']=='button_down' for a in batch):
                                last_drag=None
                                continue
                            drags+=1
                            if batch==last_drag or drags>=4:
                                # One delta can contain commands beyond this release.
                                if parser.pending:raw=raw.removesuffix(parser.pending)
                                self.s.log('drag_checkpoint',step=step,drags=drags,repeated=batch==last_drag)
                                if parser.plan is not None:self.s.future=parser.plan
                                return reply(),sent,time.monotonic()
                            last_drag=batch
                except Replan as exc:
                    if dsl:
                        # Buffer and overlap checks run before Session.accept records a proposal.
                        if isinstance(exc,StaleContext) and getattr(self.s,'skydive_input',False):
                            self.s.proposals.add(self.s,step,act,'skipped',str(exc),code='stale_context')
                        # Later pointer lines depend on the rejected command. Do not hold the stream open.
                        self.s.log('dsl_interrupted',step=step,attempt=self.attempt,reason=str(exc))
                        if parser.plan is not None:self.s.future=parser.plan
                        return reply(),sent,time.monotonic()
                    if os.getenv('DRAIN_REPLAN')=='1':
                        # Preserve the stream and usage without dispatching dependent commands.
                        draining=True
                        self.s.log('stream_draining',step=step,attempt=self.attempt,reason=str(exc))
                        continue
                    return reply(),sent,time.monotonic()
                except ValueError as exc:
                    invalid=str(exc)[:240]
                    self.s.protocol_error=invalid
                    if dsl:
                        self.s.log('format_error',step=step,reason=invalid)
                        return reply(),sent,time.monotonic()
    self.s.log('stream_end',step=step,complete=done)
    if not done:invalid=invalid or 'incomplete stream'
    if not invalid and not draining:
        try:
            parser.finish()
            terminal=getattr(parser,'terminal',None)
            if dsl and terminal and not stopped:raise ValueError('incomplete terminal response')
            if dsl and parser.plan is not None:
                self.s.future=parser.plan
                if not accepted:self.s.plan_only=True
            if dsl and terminal and terminal['action']=='done':
                if getattr(self,'before_input',None):
                    raise Replan('completion needs a post-input observation')
                if not parser.hybrid:
                    proof=terminal['intent']
                    self.s.observe_goal(step,dict(action='observe',visible=proof,
                        criteria=[dict(name=self.s.goal,state='met',evidence=proof)]))
            if pending_completion is not None:
                if not terminal or terminal['action']!='done':
                    raise ValueError('reuse criterion_names verbatim in order')
                self.s.observe_goal(step,pending_completion,completed=True)
                accepted.append(pending_completion)
            if terminal:
                if getattr(self,'review',None):await self.review.gate(terminal)
                self.s.accept(step,terminal)
                accepted.append(terminal)
        except Replan as exc:
            draining=True
            self.s.log('stream_draining',step=step,attempt=self.attempt,reason=str(exc))
        except ValueError as exc:invalid=str(exc)
    if not dsl and compact and done and accepted and len(accepted)==1 and not invalid and not draining:
        self.s.log('observe_only',step=step)
    if not accepted and not invalid and not draining:
        if not dsl:invalid='Expected executable JSON command.'
        elif parser.skydive and stopped and (not raw.strip() or parser.observed):
            self.s.log('observe_only',step=step)
        elif not repeated and not parser.wait and parser.plan is None:invalid='Expected DSL input.'
    if invalid:
        self.s.protocol_error=invalid
        self.s.log('format_error',step=step,reason=invalid)
    return reply(),sent,time.monotonic()

def committed(actions):
    return '\n'.join(json.dumps(a,ensure_ascii=False) for a in actions)
