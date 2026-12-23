import os
from copy import deepcopy
from scheduling import Replan, StaleContext

MAX_PENDING_GESTURES=4

def record(log,r):
    event=r['event']
    if event not in ('observation','proposal_result','dispatch','receipt','gesture_evidence',
                     'plan_delta','plan_ignored','format_error','obsolete','visual_effect','effect_mismatch'):return
    row=deepcopy(r)
    if event=='proposal_result' and row['status']=='queued':
        row.pop('action')  # input_step links to the full action in execution_history
    log.append(row)

class Buffer:
    def __init__(self,s):
        self.s=s
        self.last=0
        self.plan=[]
        self.version=0
        self.owner=None
        self.pressed=False

    def finish(self,i):
        if self.owner!=i:return
        self.owner=None
        if self.pressed:
            self.pressed=False
            # Queue behind accepted moves even when parsing, transport or the task was interrupted.
            release=dict(action='up',intent='release interrupted drag')
            self.s.enqueue(release)
            self.s.proposals.add(self.s,i,release,'queued',step=len(self.s.history))
            self.s.log('release_interrupted',turn=i,step=len(self.s.history))
    def stale_dsl(self,v):
        return getattr(v,'parallel_dsl',False) and v.source<max(
            getattr(self.s,'cycle_frame',0),getattr(self.s,'mismatch_frame',0))

    def newer_move(self,v,i,a):
        from rolling import no_wait,only_moves
        s=self.s
        if not (a['action']=='move' and getattr(s,'skydive_input',False)
                and os.getenv('SKYDIVE_REQUEST_OVERLAP')=='1' and os.getenv('SKYDIVE_NEWER_MOVE')=='1'
                and not v.count and len(s.history)>v.prior
                and (v.boundary==v.prior or no_wait() and only_moves(s,s.history[v.boundary:v.prior]))
                and not s.held and not s.held_keys and not self.stale_dsl(v)):
            return False
        skipped=('superseded',) if no_wait() else ()
        inputs=(p for p in reversed(s.proposals.rows) if 'input_step' in p)
        for index in range(len(s.history)-1,v.prior-1,-1):
            row=s.history[index]
            if (row['action']['action']!='move' or row['status'] not in ('ACK','in flight','queued')+skipped
                    or row.get('continuation') or row.get('code')=='user_input'):
                return False
            source=next(inputs,None)
            if not (source and source['input_step']==row['step'] and source['turn']<i
                    and source.get('frame') is not None and source['frame']<v.source):
                return False
            # A pending chain must propagate failure through each immediate successor.
            if index>v.prior and s.history[index-1]['status'] not in ('ACK',)+skipped and not row.get('requires_previous_ack'):
                return False
        return True

    def unpressed(self,v,a):
        """The clicks this reply does not list were cancelled before the press, by a change its screen shows."""
        from rolling import no_wait
        s=self.s
        if not (os.getenv('SKYDIVE_IGNORE_UNPRESSED')=='1' and no_wait() and getattr(s,'skydive_input',False)
                and not s.held and not s.held_keys and not self.stale_dsl(v)):
            return False
        unseen=s.history[v.prior:len(s.history)-v.count]
        if v.count:
            # Nothing else may have been added since the first move was let through.
            return len(unseen)==getattr(v,'passed',0) and a['action'] in ('move','click')
        if a['action']!='move' or not any(r.get('press_skipped') for r in unseen):return False
        return all(r.get('code')!='user_input' and (
                       r['status']=='superseded' and r.get('changed_frame',0)<=v.source
                       or r['status']=='ACK' and r['action']['action']=='move') for r in unseen)

    def update(self,v,i,plan):
        s=self.s
        if self.stale_dsl(v):return
        if i<=self.version or i<self.last or len(s.history)!=v.prior+v.count or s.stop or v.source<getattr(s,'mismatch_frame',0):
            s.log('plan_ignored',turn=i,proposed=plan)
            return
        k=0
        while k<min(len(self.plan),len(plan)) and self.plan[k]==plan[k]:k+=1
        self.version=i
        if self.plan!=plan:
            self.plan=list(plan)
            s.log('plan_delta',turn=i,keep=k,append=plan[k:])
    def full(self,i,a):
        if self.owner!=i or self.pressed or a['action']=='release':return False
        pending=self.s.history[self.s.finished:]
        return sum(row['action']['action'] in ('click','up','drag','path','type','key','scroll','hold','button_down')
                   and row['status']!='superseded' for row in pending)>=MAX_PENDING_GESTURES

    async def wait_for_capacity(self,i,a):
        # Pause reading this stream instead of dropping its remaining gesture lines.
        while not self.s.stop and self.full(i,a):
            await self.s.received.wait()

    def submit(self,v,i,a):
        from rolling import no_wait
        s=self.s
        # A move decided on a newer screen does not wait for the older reply to end.
        takeover=(no_wait() and self.owner is not None and self.owner<i and not self.pressed
                  and self.newer_move(v,i,a))
        if takeover:s.log('move_takeover',turn=i,owner=self.owner)
        if self.owner is not None and self.owner!=i and not takeover:
            raise Replan('another response is streaming an input sequence')
        if self.full(i,a):
            raise Replan('observe queued gestures before extending this sequence')
        # A rejected repetition did not change the screen. Check alternative inputs normally.
        if a['action']!='release' and self.stale_dsl(v) and (a['action'] in ('done','blocked') or v.source<getattr(s,'mismatch_frame',0)):
            s.log('obsolete',turn=i,frame=v.source,reason='stale_dsl',action=a)
            raise StaleContext('review current evidence before further input')
        if v.source<getattr(s,'mismatch_frame',0) and a['action'] in ('done','blocked'):
            s.log('obsolete',turn=i,frame=v.source,reason='effect_mismatch',action=a)
            raise StaleContext('review the latest evidence before terminating')
        changed=len(s.history)!=v.prior+v.count
        newer=changed and self.newer_move(v,i,a)
        unpressed=changed and not newer and self.unpressed(v,a)
        if i<self.last or s.stop or (changed and not newer and not unpressed):
            s.log('obsolete',turn=i,revision=v.prior,current=len(s.history),action=a)
            error=Replan if s.stop else StaleContext
            raise error('a newer proposal or execution has changed the plan')
        self.last=i
        for key in ('source','source_view','boundary','prior','count','decision','criteria','intent_source','request_attempt'):
            setattr(s,key,getattr(v,key))
        s.detail=v.detail
        s.protocol_error=None
        if unpressed:
            # Check duplicates against the unseen inputs, not against this reply's own lines.
            v.passed=len(s.history)-v.prior-v.count
            s.prior=v.prior+v.passed
            a=dict(a,independent=True)
        if newer:
            # Include all intervening moves in dependency checks. Keep v.prior frozen
            # so a following click or drag cannot inherit this exception.
            s.prior=len(s.history)
            a=dict(a,independent=True)
        s.accept(i,a)
        if unpressed:s.log('ignored_unpressed',turn=i,frame=v.source,step=len(s.history),unseen=v.passed)
        if newer:
            previous=s.history[-2]
            # Only retire a lone unstarted move after its replacement passed accept().
            if (previous['status']=='queued' and previous['step']==s.finished+1
                    and not previous.get('requires_previous_ack') and not getattr(s,'command_hold',None)
                    and os.getenv('SKYDIVE_REPLACE_QUEUED_MOVE')=='1'):
                previous['status']='superseded'
                s.log('superseded',step=previous['step'],reason='newer_move',replacement=len(s.history))
            elif previous['status']!='ACK':
                s.history[-1]['requires_previous_ack']=True
            s.log('newer_move',turn=i,frame=v.source,previous_step=previous['step'],
                  previous_status=previous['status'],step=len(s.history),intervening=len(s.history)-1-v.prior)
        if getattr(v,'parallel_dsl',False) and a['action'] not in ('done','blocked'):
            self.owner=i
            if a['action'] in ('down','up'):self.pressed=a['action']=='down'
        v.count=s.count
