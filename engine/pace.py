"""Pick the request pace from the screen.

work: the screen is still. One request at a time. After a reply without a command, only once something changes.
      When the scene changes by itself, its new state goes out at once, beside the replies under way.
track: the screen keeps changing by itself. Overlapping requests.
       The faster things move, or the more often something new happens, the closer together they are.
What one request may hold follows from the pace: the closer together requests are, the smaller they have to be.
"""
import statistics
import time
from collections import deque

from .screen import speeds

SHORTEST = .25          # seconds between two requests, at the least
LANES = 4               # requests that may be under way at the same time
PER_MINUTE = 1_000_000  # input tokens a minute. The service allows 4,000,000, but every earlier screen makes a reply about 60 ms later
MOST = 60_000           # input tokens of one request, however long the task. Half of it lost what showed 10 s before
SETTLE = .2             # seconds a finished input may still be changing the screen
MOVING = .5             # this much uninterrupted change starts tracking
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
        """Measured, not assumed: None without 16 samples of motion and a known delay. 0 if 16 looks saw none."""
        looks = [v for _, v in tuple(self.speeds)]
        moving = [v for v in looks if v]
        if self.delay_ms is None or len(looks) < 16:
            return None
        if not moving:
            return 0
        # The fastest, not a typical one: something fast starts among slow things, and many looks miss it.
        return max(moving) if len(moving) >= 16 else None

    def interval(self):
        """Seconds between requests, up to one whole reply, which is one request at a time."""
        speed = self.speed()
        if speed is None:
            return SHORTEST
        limits = [STEP/speed] if speed else []
        if len(self.onsets) >= 4:  # two looks for each new event, the first early enough to answer before the next one
            times = list(self.onsets)
            # An event missed beside our own input makes a gap two or three periods long. Go by the short gaps.
            gaps = sorted(b-a for a, b in zip(times, times[1:]))
            period = gaps[len(gaps)//4]
            limits.append(min(period/2, period-self.delay_ms/1000))
        return max(SHORTEST, min(limits+[self.delay_ms/1000])) if limits else SHORTEST

    def input_limit(self):
        return min(MOST, int(PER_MINUTE*(self.interval() if self.tracking else 60)/60))

    def replied(self, acted):
        self.observing_since = None if acted else time.monotonic()

    def news(self, s, last):
        """The scene changed after screen `last`, not through our input, and has come to rest."""
        if self.tracking or s.last_major <= last or s.finished < len(s.history):
            return False
        frame = next((f for f in s.frames if f.n == s.last_major), None)
        return frame is not None and s.frames[-1].at-frame.at >= REST and not own_effect(s, frame)

    def resting(self, asked_at):
        """Still screen, nothing to do: skip requests that would show the same picture."""
        return (not self.tracking and self.observing_since is not None and self.changed_at <= asked_at
                and time.monotonic()-self.observing_since < RECHECK)
