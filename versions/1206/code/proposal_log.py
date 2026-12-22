"""Run-local planning decisions, separate from delivered input and visible effects."""
from copy import deepcopy
import json

class Proposals:
    def __init__(self):
        self.rows=[]
        self.last=None
        self.methods={}

    def add(self,s,turn,act,status,reason=None,step=None,*,code=None):
        row=dict(proposal_id=f'P{len(self.rows)+1}',turn=turn,attempt=getattr(s,'request_attempt',None),
                 frame=getattr(s,'source',None),action=deepcopy(act),status=status)
        if reason:row['reason']=reason
        if status in ('skipped','withheld') and getattr(s,'skydive_input',False):
            if reason in ('newer screen needs a fresh decision','visual change after decision frame'):
                code='stale_context'
            if code:row['code']=code
            # A slower stream may finish after another observation was already sent.
            chat=getattr(getattr(s,'channel',None),'chat',None)
            row['feedback_turn']=max(turn,getattr(chat,'issued',turn))
        if step is not None:row['input_step']=step
        self.rows.append(row)
        if status!='skipped':
            if status=='withheld':
                target={k:act[k] for k in ('action','x','y','toX','toY','path_mode','points','interpolation','value','dy','ms') if k in act}
                if act['action']=='drag':target.setdefault('path_mode','fixed')
                key=json.dumps(target,sort_keys=True)
                prior=self.methods.get(key)
                row['same_withheld']=1+(prior['same_withheld'] if prior else 0)
                row['consecutive']=1+(prior['consecutive'] if prior and prior is self.last else 0)
                self.methods[key]=row
            else:self.methods.clear()
            self.last=row
        s.log('proposal_result',**row)

    def snapshot(self,state):
        state['proposal_history']=self.rows.copy()
        if self.methods:
            state['reconsider']=dict(last=self.last['proposal_id'],
                withheld=[dict(id=r['proposal_id'],count=r['same_withheld']) for r in self.methods.values()])
