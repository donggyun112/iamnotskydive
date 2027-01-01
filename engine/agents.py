"""Claude Code or Codex, running without a window of its own, in place of Terra.

One conversation for the whole task. It gets a screen, writes command lines, and the next message is what came of them with
the new screen. What it remembers is its own business. It has no tools: no shell, no files, no web, and none of the user's servers."""
import asyncio
import json
import os
import signal
import tempfile
import time
from contextlib import aclosing, suppress

from .pace import RECHECK, SETTLE
from .requests import Requests
from .session import Refused

SILENCE = 180  # seconds without any sign of life before a reply counts as lost
ALONE = """

This is one conversation. Each message is the state and the screen after everything in your last reply was carried out.
What you write goes straight to the executor: only the lines described above, no other word, no Markdown, no questions outside them.
Where an empty reply is asked for, write the single line wait. You have no tools."""
OFF = ('shell_tool', 'unified_exec', 'apps', 'plugins', 'hooks', 'memories', 'multi_agent', 'browser_use', 'in_app_browser', 'computer_use',
       'image_generation', 'view_image', 'tool_suggest', 'sleep_tool', 'goals')


class Turns(Requests):
    """One request after the other. The next one goes out when all commands of the last reply have ended, and at once when
    the rest of a reply no longer counts."""
    async def run(self):
        s = self.s
        while not s.stop:
            await s.queue.join()
            if s.stop:
                break
            if s.detail:
                s.detail_next = True
                while s.detail_next and not s.stop:
                    await s.fresh(time.monotonic())
            frame = await s.fresh(time.monotonic()+(0 if not s.history or s.again or len(s.said) > self.told else SETTLE))
            before = len(s.history)
            asked = self.ask(frame)
            s.log('request', reply=s.asked, frame=frame.n)
            await self.one(*asked)
            until = time.monotonic()+RECHECK
            while (len(s.history) == before and time.monotonic() < until and s.last_major <= frame.n
                   and not (s.stop or s.detail or s.again or s.unheard or self.answer or s.format_error or len(s.said) > self.told)):
                await asyncio.sleep(.05)
        return s.stop

    async def commands(self, reply, lines, arriving):
        async for act in super().commands(reply, lines, self.while_it_counts(reply, arriving)):
            yield act

    async def while_it_counts(self, reply, arriving):
        """The executor or the user may end a reply long before its last word, or even its first."""
        s = self.s
        while True:
            step = asyncio.ensure_future(anext(arriving, None))
            try:
                while not step.done():
                    await asyncio.wait([step], timeout=.05)
                    if s.cut == reply.n or s.outdated(reply.n) and not (s.dragging() or s.held_keys):
                        raise Refused('the rest of this reply no longer counts')
            finally:
                if not step.done():
                    step.cancel()  # calls the reply off
                    await asyncio.gather(step, return_exceptions=True)
            if (text := step.result()) is None:
                return
            yield text


class Agent:
    """What the engine needs of a model. A subclass knows how one of the two programs is started and spoken to."""
    plans = True  # they reason when they want to

    def __init__(self, folder, system, model=None):
        self.folder, self.system, self.model = folder, system+ALONE, model  # without one, what the program uses by itself
        self.work = None

    async def open(self, log):
        self.log = log
        self.work = await asyncio.create_subprocess_exec(*await self.command(), cwd=self.folder, stdin=asyncio.subprocess.PIPE,
                                                         stdout=asyncio.subprocess.PIPE, limit=2**26, start_new_session=True)
        await self.begin()

    async def begin(self):
        pass

    async def send(self, message):
        self.work.stdin.write(json.dumps(message, ensure_ascii=False).encode()+b'\n')
        await self.work.stdin.drain()

    async def next(self):
        while True:
            line = await asyncio.wait_for(self.work.stdout.readline(), SILENCE)
            if not line:
                raise RuntimeError(f'{type(self).__name__} has ended')
            with suppress(ValueError):  # something that is not for us
                if isinstance(event := json.loads(line), dict):
                    return event

    async def reply(self, messages, number, side=False, think=False):
        """Yields the text as it arrives. When the reader stops earlier, the rest is called off, or it would answer the next message."""
        if side:
            async with aclosing(self.aside(messages)) as arriving:
                async for text in arriving:
                    yield text
            return
        parts = [('text', p['text']) if p['type'] == 'input_text' else ('image', p['image_url']) for p in messages[-1]['content']]
        await self.ask(parts)
        self.log('sent', reply=number)
        over = False
        try:
            while True:
                text, over = self.read(await self.heard(number))
                if text:
                    yield text
                if over:
                    return
        finally:
            if not over and self.work.returncode is None:
                with suppress(TimeoutError, RuntimeError):
                    await self.interrupt()
                    async with asyncio.timeout(20):
                        while not self.read(await self.heard(number), stopped=True)[1]:
                            pass

    async def heard(self, number):
        """The next event. What it says about tokens goes into the record, in the words terra.py has for it."""
        event = await self.next()
        if use := self.used(event):
            self.log('usage', reply=number, **use)
        return event

    async def aside(self, messages):
        """The answer to something that is not part of its conversation, from another one of its kind."""
        other = type(self)(self.folder, '', self.model)
        other.system = messages[0]['content']
        try:
            await other.open(self.log)
            async for text in other.reply(messages, 0):
                yield text
        finally:
            await other.close()

    async def close(self):
        if self.work and self.work.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(self.work.pid, signal.SIGTERM)
            try:
                await asyncio.wait_for(self.work.wait(), 3)
            except TimeoutError:
                os.killpg(self.work.pid, signal.SIGKILL)


class Claude(Agent):
    async def command(self):
        return ['claude', '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--include-partial-messages', '--verbose',
                '--system-prompt', self.system, '--effort', 'low', '--tools', '', '--strict-mcp-config', '--setting-sources', '',
                '--disable-slash-commands', '--no-session-persistence', *(['--model', self.model] if self.model else [])]

    async def ask(self, parts):
        content = [dict(type='text', text=value) if kind == 'text' else
                   dict(type='image', source=dict(type='base64', media_type='image/jpeg', data=value.split(',', 1)[1])) for kind, value in parts]
        await self.send(dict(type='user', message=dict(role='user', content=content)))

    async def models(self):
        await self.send(dict(type='control_request', request_id='models', request=dict(subtype='initialize')))
        while (event := await self.next()).get('type') != 'control_response':
            pass
        found = event['response']['response']['models']
        return list(dict.fromkeys(m[k] for k in ('value', 'resolvedModel') for m in found if m.get(k)))

    async def interrupt(self):
        await self.send(dict(type='control_request', request_id=f'stop-{time.monotonic_ns()}', request=dict(subtype='interrupt')))

    def used(self, event):
        if event.get('type') == 'result' and (use := event.get('usage')):
            cached, written = use.get('cache_read_input_tokens') or 0, use.get('cache_creation_input_tokens') or 0
            return dict(input=(use.get('input_tokens') or 0)+cached+written, cached=cached, output=use.get('output_tokens'))

    def read(self, event, stopped=False):
        """The new text of an event, and whether the reply has ended with it."""
        if event.get('type') == 'result':
            if event.get('is_error') and not stopped:
                raise RuntimeError(f'Claude Code: {str(event.get("result") or event.get("subtype"))[:300]}')
            return '', True
        delta = (event.get('event') or {}).get('delta') or {}
        return delta.get('text', '') if delta.get('type') == 'text_delta' else '', False


class Codex(Agent):
    async def command(self):
        off = [x for f in OFF for x in ('--disable', f)]
        listing = await asyncio.create_subprocess_exec('codex', 'mcp', *off, 'list', '--json', stdin=asyncio.subprocess.DEVNULL,
                                                       stdout=asyncio.subprocess.PIPE)
        servers = [x['name'] for x in json.loads((await listing.communicate())[0])]
        return ['codex', 'app-server', *off, *(x for name in servers for x in ('-c', f'mcp_servers.{name}.enabled=false')),
                '-c', 'agents.enabled=false', '-c', 'web_search="disabled"', '-c', 'project_doc_max_bytes=0']

    async def begin(self):
        await self.call('initialize', clientInfo=dict(name='iamnotskydive', version='0'))
        await self.send(dict(method='initialized'))
        thread = await self.call('thread/start', baseInstructions=self.system, cwd=str(self.folder), sandbox='read-only',
                                 approvalPolicy='never', ephemeral=True, model=self.model)
        self.thread = thread['thread']['id']

    async def next(self):
        """Nobody is there to answer what it asks, and it would wait for that."""
        while 'id' in (event := await super().next()) and 'method' in event:
            await self.send(dict(id=event['id'], error=dict(code=-32601, message='not available')))
        return event

    async def call(self, method, **params):
        await self.send(dict(id=method, method=method, params=params))
        while True:
            event = await self.next()
            if event.get('id') == method and 'method' not in event:
                if 'error' in event:
                    raise RuntimeError(f'Codex: {event["error"].get("message")}'[:300])
                return event['result']

    async def ask(self, parts):
        turn = await self.call('turn/start', threadId=self.thread, effort='low',
                               input=[dict(type='text', text=value) if kind == 'text' else dict(type='image', url=value) for kind, value in parts])
        self.turn = turn['turn']['id']

    async def models(self):
        return [m['model'] for m in (await self.call('model/list'))['data']]

    async def interrupt(self):
        await self.send(dict(id='stop', method='turn/interrupt', params=dict(threadId=self.thread, turnId=self.turn)))

    def used(self, event):
        if event.get('method') == 'thread/tokenUsage/updated':
            use = event['params']['tokenUsage']['last']  # of this request, `total` is of the whole conversation
            return dict(input=use.get('inputTokens'), cached=use.get('cachedInputTokens'), output=use.get('outputTokens'))

    def read(self, event, stopped=False):
        params = event.get('params') or {}
        if event.get('method') == 'turn/completed':
            turn = params['turn']
            if turn['status'] == 'failed' and not stopped:
                raise RuntimeError(f'Codex: {(turn.get("error") or {}).get("message")}'[:300])
            return '', True
        return params['delta'] if event.get('method') == 'item/agentMessage/delta' else '', False


AGENTS = dict(claude=Claude, codex=Codex)


async def models(agent):
    """The names it takes. A wrong one is only refused about 20 s after the first request."""
    with tempfile.TemporaryDirectory() as folder:
        program = AGENTS[agent](folder, '')
        try:
            await program.open(lambda *args, **data: None)
            return await program.models()
        finally:
            await program.close()
