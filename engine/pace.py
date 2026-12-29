"""Pick the request pace from the screen.

work: the screen is still. One request at a time. After a reply without a command, only once something changes.
      When the scene changes after that, its new state goes out at once, beside the replies under way.
track: the screen keeps changing by itself. Requests overlap once something is seen to move fast or new things keep
       happening. The faster or the more often, the closer together they are. Until then it is as with work.
What one request may hold follows from the pace: the closer together requests are, the smaller they have to be.
"""
import statistics
import time
from collections import deque

from .screen import speeds

SHORTEST = .25          # seconds between two requests, at the least
LANES = 6               # requests that may be under way at the same time
PER_MINUTE = 3_600_000  # input tokens a minute. The service allows 4,000,000. Cached screens hardly delay a reply: 22 ms in 60 pairs
MOST = 60_000           # input tokens of one request, however long the task. Half of it lost what showed 10 s before
SETTLE = .2             # seconds a finished input may still be changing the screen
MOVING = 1              # this much uninterrupted change starts tracking. Sliding to another desktop or a full screen takes about half of it
STILL = 1               # this much stillness ends it
CALM = 2                # so does this much time in which less than CHANGING of the captures changed: things that appear
CHANGING = .4           # one by one never leave a whole second still. In recorded games it was never less during play
STEP = .15              # ask again each time the fastest thing has crossed this much of the screen
REST = .1               # seconds without a change of the scene until its new state is there to see
RECHECK = 2             # look again after this even without a change
MEMORY = 15             # seconds of motion that count


def own_effect(s, frame):
    """Whether a change in this frame may come from our own input."""
    if any(r['action'] not in ('sleep', 'wait') for r in s.history[frame.finished:]):
        return True
    row = s.history[frame.finished-1] if frame.finished else {}
    return 'end_ms' in row and frame.at < s.started+row['end_ms']/1000+SETTLE


class Pace:
    def __init__(self):
        self.tracking = False
        self.seen = 0
        self.changed_at = 0
        self.window = deque()
        self.observing_since = None
        self.speeds = deque()  # (time, speed of the fastest thing seen moving, 0 when nothing was)
        self.recent = deque(maxlen=8)  # changed pixels in the last frames
        self.surge = False
        self.onsets = deque()  # times when something new began to change
        self.delay_ms = None  # from a screen to the first input decided from it

    def update(self, s):
        for frame in [f for f in s.frames if f.n > self.seen]:
            self.seen = frame.n
            changed = frame.pixels > 0
            if changed:
                self.changed_at = frame.at
            own = own_effect(s, frame)
            self.notice(frame, own)
            if self.tracking:
                self.window.append((frame.at, changed))
                calm = frame.at-self.window[0][0] >= CALM
                while frame.at-self.window[0][0] > CALM:
                    self.window.popleft()
                if (frame.at-self.changed_at >= STILL
                        or calm and sum(c for _, c in self.window) < CHANGING*len(self.window)):
                    self.switch(s, False)
                continue
            if own:
                self.window.clear()
                continue
            self.window.append((frame.at, changed))
            while frame.at-self.window[0][0] > MOVING:
                self.window.popleft()
            if (len(self.window) >= 4 and frame.at-self.window[0][0] >= .8*MOVING
                    and sum(c for _, c in self.window) >= .8*len(self.window)):
                self.switch(s, True)

    def notice(self, frame, own):
        """Steady motion changes about as many pixels in every frame. A new event stands out from that."""
        surge = (len(self.recent) == self.recent.maxlen and frame.pixels >= 12
                 and frame.pixels > 2*statistics.median(self.recent) and not own)
        if surge and not self.surge:
            self.onsets.append(frame.at)
        self.surge = surge
        self.recent.append(frame.pixels)
        while self.onsets and frame.at-self.onsets[0] > MEMORY:
            self.onsets.popleft()

    def switch(self, s, tracking):
        self.tracking = tracking
        self.window.clear()
        s.log('pace', state='track' if tracking else 'work', frame=self.seen)

    def measure(self, frames):
        """Runs beside the requests: about 10 ms."""
        self.speeds.append((frames[-1].at, max(speeds(frames), default=0)))
        while self.speeds and frames[-1].at-self.speeds[0][0] > MEMORY:
            self.speeds.popleft()

    def speed(self):
        """Of the fastest thing seen, 0 while nothing was. Not a typical one: something fast starts among slow things,
        and many looks miss it."""
        return max((v for _, v in tuple(self.speeds)), default=0)

    def whole(self):
        """Seconds one reply takes, about a second until that is measured."""
        return (self.delay_ms or 1000)/1000

    def interval(self):
        """Seconds between requests, up to one whole reply, which is one request at a time."""
        speed = self.speed()
        limits = [self.whole()]+([STEP/speed] if speed else [])
        if len(self.onsets) >= 4:  # two looks for each new event, the first early enough to answer before the next one
            times = list(self.onsets)
            # An event missed beside our own input makes a gap two or three periods long. Go by the short gaps.
            gaps = sorted(b-a for a, b in zip(times, times[1:]))
            period = gaps[len(gaps)//4]
            limits.append(min(period/2, period-self.whole()))
        return max(SHORTEST, min(limits))

    @property
    def overlapping(self):
        """Something has moved too far, or something new has happened, by the time one reply is there. A blinking cursor,
        a busy sign or the dashes around a selection change all the time and go nowhere. Requests nearly one reply apart
        gain nothing and make replies stale."""
        return self.tracking and self.interval() < .75*self.whole()

    def input_limit(self):
        return min(MOST, int(PER_MINUTE*(self.interval() if self.overlapping else 60)/60))

    def replied(self, acted):
        self.observing_since = None if acted else time.monotonic()

    def news(self, s, last):
        """The scene changed after screen `last` and has come to rest. Through our input as well: what a click does
        often shows only after the next request has its screen."""
        if self.overlapping or s.last_major <= last or s.finished < len(s.history):
            return False
        # The effect of an input is news even while something else goes on changing.
        change = s.effect if s.effect > last else s.last_major
        frame = next((f for f in s.frames if f.n == change), None)
        return frame is not None and s.frames[-1].at-frame.at >= REST

    def resting(self, asked_at):
        """Still screen, nothing to do: skip requests that would show the same picture."""
        return (not self.tracking and self.observing_since is not None and self.changed_at <= asked_at
                and time.monotonic()-self.observing_since < RECHECK)
