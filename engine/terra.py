"""Terra over connections that stay open.

Each lane is a connection of its own: overlapping replies on one connection arrived in bursts.
The lanes are OpenAI Responses WebSockets with an API key, or with the user's ChatGPT plan (login.py). TERRA_CODEX=/path/to/codex-direct
sends through that project's session.ts instead, on its ChatGPT login.
ponytail: no reconnect. A dropped lane ends the task (the service closes a connection after 60 minutes)."""
import asyncio
import json
import os
from pathlib import Path

from websockets.asyncio.client import connect

from . import login
from .pace import LANES

URL = 'wss://api.openai.com/v1/responses'
MODEL = 'gpt-6.1-terra'
AT_ONCE = (MODEL, 'gpt-6-luna', 'gpt-6-sol', 'gpt-5.6-luna')  # answer without reasoning. The others refuse that
SIDE = LANES         # the lane beside those of the work, for summaries
SILENCE = 20         # seconds without any event before a reply counts as lost
THINKING = 180       # the same while the model reasons
ENDED = ('response.completed', 'response.failed', 'response.incomplete', 'response.cancelled', 'error')


kept = None  # looks a key up in the Keychain, where the launcher for the Mac sets it


def setting(*names):
    """The first of these from the Keychain, else from the environment, else from the file DOT_ENV names."""
    saved = {}
    if os.getenv('DOT_ENV'):
        for line in Path(os.environ['DOT_ENV']).read_text().splitlines():
            name, _, value = line.partition('=')
            saved[name.strip()] = value.strip().strip('"\'')
    return next((v for find in (kept, os.environ.get, saved.get) if find for n in names if (v := find(n))), None)


def api_key():
    key = setting('OPENAI_API_KEY', 'LLM_API_KEY')
    if not key or key.startswith('sk-or-'):  # an OpenRouter key is never sent to OpenAI
        raise RuntimeError('an OpenAI key is needed in OPENAI_API_KEY, or in the file DOT_ENV names')
    return key


def payload(messages, think, model=MODEL):
    """A new task is thought through once, and later whatever the model asks time for. Every other request is answered at once."""
    body = dict(type='response.create', model=model, reasoning=dict(effort='high' if think else 'none' if model in AT_ONCE else 'low'),
                service_tier='fast', store=False, input=messages)
    return body if think else dict(body, temperature=.3)  # not accepted together with reasoning


def codex_payload(body):
    """The same request in the form the ChatGPT backend accepts."""
    system, *messages = body['input']
    return dict(model=body['model'], reasoning=body['reasoning'], service_tier='priority',
                instructions=system['content'], input=messages)


def plan_payload(body):
    """The same request in the form the API accepts with a ChatGPT plan."""
    return dict(codex_payload(body), type=body['type'], store=False)


class CodexLane:
    """One lane of codex_bridge.mjs with the parts of a WebSocket used here."""
    def __init__(self, process, number):
        self.process, self.number = process, number
        self.events = asyncio.Queue()

    async def send(self, data):
        self.process.stdin.write(f'{{"lane":{self.number},"body":{data}}}\n'.encode())
        await self.process.stdin.drain()

    async def close(self):
        if self.process.returncode is None:
            self.process.kill()
        await self.process.wait()

    async def __aiter__(self):
        while (event := await self.events.get()) is not None:
            yield event


async def codex_lanes(project):
    process = await asyncio.create_subprocess_exec(
        'node', str(Path(__file__).with_name('codex_bridge.mjs')), project,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=16_000_000)
    lanes = [CodexLane(process, i) for i in range(LANES+1)]

    async def route():
        try:
            async for line in process.stdout:
                event = json.loads(line)
                lanes[event['lane']].events.put_nowait(json.dumps(event['event']))
        finally:
            for lane in lanes:
                lane.events.put_nowait(None)
    lanes[0].route = asyncio.create_task(route())  # keep a reference while the lanes live
    return lanes


async def api_lanes(plan=False):
    headers = {'Authorization': 'Bearer '+(await asyncio.to_thread(login.token) if plan else api_key())}
    found = await asyncio.gather(*(connect(URL, additional_headers=headers, compression=None, open_timeout=12, close_timeout=.3,
                                           max_size=16_000_000) for _ in range(LANES+1)), return_exceptions=True)
    failed = [x for x in found if isinstance(x, BaseException)]
    if failed:
        for lane in found:
            if lane not in failed:
                await lane.close()
        raise failed[0]
    return found


class Terra:
    plans = True  # the first request of a task reasons

    def __init__(self, plan=False, model=None):
        self.plan, self.model = plan, model or MODEL  # the user's ChatGPT plan pays

    async def open(self, log):
        self.log = log
        project = None if self.plan else os.getenv('TERRA_CODEX')
        self.lanes = await (codex_lanes(project) if project else api_lanes(self.plan))
        self.form = plan_payload if self.plan else codex_payload if project else dict
        self.replies = {}  # lane: number and events of the reply under way
        self.idle = list(reversed(range(LANES)))  # the last one is used next: the lane that finished most recently
        self.freed = asyncio.Event()
        self.readers = [asyncio.create_task(self.read(i, lane)) for i, lane in enumerate(self.lanes)]

    async def read(self, i, lane):
        try:
            async for data in lane:
                event = json.loads(data)
                if i not in self.replies:
                    if event['type'] == 'error':
                        self.log('service_error', code=event.get('error', {}).get('code'))
                        break
                    continue
                number, events = self.replies[i]
                events.put_nowait(event)
                if event['type'] in ENDED:  # here, because the reader of the reply may have stopped earlier
                    usage = (event.get('response') or {}).get('usage') or {}
                    self.log('usage', reply=number, lane=i, kind=event['type'], input=usage.get('input_tokens'),
                             cached=(usage.get('input_tokens_details') or {}).get('cached_tokens'),
                             output=usage.get('output_tokens'))
                    del self.replies[i]
                    if i != SIDE:
                        self.idle.insert(len(self.idle) if event['type'] == 'response.completed' else 0, i)
                    self.freed.set()
        finally:
            if i in self.replies:
                self.replies[i][1].put_nowait(None)

    async def reply(self, messages, number, side=False, think=False):
        """Yields the text as it arrives. Ends only when the reply is complete."""
        while SIDE in self.replies if side else not self.idle:
            self.freed.clear()
            await asyncio.wait_for(self.freed.wait(), SILENCE)
        i = SIDE if side else self.idle.pop()
        if self.readers[i].done() or i in self.replies:
            raise RuntimeError('connection closed')
        events = asyncio.Queue()
        self.replies[i] = number, events
        think = think or self.plans and number == 1
        body = payload(messages, think, self.model)
        data = json.dumps(self.form(body), ensure_ascii=False, separators=(',', ':'))
        await self.lanes[i].send(data)
        self.log('sent', reply=number, lane=i, messages=len(messages), bytes=len(data.encode()))
        while True:
            event = await asyncio.wait_for(events.get(), THINKING if think else SILENCE)
            if event is None:
                raise RuntimeError('connection closed')
            if event['type'] == 'response.output_text.delta':
                yield event['delta']
            elif event['type'] == 'response.completed':
                return
            elif event['type'] in ENDED:
                error = event.get('error') or (event.get('response') or {}).get('error') or {}
                self.log('service_error', reply=number, kind=event['type'], code=error.get('code'))
                raise TimeoutError('the service did not complete the reply')

    async def close(self):
        await asyncio.gather(*(lane.close() for lane in self.lanes))  # the service takes 2 s to answer each
        await asyncio.gather(*self.readers, return_exceptions=True)

