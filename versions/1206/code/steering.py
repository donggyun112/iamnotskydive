"""Cancel an outstanding HTTP call on new evidence, keep only committed messages."""
import asyncio as aio
import time,json,os
import httpx
from operate import api_key
from conversation import Conversation,encode
from vision import image,cv,np


def significant(old,new):
    delta=cv.absdiff(image(old),image(new))
    if (delta.max(axis=2)>45).mean()>.20:return 'large visual change'
    return None


class Channel:
    def __init__(self,s,system):
        self.s=s
        self.chat=Conversation(s.out,system,s.goal,s.asset and s.asset.name)
        self.http=httpx.AsyncClient(base_url='https://openrouter.ai/api/v1/',
            timeout=40,headers={'Authorization':'Bearer '+api_key()})
        self.attempt=0

    async def close(self):
        if hasattr(self,'gateway_http'):await self.gateway_http.aclose()
        await self.http.aclose()

    from wire import post

    async def wait_result(self,source):
        s=self.s
        while not s.last_result or s.last_result[0]<=source:
            await s.changed.wait()
        return s.last_result

    async def watch(self,step,old):
        s=self.s
        while True:
            new=s.frames[-1]
            if new.n>old.n:
                reason=significant(old,new)
                if not reason and s.timeline.last_major>old.n:
                    reason='local visual change'
                if reason and getattr(s,'reactive',False) and s.count:
                    # The executor arbitrates accepted clicks and completed gestures.
                    # Their own effects must not cancel the response that issued them.
                    return False
                if reason:
                    s.log('change_trigger',step=step,frame=new.n,reason=reason)
                    return True
            await s.changed.wait()

    async def turn(self,step,state):
        s=self.s
        initial=next(f for f in reversed(s.frames) if f.n==state['latest_frame'])
        retries=0
        while True:
            self.attempt+=1
            if hasattr(self,'gateway_http'):
                self.request_state=encode({k:None if k in ('interval','changes') else v for k,v in state.items()})
            payload=self.chat.prepare(step,state)
            payload.update(stream=True,stream_options={'include_usage':True})
            archive=payload
            compressed=bool(state.get('full_history') and state.get('interval',{}).get('codec')=='rgb-patch-v1'
                            and os.getenv('HISTORY_DEDUP','1')=='1')
            if compressed:
                if os.getenv('CROSS_TURN_SHEETS')=='1':self.chat.data.setdefault('patch_group',8)
                from history_codec import pack
                packed=await aio.to_thread(pack,archive['messages'],self.chat.data.get('patch_group',1))
                payload=dict(archive,messages=packed)
            image_count=sum(c['type']=='image_url' for m in payload['messages'] if isinstance(m['content'],list) for c in m['content'])
            s.log('payload',step=step,dedup=compressed,attempt=self.attempt,frame=state['latest_frame'],total_images=image_count,
                  prior_decisions=sum(m['role']=='assistant' for m in payload['messages']),
                  history_before_checkpoint=self.chat.data.get('visual_checkpoint',0),
                  images=sum(c['type']=='image_url' for c in payload['messages'][-1]['content']),
                  changes=[r['frame'] for r in state.get('changes',[])])
            saw_before=len(s.history)
            job=aio.create_task(self.post('chat/completions',payload,step))
            guard=None
            result_mode=getattr(s,'result_steering',False)
            if os.getenv('STEERING')=='review':
                from planner_review import Review
                self.review=Review(self,initial)
                guard=aio.create_task(self.review.monitor())
            elif result_mode:
                guard=aio.create_task(self.wait_result(initial.n))
            elif s.steering and s.mode in ('fast','jev') and 'pending' not in state and retries<1:
                guard=aio.create_task(self.watch(step,initial))
            try:
                if guard:
                    await aio.wait([job,guard],return_when=aio.FIRST_COMPLETED)
                    if guard.done() and guard.result() and not job.done() and not s.stop:
                        job.cancel()
                        await aio.gather(job,return_exceptions=True)
                        if job.cancelled():
                            if getattr(self,'review',None):
                                s.log('review_interrupt',attempt=self.attempt,reason=guard.result())
                                if guard.result()=='done':
                                    s.stop='done'
                                    return None,None
                            if result_mode:
                                frame,command=guard.result()
                                s.log('result_interrupt',step=step,attempt=self.attempt,command=command,frame=frame)
                                if s.decision is not None:
                                    state.setdefault('interrupted_observations',[]).append(
                                        dict(source=initial.n,observation=s.decision.model_dump()))
                            elif getattr(s,'integrated',False):
                                s.supersede_pending()
                            retries+=1
                            s.log('cancel',step=step,attempt=self.attempt,original=initial.n,
                                  accepted=len(s.history)-saw_before,held=s.held,
                                  running=[r['step'] for r in s.history if r['status']=='in flight'])
                            s.count=0
                            current=s.frames[-1]
                            state.update(latest=s.compact(current.obs),latest_frame=current.n,
                                saved_files=list(s.files),history=[row.copy() for row in s.history])
                            initial=current
                            if result_mode:
                                for key in ('completion_review','previous_format_error','screen_evidence'):
                                    state.pop(key,None)
                            s.snapshot(step,state,current)
                            s.log('restart',step=step,frame=current.n,held=s.held)
                            continue
                    if not guard.done():
                        s.log('monitor_closed',step=step)
                obj,sent,received=await job
                if sent is None:raise RuntimeError('missing send timestamp')
                if compressed:
                    obj['patch_group']=self.chat.data.get('patch_group',1)
                result=self.chat.finish(step,state,archive,obj,sent,received)
                if result[0] or s.timeline.all_frames:s.timeline.commit(state['latest_frame'])
                return result
            except httpx.HTTPStatusError as e:
                if not getattr(s,'integrated',False) or e.response.status_code not in (400,404,413):raise
                if os.getenv('FREEFALL_INPUT')=='1':raise
                msg=e.response.text.lower()
                if not any(t in msg for t in ('filter by image support','too many images','maximum context','image limit','context length')):raise
                if state.get('full_history'):
                    key='patch_group' if compressed else 'sheet_size'
                    size=self.chat.data.get(key,1)
                    s.log('history_limit',step=step,images=image_count,group=size,http=e.response.status_code,detail=msg[:200])
                    if size>=(32 if compressed else 4) or len(payload['messages'])<=2:raise
                    self.chat.data[key]=max(8,size*2) if compressed else 4
                    continue
                if s.timeline.all_frames and len(payload['messages'])<=2:
                    from frame_delivery import deliver
                    first=s.timeline.committed+1
                    last=state['latest_frame']
                    if first>=last:raise
                    await deliver(self,(first+last)//2,'overflow')
                    current=s.frames[-1]
                    state.update(latest=s.compact(current.obs),latest_frame=current.n,
                                 saved_files=list(s.files),history=[row.copy() for row in s.history])
                    initial=current
                    s.snapshot(step,state,current)
                    continue
                if len(payload['messages'])<=2:raise
                # Other tasks can commit inputs during a proposal-only request.
                if len(s.history)!=saw_before and not getattr(self,'proposal_only',False):raise
                if self.chat.data.get('visual_checkpoint')==len(self.chat.data['turns']):raise
                self.chat.data['visual_checkpoint']=len(self.chat.data['turns'])
                s.log('checkpoint',step=step,images_before=image_count,reason=e.response.status_code)
                current=s.frames[-1]
                state.update(latest=s.compact(current.obs),latest_frame=current.n,
                             saved_files=list(s.files),history=[row.copy() for row in s.history])
                initial=current
                s.snapshot(step,state,current)
                continue
            finally:
                tasks=[t for t in (job,guard) if t is not None]
                for t in tasks:
                    if not t.done():t.cancel()
                await aio.gather(*tasks,return_exceptions=True)
