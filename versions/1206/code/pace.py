"""Pick the request pace from the screen (SKYDIVE_ADAPTIVE=1).

work: the screen is still. One request at a time.
observe: still, and the model answered wait or nothing. Ask again once the screen changes.
track: the screen keeps changing by itself. Overlapping requests.
       The faster things move, or the more often something new happens, the closer together they are.
What one request may hold (input_limit) follows from the pace: the closer together requests are, the smaller they have to be.
"""
import math
import os
import statistics
import time
from collections import deque

PER_MINUTE=1_000_000  # input tokens the service accepts in a minute
MOST=20_000    # input tokens of one request, however long the task
SETTLE=.2      # seconds a finished input may still be changing the screen
MOVING=.5      # this much uninterrupted change starts tracking
STILL=1        # this much stillness ends it
STEP=.15       # ask again each time the fastest thing has crossed this much of the screen
RECHECK=2      # an observing model looks again after this even without a change

def adaptive():
    return os.getenv('SKYDIVE_ADAPTIVE')=='1'

def check_options():
    needed=dict(INPUT_CONTRACT='skydive',SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NO_WAIT='1',SKYDIVE_APPEND_HISTORY='1')
    wrong=[k for k,v in needed.items() if os.getenv(k)!=v]
    if wrong:raise ValueError('SKYDIVE_ADAPTIVE=1 also needs '+', '.join(f'{k}={needed[k]}' for k in wrong))

def only_observes(reply):
    return all(line.strip() in ('','wait') for line in reply.splitlines())

def own_effect(s,frame):
    """Whether a change in this frame may come from our own input."""
    if any(r['action']['action'] not in ('sleep','wait_until') for r in s.history[frame.finished:]):return True
    row=s.history[frame.finished-1] if frame.finished else {}
    return 'receipt_ms' in row and frame.at<s.started+row['receipt_ms']/1000+SETTLE

class Pace:
    def __init__(self):
        self.state='work'
        self.seen=0
        self.changed_at=0
        self.window=deque()
        self.observing_since=None
        self.speeds=deque()  # (time, screens per second) of the fastest thing seen moving, 0 when nothing was
        self.recent=deque(maxlen=8)  # changed pixels in the last frames
        self.surge=False
        self.onsets=deque()  # times when something new began to change
        self.delay_ms=None

    def input_limit(self,shortest):
        gap=self.interval(shortest) if self.state=='track' else 60
        return min(MOST,int(PER_MINUTE*gap/60))

    def update(self,s):
        for frame in [f for f in s.frames if f.n>self.seen]:
            self.seen=frame.n
            changed=frame.delta['pixels']>0
            if changed:self.changed_at=frame.at
            self.notice(s,frame)
            if self.state=='track':
                if frame.at-self.changed_at>=STILL:self.switch(s,'work')
                continue
            if own_effect(s,frame):
                self.window.clear()
                continue
            self.window.append((frame.at,changed))
            while frame.at-self.window[0][0]>MOVING:self.window.popleft()
            if (len(self.window)>=4 and frame.at-self.window[0][0]>=.8*MOVING
                    and sum(c for _,c in self.window)>=.8*len(self.window)):
                self.switch(s,'track')

    def notice(self,s,frame):
        """Steady motion changes about as many pixels in every frame. A new event stands out from that."""
        pixels=frame.delta['pixels']
        surge=(len(self.recent)==self.recent.maxlen and pixels>=12 and pixels>2*statistics.median(self.recent)
               and not own_effect(s,frame))
        if surge and not self.surge:self.onsets.append(frame.at)
        self.surge=surge
        self.recent.append(pixels)
        while self.onsets and frame.at-self.onsets[0]>15:self.onsets.popleft()

    def switch(self,s,state):
        self.state=state
        self.window.clear()
        s.log('pace',state=state,frame=self.seen)

    def measure(self,frames):
        """Runs beside the requests: about 10 ms for two small image decodes and sparse optical flow."""
        from visual_control import _moving_points
        found=[math.hypot(*delta)/seconds/1000 for _,delta,seconds in _moving_points(frames,frames[-1])]
        self.speeds.append((frames[-1].at,max(found,default=0)))
        while self.speeds and frames[-1].at-self.speeds[0][0]>15:self.speeds.popleft()

    def speed(self):
        """Measured, not assumed: None without 16 samples of motion and a known delay. 0 if 16 looks saw none."""
        looks=[v for _,v in tuple(self.speeds)]
        speeds=[v for v in looks if v]
        if self.delay_ms is None or len(looks)<16:return None
        if not speeds:return 0
        # The fastest, not a typical one: something fast starts among slow things, and many looks miss it.
        if len(speeds)>=16:return max(speeds)

    def interval(self,shortest):
        """Seconds between requests, up to one whole reply, which is one request at a time."""
        speed=self.speed()
        if speed is None:return shortest
        limits=[STEP/speed] if speed else []
        if len(self.onsets)>=4:  # two looks for each new event, the first early enough to answer before the next one
            times=list(self.onsets)
            # An event missed beside our own input makes a gap two or three periods long. Go by the short gaps.
            gaps=sorted(b-a for a,b in zip(times,times[1:]))
            period=gaps[len(gaps)//4]
            limits.append(min(period/2,period-self.delay_ms/1000))
        return max(shortest,min(limits+[self.delay_ms/1000])) if limits else shortest

    def replied(self,reply):
        self.observing_since=time.monotonic() if only_observes(reply) else None

    def resting(self,asked_at):
        """Still screen, nothing to do: skip requests that would show the same picture."""
        return (self.state=='work' and self.observing_since is not None and self.changed_at<=asked_at
                and time.monotonic()-self.observing_since<RECHECK)
