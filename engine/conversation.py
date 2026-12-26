"""What each request says: the system prompt, earlier screens and replies, and the newest screen.

Everything only grows at the end, so the service can reuse what it has already read."""
import base64
import io
import json
import math
import os
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from PIL import Image

from .commands import FORMAT
from .screen import data_url

SYSTEM = dict(role='system', content=(Path(__file__).parent/'prompt.txt').read_text(encoding='utf-8'))
RECENT = 12  # ended commands a request reports

# Only with the first screen of a task. The thinking itself is not seen again, the line it leaves is.
PLAN_FIRST = """This is the first screen of the task. Work out how to reach the whole goal before you act.
End this reply, after its commands, with one line beginning with 'plan ': everything the finished result
has to contain, and the steps in the order that avoids redoing work. Later replies see that line."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def text(value):
    return dict(type='input_text', text=value)


def picture(jpg):
    return dict(type='input_image', image_url=data_url(jpg))


def facts(s, reply, answer):
    """The state that goes with a screen."""
    frame = reply.frame
    result = dict(goal=s.goal, capture_ms=s.ms(frame.at), current_ms=s.ms(), input_delay_ms=s.input_delay(),
                  current_utc=datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
                  browser_capture_rtt_ms=frame.rtt_ms, task_result=answer, previous_format_error=s.format_error,
                  saved_files=s.saved[:])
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
            results.append(dict(action=row['action'], status='skipped', code='stale_context', turn=row['reply']))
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


def place(message):
    """What stays of an observation whose screen left the request. The hint is here, not in the system prompt:
    one more line there made every first text about 180 ms later (28 paired requests)."""
    state = json.loads(message['content'][0]['text'])
    turn = state['observation_turn']
    return dict(role='user', content=[text(encode(dict(
        observation_turn=turn, capture_ms=state['capture_ms'],
        screen=f'no longer shown, history item {turn} shows it again')))])


def fit(events, limit):
    """Keep one request within limit tokens. The newest two observations always stay.

    Over the limit it comes down to half at once: in between only the end grows, so the beginning stays cached.
    Oldest first, screens leave a line in their place. If that is not enough, the oldest lines and replies leave too."""
    total = tokens(SYSTEM)+sum(map(tokens, events))
    if total <= limit:
        return events
    seen = [k for k, m in enumerate(events) if m['role'] == 'user']
    first = seen[-1 if screens(events[seen[-1]]) > 1 else -2:][0]  # a recalled screen takes the place of the older one
    old, new = events[:first], events[first:]
    for k, m in enumerate(old):
        if total <= limit//2:
            break
        if screens(m):
            old[k] = place(m)
            total += tokens(old[k])-tokens(m)
    plan = next((m for m in reversed(old) if has_plan(m)), None)  # the newest plan stays
    while old and total > limit//2:
        total -= tokens(old.pop(0))
    if plan and not any(m is plan for m in old):
        old.insert(0, plan)
    return old+new


class Conversation:
    def __init__(self, folder, goal):
        self.folder = Path(folder)
        self.events = []   # what requests contain, in the order it happened
        self.unseen = []   # replies that ended since the last request
        self.turns = []    # every exchange in full, for history
        self.save(dict(goal=goal, system=SYSTEM['content']))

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
        state['observation_turn'] = reply.n
        if self.unseen:
            state['preceding_assistant_replies_to_turns'] = self.unseen
            self.unseen = []
        jpg = reply.frame.picture()
        (self.folder/f'frame-{reply.frame.n}.jpg').write_bytes(jpg)
        content = [text(encode(state))]
        if recalled:
            content += [text('The screen of the history item in task_result:'), recalled, text('The latest screen:')]
        content += [picture(jpg), text(said)]
        if reply.n == 1:
            content.append(text(PLAN_FIRST))
        reply.request = content
        self.events = fit([*self.events, dict(role='user', content=content)], limit)
        return [SYSTEM, *self.events]

    def answered(self, reply):
        if reply.text:
            self.events.append(dict(role='assistant', content=reply.text))
            self.unseen.append(reply.n)
        turn = dict(number=reply.n, frame=reply.frame.n, request=reply.request, reply=reply.text)
        self.turns.append(turn)
        self.save(turn)
