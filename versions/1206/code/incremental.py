from copy import deepcopy
from scheduling import Replan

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
    def submit(self,v,i,a):
        s=self.s
        if self.owner is not None and self.owner!=i:
            raise Replan('another response is streaming an input sequence')
        if self.owner==i and not self.pressed:
            # Cut only between gestures when generation outruns delivery.
            pending=s.history[s.finished:]
            if a['action']!='release' and sum(row['action']['action'] in ('click','up','drag','path','type','key','scroll','hold','button_down')
                   and row['status']!='superseded' for row in pending)>=MAX_PENDING_GESTURES:
                raise Replan('observe queued gestures before extending this sequence')
        # A rejected repetition did not change the screen. Check alternative inputs normally.
        if a['action']!='release' and self.stale_dsl(v) and (a['action'] in ('done','blocked') or v.source<getattr(s,'mismatch_frame',0)):
            s.log('obsolete',turn=i,frame=v.source,reason='stale_dsl',action=a)
            raise Replan('review current evidence before further input')
        if v.source<getattr(s,'mismatch_frame',0) and a['action'] in ('done','blocked'):
            s.log('obsolete',turn=i,frame=v.source,reason='effect_mismatch',action=a)
            raise Replan('review the latest evidence before terminating')
        if i<self.last or s.stop or len(s.history)!=v.prior+v.count:
            s.log('obsolete',turn=i,revision=v.prior,current=len(s.history),action=a)
            raise Replan('a newer proposal or execution has changed the plan')
        self.last=i
        for key in ('source','source_view','boundary','prior','count','decision','criteria','intent_source','request_attempt'):
            setattr(s,key,getattr(v,key))
        s.detail=v.detail
        s.protocol_error=None
        s.accept(i,a)
        if getattr(v,'parallel_dsl',False) and a['action'] not in ('done','blocked'):
            self.owner=i
            if a['action'] in ('down','up'):self.pressed=a['action']=='down'
        v.count=s.count
