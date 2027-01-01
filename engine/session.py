"""One task on one page: watches the screen, admits commands and carries them out in order.

Watching, deciding and carrying out run side by side. None of them waits for the others."""
import asyncio
import base64
import contextlib
import json
import math
import re
import time
from collections import deque
from functools import partial
from pathlib import Path
from statistics import median
from types import SimpleNamespace

from playwright.async_api import Error as PlaywrightError

from .commands import MODIFIERS, playwright_key
from .screen import LINE, OTHER, Changes, Frame, altered, decode, difference, jumped, touched

STEP = 64        # pixels between two pointer positions while a button is down
STEP_S = .004    # seconds between them
REPEAT_AFTER_S, REPEAT_S = .25, .04  # a key that stays down starts to repeat after this long, and then this often
MOST_WAITING = 4  # gestures that may wait for the executor. A longer reply is read on once there is room.
SEEN = .5     # seconds a click or key waits at the most for a capture that could show the input before it
EFFECT = 1.5  # seconds after a click or key in which a change of the scene is its effect. In a quiz the next question came .7 to 1.2 s
#             later, with an empty screen before it, and replies about the empty one gave the last answer again
ALIVE = ('queued', 'in flight', 'ACK')
QUIET = ('move', 'sleep', 'wait', 'ink')  # these change nothing in an app
BEFORE = 1.5, 1, .5  # seconds before the capture the model saw. What changed in each of these steps changes all the time
SPOKE = 'the user has said something since'
SPOKEN = 'Do what the user says. voice in the state holds it.'  # the goal while it is still being said
HEARD = 1000  # characters of what the microphone heard that a request holds
BEFORE_THAT = 300  # and of what was dealt with earlier

TEXT_FIELD = """()=>{
  let e=document.activeElement;
  for(;;){
    if(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;
    else if(e&&/^I?FRAME$/.test(e.nodeName)){
      if(!e.contentDocument)return null;  // another origin, cannot tell
      e=e.contentDocument.activeElement;
    }else break;
  }
  if(!e)return false;
  if(e.isContentEditable||e.ownerDocument.designMode==='on')return true;
  if(e.nodeName==='INPUT')return !/^(button|checkbox|color|file|image|radio|range|reset|submit)$/.test(e.type)&&!e.readOnly;
  return e.nodeName==='TEXTAREA'&&!e.readOnly;
}"""


class Refused(ValueError):
    """This command was not carried out. The model is told why and looks again."""


class Stale(Refused):
    """Decided on a screen or a plan that is no longer the current one."""


class Duplicate(Refused):
    """The same input is already on its way. Only this line is dropped, the reply is read on."""


def letters(text):
    return [c for c in text.casefold() if c.isalnum()]


class Session:
    def __init__(self, page, goal, out, spoken=False):
        self.page, self.goal, self.out = page, goal, Path(out)
        self.spoken = spoken      # the goal is what the user is saying right now
        self.started = time.monotonic()
        self.trace = (self.out/'trace.jsonl').open('w')
        self.size = (page.viewport_size['width'], page.viewport_size['height'])
        # screen
        self.changes = Changes()
        self.frames = deque(maxlen=90)
        self.changed = asyncio.Event()
        self.last_major = 0       # newest frame in which the scene changed
        self.effect = 0  # the newest capture in which the scene changed through a click or key of ours
        self.replaced = 0  # when another screen was captured last
        self.cut = 0       # the newest reply that this ended
        self.sent_back = None  # where the newest click was not carried out because something else was there
        self.closing = False
        self.detail = False       # the model asked for a closer look
        self.think = False        # and for time to reason about it
        self.thinking = None      # the turn whose reply is reasoning
        self.detail_next = False  # the next capture is the closer look
        self.looked = 0           # the newest request that carried one
        # input
        self.cursor = tuple(v//2 for v in self.size)
        self.track = []           # pointer positions, for the viewer
        self.held_buttons = set()
        self.held_keys = []
        self.repeating = None  # the task that repeats the key held last
        self.unseen = None     # the last click or shortcut, until a key follows: the capture before it, what shows its effect and when it ended
        self.card = None       # the color behind the text written over the screen
        self.history = []         # every admitted command, see enqueue
        self.finished = 0         # how many of them have ended
        self.ended = asyncio.Event()
        self.queue = asyncio.Queue()
        self.saved = []           # downloaded files
        # decisions
        self.stop = None
        self.said = []            # what the user added while the task ran
        self.heard = self.before = ''  # what the microphone heard, and what of it was dealt with earlier
        self.unheard = False      # no request has the newest of it yet
        self.word_at, self.word_after = self.started, 0  # when the last word came, and the newest request then
        self.spoke = asyncio.Event()  # ends a pause under way
        self.owner = None         # the reply whose commands are being admitted
        self.asked = 0            # newest request
        self.newest = 0           # newest reply that had a command admitted
        self.refused = []         # commands that were not admitted
        self.again = False        # one of them was stale, and no request since says so
        self.repeated = {}        # since the last admitted one: the newest refusal of each command and how many
        self.format_error = None  # what stopped the newest reply
        self.only_planned = False  # the newest reply was a plan without a command
        self.samples = deque(maxlen=20)  # first command of each reply. Replaced moves never start and do not count.
        self.first_text_delays = deque(maxlen=15)  # overlapping requests, including those with no input

    def ms(self, at=None):
        return round(((time.monotonic() if at is None else at)-self.started)*1000)

    def hear(self, text):
        """What was decided before the user said this no longer counts. A drag under way still ends where it was going."""
        self.said.append(dict(at_ms=self.ms(), text=text, after=self.asked))  # requests up to that one do not have it
        self.log('said', length=len(text))
        self.thinking = None  # nobody waits for the reasoning about the old request
        dropped, held = {}, bool(self.held_buttons or self.held_keys)
        for row in self.history[self.finished:]:
            if row['status'] == 'queued' and row['action'] not in ('move', 'release') and not held:
                row['status'] = 'superseded'
                dropped.setdefault(row['reply'], row)
            elif row['status'] == 'in flight' and row['action'] == 'click':
                held = bool(self.held_keys)  # it has the button down only for a moment
            elif row['status'] in ALIVE and row['action'] in ('drag', 'hold', 'release'):
                held = row['action'] != 'release'
        for number, row in dropped.items():
            self.refuse(SimpleNamespace(n=number), row, 'skipped', SPOKE+', so the rest of the commands were not carried out', stale=True)
        self.spoke.set()
        self.spoke = asyncio.Event()

    def listen(self, heard, before):
        """Speech arrives piece by piece. What was decided before a piece stays, the model sees the rest and changes it itself."""
        heard, self.before = heard[-HEARD:], before[-BEFORE_THAT:]
        new = letters(heard) != letters(self.heard)  # a full stop is often put there later
        self.heard = heard
        if not new:
            return
        self.unheard, self.word_at, self.word_after = True, time.monotonic(), self.asked
        self.log('heard', length=len(heard))
        if self.finished < len(self.history) and self.history[self.finished]['action'] == 'wait':  # perhaps for this answer
            self.spoke.set()
            self.spoke = asyncio.Event()

    def silent(self):
        return time.monotonic()-self.word_at

    def outdated(self, number):
        """Whether that request went out before the newest thing the user said."""
        return bool(self.said) and number <= self.said[-1]['after']

    def log(self, event, **data):
        if not self.trace.closed:
            print(json.dumps(dict(t=self.ms(), event=event, **data), ensure_ascii=False), file=self.trace, flush=True)

    # Watching

    def inputs(self):
        running = self.finished < len(self.history) and self.history[self.finished]['status'] == 'in flight'
        return dict(cursor=self.cursor, pressed=bool(self.held_buttons), running=running, finished=self.finished)

    async def observe(self):
        n = 0
        while not self.closing:
            n += 1
            at, start = time.monotonic(), self.inputs()
            modifiers = [k for k in self.held_keys if k in MODIFIERS]
            closer = self.detail_next and self.finished == len(self.history)
            jpg = await self.page.screenshot(type='jpeg', quality=78, timeout=4000)
            rtt = round((time.monotonic()-at)*1000, 3)
            full = None
            if closer:
                self.detail_next = False
                try:
                    full = await asyncio.wait_for(self.closer_look(), 4)
                except (PlaywrightError, TimeoutError, ValueError) as error:
                    self.log('detail_failed', frame=n, reason=str(error)[:200])
            pixels, major = await asyncio.to_thread(self.changes.compare, jpg, start, self.inputs())
            if self.changes.replaced:
                self.replaced = self.ms(at)
            if major:
                self.last_major = n
                if self.shows_effect(start['finished'], at, pixels):
                    self.effect = n
            self.frames.append(Frame(n=n, at=at, jpg=jpg, size=self.size, cursor=start['cursor'],
                                     finished=start['finished'], modifiers=modifiers, rtt_ms=rtt, pixels=pixels, full=full))
            self.log('frame', n=n, pixels=pixels)
            self.changed.set()
            self.changed = asyncio.Event()
            await asyncio.sleep(.025)

    def shows_effect(self, finished, at, pixels):
        """Whether a change of the scene in a capture is what the last click or key did. It stands out from what changes
        all the time anyway. A cancelled one did nothing."""
        row = next((r for r in reversed(self.history[:finished]) if r['action'] not in QUIET and r['status'] != 'superseded'), {})
        usual = median([f.pixels for f in list(self.frames)[-8:]] or [0])
        return 'end_ms' in row and self.ms(at)-row['end_ms'] <= EFFECT*1000 and pixels > 2*usual

    async def closer_look(self):
        if hasattr(self.page, 'closer_look'):
            return await self.page.closer_look()
        cdp = await self.page.context.new_cdp_session(self.page)
        try:
            view = (await cdp.send('Page.getLayoutMetrics'))['cssVisualViewport']
            clip = dict(x=view['pageX'], y=view['pageY'], width=self.size[0], height=self.size[1], scale=1)
            data = await cdp.send('Page.captureScreenshot', dict(format='jpeg', quality=95, clip=clip, captureBeyondViewport=False))
        finally:
            await cdp.detach()
        jpg = base64.b64decode(data['data'])
        if decode(jpg).shape[1::-1] != self.size:
            raise ValueError('unexpected size')
        return jpg

    async def fresh(self, after):
        while not self.frames or self.frames[-1].at < after:
            await self.changed.wait()
        return self.frames[-1]

    # Admitting

    def refuse(self, reply, act, status, reason, stale=False):
        row = dict(reply=reply.n, action=act['action'], status=status, reason=reason, stale=stale,
                   told=max(reply.n, self.asked))  # a slower reply may end after another request was already sent
        self.refused.append(row)
        self.again = self.again or stale
        self.log('refused', **row)
        if status == 'withheld':
            key = json.dumps(act, sort_keys=True)
            count = self.repeated[key]['count']+1 if key in self.repeated else 1
            self.repeated.pop(key, None)  # newest last
            self.repeated[key] = dict(target=act, count=count, reason=reason, reply=reply.n)
        elif status != 'skipped':
            self.repeated.clear()

    def only_moves(self, rows):
        """Without a hold, moves do not depend on each other: only the newest target matters."""
        return self.only(('move',), rows)

    def dragging(self):
        """Whether a button is down once everything admitted has run. A click under way has it down only for a moment."""
        held = bool(self.held_buttons)
        for row in self.history[self.finished:]:
            if row['status'] != 'superseded' and row['action'] in ('click', 'drag', 'release'):
                held = row['action'] == 'drag'
        return held

    def only(self, actions, rows):
        return (not self.dragging() and not self.held_keys
                and all(r['action'] in actions and r['status'] in (*ALIVE, 'superseded') for r in rows))

    def newer_move(self, reply, act):
        """Whether this move, or done, was decided on a newer screen than everything admitted since its request, all moves.
        A move also stands after a late click or key press of a reply that has ended: it runs after it and undoes nothing."""
        since = self.history[reply.prior:]
        if (act['action'] not in ('move', 'done') or reply.count or not since
                or not self.only(('move', 'click', 'key') if act['action'] == 'move' and self.owner is None else ('move',),
                                 self.history[reply.boundary:])):
            return False
        for i, row in enumerate(since, reply.prior):
            if row['follows'] or row['reply'] >= reply.n or row['frame'] >= reply.frame.n:
                return False
            if i > reply.prior and self.history[i-1]['status'] not in ('ACK', 'superseded') and not row['needs_previous']:
                return False
        return True

    def full(self, reply, act):
        waiting = sum(r['action'] in ('click', 'drag', 'key', 'text', 'scroll', 'hold') and r['status'] != 'superseded'
                      for r in self.history[self.finished:])
        return waiting >= MOST_WAITING and act['action'] != 'release'

    async def room(self, reply, act):
        while not self.stop and self.owner == reply.n and self.full(reply, act):
            await self.ended.wait()

    def admit(self, reply, act, final=True):
        """Queue one command of a reply, or raise Refused. A done that is not final only finds out whether it would count."""
        newer = self.newer_move(reply, act)
        if self.owner not in (None, reply.n) and not (newer and self.owner < reply.n):
            raise Refused('another response is streaming an input sequence')
        if self.full(reply, act):
            raise Refused('observe queued gestures before extending this sequence')
        if self.stop:
            raise Refused('the task has ended')
        if self.outdated(reply.n) and act['action'] != 'release' and not (self.dragging() or self.held_keys):
            raise Stale(SPOKE)
        if self.thinking and reply.n < self.thinking and act['action'] != 'release':
            raise Stale('you asked for time to reason, and the reply to that is under way')
        if self.cut == reply.n and act['action'] != 'release':
            raise Refused('the screen it was meant for is gone')
        if reply.n < self.newest or not newer and len(self.history) != reply.prior+reply.count:
            raise Stale('a newer proposal or execution has changed the plan')
        self.newest = reply.n
        self.detail = self.think = False
        self.format_error = None
        prior = len(self.history) if newer and act['action'] == 'move' else reply.prior
        if act['action'] in ('inspect', 'think'):
            if reply.n < self.looked:
                if act['action'] == 'think':  # what follows it in the reply was not worked out
                    raise Stale('you asked for time to reason before')
                self.refuse(reply, act, 'skipped', 'same input outstanding at capture')
                raise Duplicate('same input outstanding at capture')
            self.detail, self.think = True, act['action'] == 'think'
            reason = 'Requested closer view of the full screen.'
            self.refuse(reply, act, 'inspection', reason)
            raise Refused(reason)
        target = self.target(act)
        try:
            self.check(reply, act, target, prior)
        except Duplicate as error:
            self.refuse(reply, act, 'skipped', str(error))
            raise
        except Refused as error:
            self.refuse(reply, act, 'withheld', str(error), stale=isinstance(error, Stale))
            raise
        if not final:
            return None
        self.repeated.clear()
        reply.count += 1
        if act['action'] == 'done':
            self.stop = 'done'
            self.log('done', reply=reply.n, evidence=act['value'])
            return None
        row = self.enqueue(reply, act, target)
        if newer:
            previous = self.history[-2]
            # A lone move that has not started gives way to its replacement.
            if previous['action'] == 'move' and previous['status'] == 'queued' and previous['step'] == self.finished+1 and not previous['needs_previous']:
                previous['status'] = 'superseded'
            elif previous['status'] not in ('ACK', 'superseded'):  # a cancelled one did nothing, and would cancel all that follow
                row['needs_previous'] = True
        self.owner = reply.n
        return row

    def target(self, act):
        """Where on the page a move or click lands."""
        if act['action'] == 'move':
            return tuple(min(s-1, round(act[k]*s/v)) for k, s, v in zip('xy', self.size, act['size']))
        if act['action'] == 'click':
            waiting = [r for r in self.history[self.finished:] if r['action'] == 'move' and r['status'] in ('queued', 'in flight')]
            return waiting[-1]['target'] if waiting else tuple(round(v) for v in self.cursor)
        return None

    def window_bounds(self, window, point):
        if window and window == self.page.input_window(point):
            left, top, right, bottom = window[1]
            if point is None or left <= point[0] < right and top <= point[1] < bottom:
                return window[1]

    async def unchanged_window(self, reply, act):
        """A change in another Mac window need not invalidate this one."""
        if not reply.window or self.replaced > self.ms(reply.frame.at):
            return False
        if act['action'] in ('move', 'click'):
            point = self.target(act)
        elif act['action'] in ('key', 'text', 'hold'):
            point = None
        else:
            return False
        bounds = self.window_bounds(reply.window, point)
        if not bounds:
            return False
        latest = self.frames[-1]
        changed = await asyncio.to_thread(difference, reply.frame.jpg, latest.jpg, bounds)
        return changed <= OTHER and latest.n >= self.effect

    def on_page(self, ink, size):
        """The same drawing in pixels of the page."""
        across, down = (s/v for s, v in zip(self.size, size))
        sizes = dict(size=round(ink['size']*across)) if 'size' in ink else {}
        points = dict(points=[(min(self.size[0]-1, round(x*across)), min(self.size[1]-1, round(y*down))) for x, y in ink['points']]
                      ) if 'points' in ink else {}
        return {**ink, **sizes, **points}

    def last_target(self, end):
        """The last command before `end` that places the cursor, and where."""
        for i in range(end-1, -1, -1):
            if self.history[i]['target'] and self.history[i]['status'] in ALIVE:
                return i, self.history[i]['target']
        return -1, None

    def check(self, reply, act, target, prior):
        op = act['action']
        pending = [r for r in self.history[reply.boundary:prior] if r['status'] != 'superseded']
        if op == 'done':
            if pending:
                raise Refused('completion needs newer evidence')
        elif op == 'move':
            i, where = self.last_target(len(self.history))
            if reply.boundary <= i < prior and where == target:
                raise Duplicate('same input outstanding at capture')
        elif op == 'drag':
            for i in range(reply.boundary, prior):
                row = self.history[i]
                if (row['action'] == 'drag' and row['value'] == act['button'] and row['status'] in ALIVE
                        and self.last_target(i)[1] == self.last_target(len(self.history))[1]):
                    raise Duplicate('same input outstanding at capture')
        elif op == 'click':
            if any(r['action'] == 'click' and r['target'] == target for r in pending):
                raise Duplicate('same input outstanding at capture')
            if self.dragging():
                raise Refused('Button held. To end the drag, send release before moving to a new target or clicking.')
        elif op in ('key', 'text', 'scroll', 'ink'):
            if any(r['action'] == op and r['value'] == act['value'] and r['status'] in ALIVE for r in pending):
                raise Duplicate('same input outstanding at capture')

    def enqueue(self, reply, act, target):
        row = dict(step=len(self.history)+1, action=act['action'], value=act.get('value', act.get('button')), target=target,
                   status='queued', reply=reply.n, frame=reply.frame.n, admitted_ms=self.ms(),
                   follows=reply.count > 1,   # depends on the command before it in the same reply
                   needs_previous=False)      # replaces a move that has to have worked
        if row['action'] in ('click', 'drag'):
            earlier = (next((f for f in reversed(self.frames) if f.at <= reply.frame.at-t), None) for t in BEFORE)
            row['seen'] = reply.frame, [f for f in earlier if f], reply.window
        if 'ink' in act:
            row['ink'] = self.on_page(act['ink'], act['size'])
        self.history.append(row)
        if reply.count == 1:
            self.samples.append((row, self.ms(reply.frame.at), reply.first_text_ms))
        self.queue.put_nowait(row)
        self.log('ready', reply=reply.n, step=row['step'], action=row['action'], value=row['value'], target=target)
        return row

    def input_delay(self, tracking=False):
        """Estimate capture to first input. Keep scheduling and ordinary work on the short median."""
        started = [(row['start_ms'], at, text) for row, at, text in self.samples if 'start_ms' in row]
        if len(started) < 3:
            return None
        delays = [start-at for start, at, _ in started]
        if tracking and len(self.first_text_delays) >= 3:
            # During motion many replies only observe. They measure the first part of the delay too.
            tail = [start-text for start, _, text in started if text is not None]
            if len(tail) >= 3:
                estimate = median(self.first_text_delays) + median(tail[-15:])
                return round((median(delays[-15:])+estimate)/2)
        return round(median(delays[-5:]))

    # Carrying out

    async def execute(self):
        while True:
            row = await self.queue.get()
            previous = self.history[row['step']-2]['status'] if row['step'] > 1 else 'ACK'
            if (previous != 'ACK' and row['follows'] and row['action'] != 'release'
                    or previous not in ('ACK', 'superseded') and row['needs_previous']):  # a cancelled one did nothing
                row['status'] = 'superseded'
            try:
                # All waiting comes first. Meanwhile the user may call the command off, or another screen may come.
                await self.unless_cancelled(row, self.see_first(row))
                if row['status'] != 'superseded' and (await self.elsewhere(row) or self.outlived(row)):  # that takes a moment too
                    row['status'] = 'superseded'
                if row['status'] != 'superseded':
                    row.update(status='in flight', start_ms=self.ms())
                    await self.send(row)
                    row['status'] = 'ACK'
            except Exception as error:
                row['status'] = 'unconfirmed '+(str(error).splitlines() or [''])[0][:90]
            row.pop('seen', None)
            row['end_ms'] = self.ms()
            self.finished = row['step']
            self.ended.set()
            self.ended = asyncio.Event()
            self.log('receipt', step=row['step'], status=row['status'], start_ms=row.get('start_ms'))
            self.queue.task_done()

    async def unless_cancelled(self, row, work):
        """Ends a wait as soon as the user calls the command off, so that the next one can start."""
        work = asyncio.ensure_future(work)
        try:
            while row['status'] != 'superseded' and not work.done():
                spoke = asyncio.ensure_future(self.spoke.wait())
                await asyncio.wait({work, spoke}, return_when=asyncio.FIRST_COMPLETED)
                spoke.cancel()
        finally:
            if not work.done():
                work.cancel()
            await asyncio.gather(work, return_exceptions=True)
        if not work.cancelled():
            work.result()

    async def see_first(self, row):
        """What has to be on a capture before this command is sent.

        A click or drag right after a click or key of the same reply waits for a capture taken after that one, or it would
        be sent before anybody could see a dialog that opened. Not the second half of a double click.
        A shortcut waits for a capture taken after what came before it, so that a late letter does not pass for its effect. So
        does a click where the pointer takes a while to arrive anyway: a button may light up under it. In a browser that would
        be one more request about a screen without the click, and there the page gets the click before the key in any case."""
        if row['action'] in ('key', 'hold', 'text'):
            await self.taken_in()
        last = self.history[row['step']-2] if row['step'] > 1 else {}
        ended = last.get('end_ms') if self.shortcut(row) else None
        if row['action'] in ('click', 'drag') and hasattr(self.page, 'arrive'):
            await self.page.arrive()
            if row['action'] == 'click' and last.get('action') == 'move':
                ended = last['end_ms']
        if row['action'] in ('click', 'drag') and row['follows']:
            before = next((r for r in reversed(self.history[:row['step']-1]) if r['action'] not in QUIET), {})
            if (before.get('reply') == row['reply'] and before['action'] in ('click', 'key', 'text') and before['status'] == 'ACK'
                    and before['target'] != row['target']):
                ended = max(ended or 0, before['end_ms'])
        if ended is not None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.fresh(self.started+(ended+1)/1000), SEEN)

    def shortcut(self, row):
        return row['action'] == 'key' and ('+' in row['value'][:-1] or bool({'Meta', 'Control'} & set(self.held_keys)))

    async def taken_in(self):
        """A key right after a click waits until the place of the click looks different: a sudoku that had not selected the
        cell yet put the digit into the one selected before. After a shortcut it waits until anything does: a letter that
        came before everything was selected was replaced by the next one. Not all of them show, so not for long."""
        if self.unseen:
            before, shows, ended = self.unseen
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout_at(ended+SEEN):
                    while True:
                        frame, changed = await self.fresh(ended), self.changed  # the next one may come during the comparison
                        if await asyncio.to_thread(shows, before, frame):
                            break
                        await changed.wait()
        self.unseen = None  # not when it was called off: the next key has to wait as well

    def outlived(self, row):
        """Whether the screen became another one since the first command of the same reply was queued, so that this one would
        hit whatever is there now. Moves press nothing, and a release always runs."""
        if row['action'] in ('move', 'sleep', 'wait', 'release'):
            return False
        first = next((r for r in self.history if r['reply'] == row['reply'] and r['action'] != 'ink'), row)  # that covers a lot itself
        if self.replaced <= first['admitted_ms']:
            return False
        self.cut_off(row, 'a large part of the screen changed while the commands of this reply ran, so the rest of them were not carried out')
        return True

    async def elsewhere(self, row):
        """Whether a click or drag would hit something else than what the model saw there. Not when an input of ours came
        between, which may have changed it on purpose, and not twice at one place: then the model has looked again."""
        if 'seen' not in row:
            return False
        seen, before, window = row['seen']
        since = self.history[seen.finished:row['step']-1]
        if any(r['action'] not in ('move', 'sleep', 'wait') and r['status'] != 'superseded' for r in since):
            return False
        spot, last, self.sent_back = tuple(self.cursor), self.sent_back, None
        if last and math.dist(spot, last) <= LINE:
            return False
        # A button may light up under the pointer, so look at the captures from before it came there.
        came = next((r['start_ms'] for r in reversed(since) if r['action'] == 'move' and 'start_ms' in r), self.ms())
        after = [f for f in self.frames if f.n > seen.n and self.ms(f.at) <= came]
        bounds = self.window_bounds(window, spot)
        span = slice(bounds[0], bounds[2]) if bounds else slice(None)
        if not await asyncio.to_thread(jumped, before, seen, after, round(spot[1]), span):
            return False
        self.sent_back = spot
        self.cut_off(row, 'what is at this place changed after the screen you saw, so this and the rest of the reply were not carried out')
        return True

    def cut_off(self, row, reason):
        """The rest of this reply no longer counts. The model is told once."""
        if self.cut != row['reply']:
            self.cut = row['reply']
            self.refuse(SimpleNamespace(n=row['reply']), row, 'skipped', reason, stale=True)

    def point(self, kind):
        self.track.append(dict(kind=kind, x=round(self.cursor[0]), y=round(self.cursor[1]), t=self.ms()))

    async def send(self, row):
        op, value, mouse, keyboard = row['action'], row['value'], self.page.mouse, self.page.keyboard
        if op in ('key', 'hold') and value.lower() in ('c', 'v', 'x') and {'Meta', 'Control'} & set(self.held_keys):
            raise ValueError("the clipboard is the user's own")
        if op in ('key', 'hold', 'text'):
            await self.stop_repeating()  # as on a keyboard, where only the last key repeats
        if op == 'move':
            await self.move(row['target'])
        elif op == 'click':
            if self.held_buttons:
                raise ValueError('button already held')
            if row['target'] != tuple(round(v) for v in self.cursor):
                raise ValueError('pointer changed before click')
            before = self.frames[-1] if self.frames else None
            try:
                await self.press('left')
            finally:
                await self.lift('left')
            self.unseen = before and (before, partial(touched, spot=self.cursor), time.monotonic())
        elif op == 'drag':
            if value not in self.held_buttons:
                await self.press(value)
        elif op == 'release':
            await self.release()
        elif op == 'hold':
            if value not in self.held_keys:
                await keyboard.down(value)
                self.held_keys.append(value)
                if value not in MODIFIERS:
                    self.repeating = asyncio.create_task(self.repeat(value))
        elif op == 'key':
            key = playwright_key(value)
            if any(k in self.held_keys for k in key.split('+')):
                raise ValueError('release overlapping held key before press')
            before = self.frames[-1] if self.frames and self.shortcut(row) else None
            window = self.page.input_window() if before and hasattr(self.page, 'input_window') else None  # not the clock above it
            await (keyboard.type if len(key) == 1 and not self.held_keys else keyboard.press)(key)  # type keeps capitals
            self.unseen = before and (before, partial(altered, bounds=window and window[1]), time.monotonic())
        elif op == 'text':
            if await self.text_field_focused() is False:
                row['text_field_focused'] = False  # told to the model, still typed
            # Real key presses, for pages that listen for keys. With a key held they would be shortcuts.
            await (keyboard.insert_text if self.held_keys else keyboard.type)(value)
        elif op == 'scroll':
            await mouse.wheel(value[1], value[0])
        elif op == 'sleep':
            await self.pause(value/1000)
        elif op == 'wait':
            await self.pause(self.started+value/1000-time.monotonic())

        elif op == 'ink':
            await self.draw(row['ink'])

    async def draw(self, ink):
        if not getattr(self.page, 'ink', None):
            raise ValueError('nothing can be drawn over this screen')
        if ink['tool'] == 'bg':
            self.card = ink['color']
            return
        if ink['tool'] == 'text':
            r, g, b, _ = self.card or (1, 1, 1, 1)
            ink = dict(ink, at=ink['points'][0], card=self.card,
                       color=ink['color'] or ([0, 0, 0, 1] if .3*r+.59*g+.11*b > .6 else [1, 1, 1, 1]))
        await self.page.ink(ink)

    async def pause(self, seconds):
        """Over at once when the user says something."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.spoke.wait(), max(0, seconds))

    async def move(self, target):
        # Without a button down only the destination matters. A drag passes through the points between.
        steps = max(1, math.ceil(math.dist(self.cursor, target)/STEP)) if self.held_buttons else 1
        for left in range(steps, 0, -1):
            position = tuple(a+(b-a)/left for a, b in zip(self.cursor, target))
            await self.page.mouse.move(*position)
            self.cursor = position
            self.point('mousemove')
            if left > 1:
                await asyncio.sleep(STEP_S)

    async def press(self, button):
        await self.page.mouse.down(button=button)
        self.held_buttons.add(button)
        self.point('mousedown')

    async def lift(self, button):
        await self.page.mouse.up(button=button)
        self.held_buttons.discard(button)
        self.point('mouseup')

    async def repeat(self, key):
        """A key that stays down repeats, as on a keyboard."""
        await asyncio.sleep(REPEAT_AFTER_S)
        while True:
            await self.page.keyboard.down(key)
            await asyncio.sleep(REPEAT_S)

    async def stop_repeating(self):
        """Over before anything else is sent, so that no repeat comes after the key went up."""
        if self.repeating:
            self.repeating.cancel()
            await asyncio.gather(self.repeating, return_exceptions=True)
            self.repeating = None

    async def release(self):
        """Let go of everything this session holds, even if one of them fails."""
        await self.stop_repeating()
        errors = []
        for button in sorted(self.held_buttons):
            try:
                await self.lift(button)
            except Exception as error:
                errors.append(error)
        for key in reversed(self.held_keys[:]):
            try:
                await self.page.keyboard.up(key)
                self.held_keys.remove(key)
            except Exception as error:
                errors.append(error)
        if errors:
            raise errors[0]

    async def text_field_focused(self):
        """True or False, or None when it cannot be told."""
        try:
            return await self.page.evaluate(TEXT_FIELD)
        except PlaywrightError:
            return None

    async def download(self, item):
        suffix = re.sub(r'[^.\w]', '', Path(item.suggested_filename).suffix)[:10]
        name = f'download-{len(self.saved)+1}{suffix}'
        await item.save_as(self.out/name)
        self.saved.append(name)
        self.log('saved', file=name)
