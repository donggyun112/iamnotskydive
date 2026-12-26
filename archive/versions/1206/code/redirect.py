"""A pending click can lose permission to press without stopping observation."""
import time
from feedback import changed_target,pixels


class Approach:
    def __init__(self, session, record, dest):
        self.s = session
        self.record = record
        self.dest = dest
        self.revoked = False
        self.closed = False
        self.checked = record['source_frame']
        self.reference = pixels(session.feedback.sources[record['step']])

    def check(self, final=False):
        s = self.s
        if self.closed or self.revoked or (not final and s.timeline.last_major <= self.checked):
            return
        self.checked=s.timeline.last_major
        if not changed_target(self.reference,pixels(s.frames[-1]),self.dest):
            s.log('target_stable',step=self.record['step'],frame=self.checked)
            return
        self.revoked = True
        self.record['status'] = 'superseded'
        self.record['press_skipped'] = True
        self.record['changed_frame'] = s.timeline.last_major
        s.effects.pending.pop(self.record['step'], None)
        s.invalid_through = len(s.history)
        s.wait_for = 0
        # A preceding input may have revealed a target that was absent at planning time.
        source=s.feedback.sources[self.record['step']]
        prior=self.record['step']-1
        intent=self.record['action'].get('intent')
        if (getattr(s,'compact_progress',False) and intent and
                prior>getattr(source,'finished',0) and s.history[prior-1]['status']=='ACK'):
            s.defer_intent(intent,prior,s.frames[-1].n,'target changed after prior input')
        code='stale_context' if getattr(s,'skydive_input',False) else None
        if code:self.record['code']=code
        s.supersede_pending(code)
        s.log('press_withheld', step=self.record['step'], frame=s.timeline.last_major,
              source=self.record['source_frame'], cursor=s.cursor, dest=self.dest)

    def replaced(self):
        return self.revoked and (self.s.stop or len(self.s.history) > self.s.invalid_through)

    async def authorize(self):
        # Sample after reaching the target, including changes during the last move.
        if not self.revoked:
            await self.s.fresh(time.monotonic())
            self.check(final=True)
        self.closed = True
        if self.revoked:
            self.s.log('approach_end',step=self.record['step'],cursor=self.s.cursor,
                       dest=self.dest,replaced=bool(self.replaced()))
        return not self.revoked

def coast_point(start,dest,elapsed,window):
    import math
    fraction=min(1.,max(0.,elapsed/window))
    distance=math.dist(start,dest)
    # Bound the remaining travel toward a revoked target to two normal steps.
    span=min(.5,32/max(1,distance))
    return tuple(x+(y-x)*span*fraction*(2-fraction) for x,y in zip(start,dest))

async def brake(s,approach,mouse,trace):
    import asyncio
    start=s.cursor
    began=time.monotonic()
    window=getattr(s,'redirect_window',2.)
    s.log('brake_start',step=approach.record['step'],cursor=start,window=window)
    while not approach.replaced() and not s.held:
        if approach.record.get('code')=='user_input':break
        elapsed=time.monotonic()-began
        if elapsed>=window:break
        point=coast_point(start,approach.dest,elapsed,window)
        if tuple(map(round,point))!=tuple(map(round,s.cursor)):
            await mouse.move(*point)
            s.cursor=point
            trace('mousemove')
        await asyncio.sleep(.008)
    s.log('brake_end',step=approach.record['step'],cursor=s.cursor,replaced=bool(approach.replaced()))
