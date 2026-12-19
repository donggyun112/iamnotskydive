"""Only replace an unfinished decision when both outstanding requests stall."""
from collections import deque

class Progress:
    def __init__(self, step):
        self.step = step
        self.sent = self.first = self.last = None
        self.protected = False
        self.samples = deque()

    def delta(self, now, size):
        if self.first is None:
            self.first = now
        self.last = now
        self.samples.append((now, size))
        self.trim(now)

    def trim(self, now):
        while self.samples and self.samples[0][0] <= now - 3:
            self.samples.popleft()

    def reason(self, now):
        if self.protected or self.sent is None:
            return None
        if self.first is None:
            return 'first_output' if now - self.sent >= 3 else None
        if now - self.last >= 2:
            return 'no_output'
        if now - self.first >= 3:
            self.trim(now)
            if sum(n for _, n in self.samples) < 120:
                return 'slow_output'
        return None

def victim(pair, now):
    if len(pair) == 2 and all(p.reason(now) for p in pair):
        return min(pair, key=lambda p: (p.sent, p.step))
