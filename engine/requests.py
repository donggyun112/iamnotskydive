"""When to ask, and what happens with a reply while it is still arriving."""
import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field

from .commands import Lines
from .notes import look_up
from .pace import LANES, Pace
from .screen import Frame
from .session import SPOKE, Duplicate, Refused, Stale

REPEATS = 4  # the same line this many times in a row ends a reply
TAPS = 40    # but a key may be meant that often, to erase or to step
STUCK = 20  # replies in a row that say something and bring no input: the task is blocked. Empty ones only wait
QUIET = 3    # seconds of silence after which speech that asked for nothing is over
LEFT = 60    # and after the last input or wait, if there was one. It may be waiting for a page to load


@dataclass
class Reply:
    n: int
    frame: Frame
    boundary: int         # inputs that had ended before its screen was captured
    prior: int            # inputs admitted before it was asked for
    closer: bool          # its screen answers an inspect
    think: bool = field(default=False, kw_only=True)  # it may reason first
    unseen: bool          # it may repeat an input whose result its screen does not show
    count: int = 0        # inputs admitted from it
    last: str = None      # what the newest of them was
    ahead: bool = False   # it moved before those results were seen
    acted: bool = False   # it had a command, a note or an end
    planned: bool = False
    looked: bool = False  # it described the screen
    waits: bool = False   # for something the user asked it to wait for
    text: str = ''
    request: list = field(default_factory=list)
    format_error: str = None
    window: tuple = None
    tracking: bool = False
    first_text_ms: int | None = None


class Requests:
    def __init__(self, session, conversation, terra, missing=None):
        self.s, self.conversation, self.terra = session, conversation, terra
        self.missing = missing  # see check.py
        self.objected = None    # inputs and messages of the user when it last found something
        self.pace = Pace()
        self.newest = 0       # newest reply that has ended
        self.answer = None    # to a memo or history line, for the next request
        self.lost = 0         # replies in a row that never came or broke off
        self.stuck = 0        # see STUCK
        self.lookups = set()  # in the history since the last input. Only one asked for again gets nowhere
        self.told = 0         # how many of the user's messages the requests have
        self.waited = None    # when the screen of the newest reply that waits was taken

    async def run(self):
        """Ask again and again until the task has ended. Never waits for a command to be carried out."""
        s, pace = self.s, self.pace
        active = {}  # the request each of these tasks is about
        measuring = newest = None
        sent = asked_at = measured = came = last = 0
        try:
            while True:
                if measuring and measuring.done():
                    measuring.result()
                    measuring = None
                for task in [t for t in active if t.done()]:
                    del active[task]
                    task.result()
                if s.stop:
                    return s.stop
                current = [t for t, n in active.items() if not s.outdated(n) and n != s.cut]  # the others can do nothing more
                pace.update(s)
                if s.frames and s.frames[-1] is not newest:
                    newest, came = s.frames[-1], time.monotonic()
                if s.detail:
                    if len(current) >= (LANES if pace.overlapping else 1):
                        await asyncio.wait(current, return_when=asyncio.FIRST_COMPLETED)
                        continue
                    s.detail_next = True
                    while s.detail_next and not s.stop:  # taken once the inputs before it have ended
                        await s.fresh(time.monotonic())
                # On its own clock, so that fewer requests do not mean fewer samples.
                if pace.tracking and measuring is None and time.monotonic() >= measured+.25:
                    measured = time.monotonic()
                    measuring = asyncio.create_task(asyncio.to_thread(pace.measure, list(s.frames)[-12:]))
                gap, overlapping = pace.interval(), pace.overlapping
                # The model chose this pause itself. While it reasons, replies without reasoning would act on guesses.
                paused = s.thinking or any(r['action'] == 'wait' for r in s.history[s.finished:])
                said = len(s.said) > self.told  # goes out at once, whatever is under way
                news = pace.news(s, last)  # may be gone again before the reply under way has ended
                free = (len(active) < LANES and (overlapping or said or news or not current or s.unheard and s.thinking)
                        and (not overlapping or s.detail or time.monotonic() >= sent+gap))
                frame = None
                if free and (said or s.unheard or not paused) and (s.detail or said or s.unheard or s.again or not pace.resting(asked_at)):
                    frame = self.next_frame(last)
                # The next screen is closer than this one is old. Sending this one only adds delay.
                if overlapping and frame and not s.detail and time.monotonic() > came+.02:
                    frame = None
                if frame is None:
                    screen = asyncio.ensure_future(s.changed.wait())
                    try:
                        await asyncio.wait({screen, *active}, timeout=.05, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        screen.cancel()
                    continue
                last, asked_at, sent = frame.n, frame.at, time.monotonic()
                pace.observing_since = None
                s.log('request', reply=s.asked+1, frame=frame.n, under_way=len(active), pace='track' if overlapping else 'work',
                      interval_ms=round(1000*gap) if overlapping else None)
                task = asyncio.create_task(self.one(*self.ask(frame)))
                active[task] = s.asked
        finally:
            if measuring:
                active[measuring] = None
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)

    def next_frame(self, last):
        """The newest screen, unless it was captured before an input ended whose effect it should show."""
        s = self.s
        frame = s.frames[-1] if s.frames else None
        if frame and frame.n > last and (frame.finished >= s.finished or s.only_moves(s.history[frame.finished:])):
            return frame
        return None

    def ask(self, frame):
        s = self.s
        s.asked += 1
        s.again = s.unheard = False
        reply = Reply(n=s.asked, frame=frame, boundary=frame.finished, prior=len(s.history), closer=s.detail,
                      unseen=self.pace.overlapping and frame.finished < len(s.history))
        if hasattr(s.page, 'input_window'):
            reply.window = s.page.input_window()
        if s.detail:
            reply.think, s.detail, s.think, s.looked = s.think, False, False, reply.n
            s.thinking = reply.n if reply.think else s.thinking
        if len(s.said) > self.told:
            self.told, self.stuck = len(s.said), 0
        answer, self.answer = self.answer, None
        reply.tracking = self.pace.overlapping and not reply.think
        self.pace.delay_ms = s.input_delay()
        return reply, self.conversation.ask(s, reply, answer, self.pace.input_limit()), answer

    async def one(self, reply, messages, answer):
        s = self.s
        try:
            async with aclosing(self.terra.reply(messages, reply.n, think=reply.think)) as arriving:
                await self.read(reply, arriving)
            self.lost = 0
        except TimeoutError:
            # The next request asks again. This many in a row mean the service is not answering.
            self.lost += 1
            if self.lost > LANES:
                raise
            s.log('reply_lost', reply=reply.n)
            await asyncio.sleep(self.lost)
            if not reply.text and s.outdated(reply.n):
                return
            if not reply.text:
                self.answer, s.detail = self.answer or answer, s.detail or reply.closer
                s.think = s.think or reply.think
                return
            # It broke off halfway. What had arrived was carried out, so it stays in the conversation.
        finally:
            if s.owner == reply.n:
                s.owner = None
            if s.thinking == reply.n:
                s.thinking = None
        if reply.n > self.newest:
            self.newest = reply.n
            s.format_error, s.only_planned = reply.format_error, reply.planned
            self.pace.replied(reply.acted)
            if reply.waits:
                self.waited = reply.frame.at
            if (s.spoken and not reply.acted and not s.stop and s.finished == len(s.history)
                    and reply.frame.at-s.word_at > QUIET):
                since = [s.started+s.history[-1].get('end_ms', 0)/1000] if s.history else []
                since += [self.waited] if self.waited else []
                if not since or reply.frame.at-max(s.word_at, *since) > LEFT:
                    s.stop = 'quiet'
        self.conversation.answered(reply, moving=self.pace.overlapping)
        s.log('reply', reply=reply.n, commands=reply.count, error=reply.format_error)
        if reply.count:
            self.lookups.clear()
        new = reply.text.startswith('history') and reply.text not in self.lookups
        self.lookups.add(reply.text)
        self.stuck = 0 if reply.count or reply.looked or reply.waits else self.stuck+(bool(reply.text) and not new)
        if self.stuck >= STUCK and not s.stop:
            s.stop = 'blocked'
            s.log('blocked', reply=reply.n, last=reply.text[:200])

    async def read(self, reply, arriving):
        """Hand each command over as soon as its line is complete. A refused command ends the reply:
        the ones after it were meant for a screen that will not come."""
        s = self.s
        lines = Lines(reply.frame.view)
        previous, repeats = None, 0
        try:
            async for act in self.commands(reply, lines, arriving):
                repeats = repeats+1 if act == previous else 1
                previous = act
                if repeats >= (TAPS if act['action'] == 'key' else REPEATS):
                    s.refuse(reply, act, 'skipped', 'stream repetition')
                    reply.format_error = 'Repeated identical command. Reassess current pixels and execution history.'
                    return
                try:
                    if (reply.last is None and act['action'] != 'release' and not self.pace.overlapping
                            and reply.frame.n < s.effect and not await s.unchanged_window(reply, act)):
                        raise Stale('its screen did not show yet what the last input did')
                    if reply.unseen and act['action'] != 'release':
                        await self.look_first(reply, act)
                    await s.room(reply, act)
                    s.admit(reply, act)['command'] = lines.line
                except Duplicate:
                    continue  # already on its way
                except Stale as error:
                    s.refuse(reply, act, 'skipped', str(error), stale=True)
                    raise
                reply.last = act['action']
                reply.acted = True
            reply.planned = lines.notes == {'plan'} and not reply.acted and not lines.last
            reply.looked = 'screen' in lines.notes
            reply.waits = lines.line == 'wait'
            if lines.last:
                await self.end(reply, lines.last)
        except Refused as error:
            s.log('reply_ended', reply=reply.n, reason=str(error))
        except ValueError as error:
            reply.format_error = str(error)[:240]

    async def commands(self, reply, lines, arriving):
        async for text in arriving:
            if text and reply.first_text_ms is None:
                reply.first_text_ms = self.s.ms()
                if reply.tracking:
                    self.s.first_text_delays.append(reply.first_text_ms-self.s.ms(reply.frame.at))
                self.s.log('first_text', reply=reply.n)
            reply.text += text
            for act in lines.feed(text):
                yield act
        for act in lines.feed('\n'):  # the last line may come without one
            yield act

    async def look_first(self, reply, act):
        """Overlapping replies repeat a click before its result shows. So anything but a move waits for a screen
        with every result, and stands only if the inputs worked and nothing else changed. Moves only replace each other."""
        s = self.s
        if reply.ahead:
            raise Refused('observe again after overlapping movement')
        if reply.last in (None, 'release'):
            if act['action'] == 'move':
                reply.ahead = True
            else:
                while not (s.frames[-1].n > reply.frame.n and (s.frames[-1].finished >= len(s.history)
                                                                or s.only_moves(s.history[s.frames[-1].finished:]))):
                    await s.changed.wait()
                if any(r['status'] != 'ACK' for r in s.history[reply.boundary:reply.prior]):
                    raise Refused('previous input failed or the screen changed during inference')
                if s.last_major > reply.frame.n:
                    raise Stale('previous input failed or the screen changed during inference')
        if act['action'] not in ('move', 'click', 'drag', 'inspect', 'think'):
            raise Refused('wait for observed input results before non-pointer actions')

    async def end(self, reply, act):
        """done, memo and history only count once the reply is complete."""
        s = self.s
        if act['action'] == 'done':
            if reply.unseen:
                raise Refused('completion needs a post-input observation')
            if s.outdated(reply.n) or s.heard and reply.n <= s.word_after:
                raise Refused(SPOKE)
            now = len(s.history), len(s.said)
            if self.missing and now != self.objected:  # a done repeated with no input since is the model's answer to it
                s.admit(reply, act, final=False)
                s.thinking = reply.n  # nobody else acts meanwhile
                if left := await self.missing(s, self.conversation, reply, act['value']):
                    if s.outdated(reply.n):
                        raise Refused(SPOKE)
                    self.objected = now
                    self.answer = dict(done='not accepted', missing=left, next='Look at the goal again and do what is missing. Only if '
                                       'the user did not ask for it, or it is already there, send done again without any input.')
                    reply.acted = True
                    return
            s.admit(reply, act)
        else:
            if s.stop or reply.n < max(s.newest, self.newest) or self.answer is not None:
                raise Refused('newer turn already accepted')
            # A past session is a large file, and the screen is watched meanwhile.
            self.answer = await asyncio.to_thread(look_up, s.out, self.conversation.turns[:], s.goal, act)
        reply.acted = True
