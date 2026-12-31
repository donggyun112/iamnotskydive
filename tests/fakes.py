"""A page and a model without a browser or a service."""
import asyncio
import tempfile
import time
from pathlib import Path

import cv2 as cv
import numpy as np

from engine.conversation import Conversation
from engine.requests import Reply, Requests
from engine.screen import Frame
from engine.session import Session

SIZE = (1376, 890)


def jpg(x=None, size=SIZE):
    """A grey screen, with a white square at x if given."""
    image = np.full((size[1], size[0], 3), 90, np.uint8)
    if x is not None:
        image[400:460, x:x+60] = 255
    return cv.imencode('.jpg', image)[1].tobytes()


BLANK = jpg()


class Device:
    def __init__(self, page, name):
        self.page, self.name = page, name

    def __getattr__(self, action):
        async def call(*args, **kw):
            if self.page.slow:
                await asyncio.sleep(self.page.slow)
            if action in self.page.broken:
                raise RuntimeError(action+' failed')
            self.page.done.append((action, *args, *kw.values()))
        return call


class Page:
    viewport_size = dict(width=SIZE[0], height=SIZE[1])

    def __init__(self):
        self.done, self.broken = [], set()
        self.slow = 0
        self.focused = True
        self.picture = BLANK
        self.mouse, self.keyboard = Device(self, 'mouse'), Device(self, 'keyboard')

    def on(self, event, handler):
        pass

    async def screenshot(self, path=None, **_):
        await asyncio.sleep(.005)
        if path:
            Path(path).write_bytes(self.picture)
        return self.picture

    async def evaluate(self, _):
        return self.focused


class Terra:
    """Answers request n with script[n], a text or a function of the messages. Empty after that."""
    def __init__(self, *script, think=.02):
        self.script, self.think = script, think
        self.asked = []  # (time, messages)

    async def reply(self, messages, number, think=False):
        self.asked.append((time.monotonic(), messages))
        await asyncio.sleep(self.think)
        text = self.script[number-1] if number <= len(self.script) else ''
        text = text(messages) if callable(text) else text
        if text is None:
            raise TimeoutError
        for line in text.splitlines(keepends=True):
            yield line
            await asyncio.sleep(0)


def session(goal='Do it'):
    return Session(Page(), goal, tempfile.mkdtemp())


def frame(s, n=1, pixels=0, at=None, finished=None, picture=BLANK):
    """Add a capture to the session."""
    f = Frame(n=n, at=time.monotonic() if at is None else at, jpg=picture, size=s.size, cursor=s.cursor,
              finished=s.finished if finished is None else finished, modifiers=[], rtt_ms=30.5, pixels=pixels)
    s.frames.append(f)
    s.changed.set()
    s.changed = asyncio.Event()
    return f


def reply(s, n=1, f=None, unseen=False):
    f = f or s.frames[-1]
    s.asked = max(s.asked, n)
    return Reply(n=n, frame=f, boundary=f.finished, prior=len(s.history), closer=False, unseen=unseen)


def requests(s, terra=None):
    return Requests(s, Conversation(s.out, s.goal), terra or Terra())


async def play(terra, seconds=5, prepare=None, goal='Do it', missing=None):
    """The whole engine on the fake page until the task ends or the time is up."""
    s = session(goal)
    if prepare:
        prepare(s)
    r = requests(s, terra)
    r.missing = missing
    tasks = [asyncio.create_task(x) for x in (s.observe(), s.execute())]
    try:
        async with asyncio.timeout(seconds):
            await r.run()
            await s.queue.join()
    except TimeoutError:
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        s.trace.close()
    return s, r


def trace(s, event):
    import json
    return [r for r in map(json.loads, Path(s.out/'trace.jsonl').open()) if r['event'] == event]
