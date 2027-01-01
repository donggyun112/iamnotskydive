"""What each request says: the system prompt, earlier screens and replies, and the newest screen.

Everything only grows at the end, so the service can reuse what it has already read."""
import base64
import io
import json
import math
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .commands import FORMAT
from .notes import remembered
from .screen import MAJOR, data_url, difference

SYSTEM = dict(role='system', content=(Path(__file__).parent/'prompt.txt').read_text(encoding='utf-8'))
# Only where something can be drawn over the screen.
INK = (Path(__file__).parent/'ink.txt').read_text(encoding='utf-8')
VOICE = (Path(__file__).parent/'voice.txt').read_text(encoding='utf-8')  # the same place has the microphone
RECENT = 12  # ended commands a request reports
KEEP = 30    # seconds a screen stays in the requests, where their size allows it
ROOM = .8    # the share of the limit a cut leaves at the most
SAID = 1500  # tokens of the model's own replies that always stay, half a minute of a game, or it does again what it did

# Only with the first screen of a task. The thinking itself is not seen again, the line it leaves is.
PLAN_FIRST = """This is the first screen of the task. Work out how to reach the whole goal before you act.
End this reply, after its commands, with one line beginning with 'plan ': everything the finished result
has to contain, as short numbered steps in the order that avoids redoing work. Later replies see that line."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def text(value):
    return dict(type='input_text', text=value)


def picture(jpg):
    return dict(type='input_image', image_url=data_url(jpg))


def facts(s, reply, answer):
    """The state that goes with a screen."""
    frame = reply.frame
    result = dict(goal=s.goal, capture_ms=s.ms(frame.at), current_ms=s.ms(), input_delay_ms=s.input_delay(reply.tracking),
                  current_utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                  browser_capture_rtt_ms=frame.rtt_ms, task_result=answer, previous_format_error=s.format_error,
                  saved_files=s.saved[:])
    result['user_messages'] = [{k: m[k] for k in ('at_ms', 'text')} for m in s.said]
    if s.heard:
        result['voice'] = dict(heard=s.heard, silent_ms=round(1000*s.silent()), **(dict(before=s.before) if s.before else {}))
    result = {k: v for k, v in result.items() if v not in (None, [])}
    result['latest'] = dict(screen=frame.view, held_modifiers=frame.modifiers)
    rows = s.history[max(0, frame.finished-RECENT):]
    confirmed, results = [], []
    for row in rows:
        if row['status'] == 'ACK':
            confirmed.append({k: row[k] for k in ('start_ms', 'command', 'text_field_focused') if k in row})
        elif row['status'] not in ('queued', 'in flight'):
            results.append({k: row[k] for k in ('command', 'status', 'start_ms') if k in row})
    for row in [r for r in s.refused if r['told'] >= reply.n-1][-6:]:
        if row['stale']:
            results.append(dict(action=row['action'], status='skipped', code='stale_context', reason=row['reason'],
                                turn=row['reply']))
        elif row['reason'] == 'same input outstanding at capture':
            results.append(dict(action=row['action'], status='skipped', code='pending_at_capture'))
        else:
            results.append({k: row[k] for k in ('action', 'status', 'reason')})
    if confirmed:
        result['confirmed_commands'] = confirmed
    if results:
        result['command_results'] = results
    result['pending_at_capture'] = len(s.history)-frame.finished
    result['pending_now'] = sum(r['status'] in ('queued', 'in flight') for r in rows)
    withheld = [r for r in s.repeated.values() if r['reply'] >= reply.n-1][-3:]
    if withheld:
        result['withheld_inputs'] = [{k: r[k] for k in ('target', 'count', 'reason')} for r in withheld]
    return result


def instruction(s, state, closer):
    """The sentences after the newest screen."""
    said = [FORMAT, 'Use current image pixels. Click with click alone at the cursor. Use done only with visible proof of '
            'full completion. Holds persist until release or interruption.']
    if s.only_planned or s.format_error:
        said.append('Output only commands or an empty response.')
    if s.format_error:
        said.append('Last response stopped at a format error. Check already delivered inputs. '
                    'Resume with valid DSL only, no commentary.')
    if closer:
        said.append('Use the full screenshot for coordinates. Avoid repeating an unchanged selection. '
                    'Act on the current selection if correct.')
    if 'withheld_inputs' in state:
        said.append('The listed withheld inputs and every command marked stale_context were skipped. '
                    'Reassess their targets on the latest screen before deciding what to do.')
    if state['pending_at_capture'] or state['pending_now']:
        said.append('The screenshot may predate input effects. Avoid duplicating pending actions. '
                    'Wait for new evidence if needed.')
    else:
        said.append('No input is pending. Check the latest screen. If work remains and a safe next step is clear, '
                    'act on it now. If detail is unclear, use inspect. An empty reply is fine while awaiting a visible change.')
    said.append('End every command, including the last, with a real newline. Empty replies remain allowed.')
    return ' '.join(said)


@lru_cache(maxsize=256)
def picture_tokens(url):
    w, h = Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))).size
    return int(math.ceil(w/32)*math.ceil(h/32)*1.3)


def tokens(message):
    """An estimate: about 960 were charged for a 1024x660 screen with its text."""
    if isinstance(message['content'], str):
        return len(message['content'])//3+4
    return sum(picture_tokens(p['image_url']) if p['type'] == 'input_image' else len(p['text'])//3+4
               for p in message['content'])


def screens(message):
    return sum(p['type'] == 'input_image' for p in message['content']) if message['role'] == 'user' else 0


def has_plan(message):
    return message['role'] == 'assistant' and any(line.startswith('plan') for line in message['content'].splitlines())


def has_summary(message):
    return message['role'] == 'user' and 'summary' in json.loads(message['content'][0]['text'])


def has_memory(message):
    return message['role'] == 'user' and '"memory":{' in message['content'][0]['text']


def capture_ms(message):
    return json.loads(message['content'][0]['text'])['capture_ms']


def place(message, why=None):
    """What stays of an observation whose screen left the request. The hint is here, not in the system prompt:
    one more line there made every first text about 180 ms later (28 paired requests)."""
    state = json.loads(message['content'][0]['text'])
    turn = state['observation_turn']
    return dict(role='user', content=[text(encode(dict(
        observation_turn=turn, capture_ms=state['capture_ms'],
        screen=why or f'no longer shown, history item {turn} shows it again',
        **{k: state[k] for k in ('summary', 'memory') if k in state})))])


def tidy(message, same, empty):
    """An older observation without what only the newest one needs: the sentences after its screen, the screen if the
    next one shows the same, all of it if it was answered with nothing as well. An empty answer alone says nothing about
    the screen: what it showed may be needed later."""
    if message['role'] != 'user' or not screens(message):
        return message
    parts = message['content']
    turn = json.loads(parts[0]['text'])['observation_turn']
    if screens(message) == 1 and turn in same:
        return None if turn in empty and not has_summary(message) else place(message, 'the same as the next one')
    return dict(role='user', content=parts[:max(k for k, p in enumerate(parts) if p['type'] == 'input_image')+1])


def fit(events, limit, same=(), empty=()):
    """Keep one request within limit tokens. The newest two observations always stay.

    Until the limit nothing that was sent is touched: any change, even near the end, costs the cache a whole screen.
    Then one cut does everything at once: repeats leave, then screens older than KEEP, then the oldest lines and
    replies. Where even KEEP does not fit, it goes down to half, oldest first."""
    total = tokens(SYSTEM)+sum(map(tokens, events))
    if total <= limit:
        return events
    seen = [k for k, m in enumerate(events) if m['role'] == 'user']
    first = seen[-1 if screens(events[seen[-1]]) > 1 else -2:][0]  # a recalled screen takes the place of the older one
    old, new = [m for m in (tidy(m, same, empty) for m in events[:first]) if m], events[first:]
    since = capture_ms(events[seen[-1]])-KEEP*1000
    base = tokens(SYSTEM)+sum(map(tokens, new))
    fits = base+sum(tokens(m) for m in old if screens(m) and capture_ms(m) >= since) <= limit*ROOM
    goal = limit*ROOM if fits else limit//2
    total = base+sum(map(tokens, old))
    for k, m in enumerate(old):
        if screens(m) and (capture_ms(m) < since if fits else total > goal):
            old[k] = place(m)
            total += tokens(old[k])-tokens(m)
    plan = next((m for m in reversed(old) if has_plan(m)), None)  # the newest plan stays
    # So does the newest summary.
    summary = None if any(map(has_summary, new)) else next((m for m in reversed(old) if has_summary(m)), None)
    said, own = 0, set()
    for m in reversed(old):
        said += tokens(m) if m['role'] == 'assistant' else 0
        if said > SAID:
            break
        own.add(id(m) if m['role'] == 'assistant' else None)
    kept = []
    while old and total > goal and not (fits and screens(old[0])):
        m = old.pop(0)
        if id(m) in own:
            kept.append(m)
        else:
            total -= tokens(m)
    old = kept+old
    if plan and not any(m is plan for m in old):
        old.insert(0, plan)
    if summary and not any(m is summary for m in old):
        old.insert(0, place(summary))
    return old+new


class Conversation:
    def __init__(self, folder, goal, named=None, ink=False):
        self.folder = Path(folder)
        self.system = dict(SYSTEM, content='\n\n'.join((SYSTEM['content'], INK, VOICE))) if ink else SYSTEM
        self.named, self.at = named, ''  # who is told of each step the work comes to, and the last one told
        self.events = []   # what requests contain, in the order it happened
        self.unseen = []   # replies that ended since the last request
        self.turns = []    # every exchange in full, for history
        self.empty = set()  # requests answered with nothing
        self.same = set()   # requests whose screen the next one showed again, with no change of the scene between them
        self.latest = None  # the newest screen sent
        self.shown = 0      # the number of its capture
        self.summary = None  # of the turns up to `through`, see summary.py
        self.through = 0
        self.untold = False  # no request has that summary yet
        self.memory = bool(remembered(self.folder))  # from earlier tasks. What this one adds it knows
        self.save(dict(goal=goal, system=self.system['content']))

    def save(self, row):
        """One line per exchange, on disk before it returns."""
        with (self.folder/'conversation.jsonl').open('a') as f:
            f.write(encode(row)+'\n')
            f.flush()
            os.fsync(f.fileno())

    def ask(self, s, reply, answer, limit):
        """The messages of the next request."""
        answer = dict(answer) if answer else None
        recalled = answer.pop('image', None) if answer else None
        state = facts(s, reply, answer)
        said = instruction(s, state, reply.closer)
        if reply.think:
            said = 'You asked for time to reason. Work out the whole result and check it before the first command. Then send every input it takes in this one reply. '+said
        state['observation_turn'] = reply.n
        if self.untold:
            state['summary'], self.untold = dict(through_turn=self.through, text=self.summary), False
        if self.memory and not any(map(has_memory, self.events)):  # at the start, and again once that has left
            state['memory'] = remembered(self.folder)
        if self.unseen:
            state['preceding_assistant_replies_to_turns'] = self.unseen
            self.unseen = []
        jpg = reply.frame.picture()
        (self.folder/f'frame-{reply.frame.n}.jpg').write_bytes(jpg)
        content = [text(encode(state))]
        if recalled:
            content += [text('The screen of the history item in task_result:'), recalled, text('The latest screen:')]
        content += [picture(jpg), text(said)]
        if reply.n == 1 and not s.spoken:  # that one starts before the user has finished the sentence
            content.append(text(PLAN_FIRST))
        reply.request = content
        # What went away and came back looks the same, but it happened twice.
        if self.latest and s.last_major <= self.shown and difference(self.latest, jpg) < MAJOR:
            self.same.add(reply.n-1)
        self.latest, self.shown = jpg, reply.frame.n
        self.events = fit([*self.events, dict(role='user', content=content)], limit, self.same, self.empty)
        return [self.system, *self.events]

    def left(self):
        """The turns whose screens are not in the requests any more and not in the summary yet."""
        shown = [json.loads(m['content'][0]['text'])['observation_turn'] for m in self.events if screens(m)]
        return sorted((t for t in self.turns if self.through < t['number'] < min(shown, default=0)), key=lambda t: t['number'])

    def plan(self):
        """The newest plan line, however long ago it was written."""
        return next((line for t in reversed(self.turns) for line in t['reply'].splitlines() if line.startswith('plan')), None)

    def step(self):
        """The first step of the newest plan that is not finished yet, the last one when all are."""
        plans = [t for t in self.turns if has_plan(dict(role='assistant', content=t['reply']))]
        plan = max(plans, key=lambda t: t['number'], default=None)  # an earlier reply can arrive later
        if not plan:
            return ''
        line = next(line for line in plan['reply'].splitlines() if line.startswith('plan'))
        rest, steps = line[4:].lstrip(': '), []
        while mark := re.search(rf'(?:^|\s){len(steps)+1}[.)]\s+', rest):  # in order, so that no other number counts as one
            if steps:
                steps[-1] = rest[:mark.start()]
            rest = rest[mark.end():]
            steps.append(rest)
        finished = set()
        for t in self.turns:
            if t['number'] >= plan['number']:
                for numbers in re.findall(r'\bfinished ([0-9][0-9, -]*)', t['reply']):
                    for first, last in re.findall(r'([0-9]{1,3})(?:-([0-9]{1,3}))?', numbers):
                        finished.update(range(int(first), int(last or first)+1))
        left = [s for n, s in enumerate(steps, 1) if n not in finished]
        return (left or steps[-1:] or [rest])[0].strip().rstrip('.')

    def summarized(self, summary, through):
        self.summary, self.through, self.untold = summary, through, True
        self.save(dict(summary=summary, through=through))

    def answered(self, reply, moving=False):
        if reply.text:
            # Directly after its own screen, not where it arrived. Behind a newer screen it read as the answer to that one,
            # and the model went on answering one question late: 60 of 78 right, 75 in this order.
            # While things move, requests overlap all the time and every screen behind it would leave the cache: there it
            # stays where it arrived.
            later = (k for k, m in enumerate(self.events) if not moving and m['role'] == 'user'
                     and json.loads(m['content'][0]['text'])['observation_turn'] > reply.n)
            self.events.insert(next(later, len(self.events)), dict(role='assistant', content=reply.text))
            self.unseen.append(reply.n)
        else:
            self.empty.add(reply.n)
        turn = dict(number=reply.n, frame=reply.frame.n, request=reply.request, reply=reply.text)
        self.turns.append(turn)
        self.save(turn)
        if self.named and (step := self.step()) != self.at:
            self.at = step
            self.named(step)
