"""Claude Code and Codex in place of Terra, without starting either."""
import asyncio
import tempfile
import unittest
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock, patch

import engine
from engine import check
from engine.agents import AGENTS, Claude, Codex
from tests.fakes import Page


def said(text):
    return dict(type='stream_event', event=dict(delta=dict(type='text_delta', text=text)))


class Scripted(Claude):
    """Answers each message with the next of its texts, a few letters at a time."""
    def __init__(self, folder, system, model=None):
        super().__init__(folder, system, model)
        self.asked, self.calls, self.events = [], [], asyncio.Queue()
        self.work = type('Work', (), dict(returncode=None))()

    async def open(self, log):
        self.log = log

    async def close(self):
        pass

    async def send(self, message):
        if message['type'] == 'control_request':
            self.calls.append('interrupt')
            return
        self.asked.append((message['message']['content'], [*self.page.done]))
        text = self.texts.pop(0)
        for k in range(0, len(text), 5):
            self.events.put_nowait(said(text[k:k+5]))
        self.events.put_nowait(dict(type='result', is_error=False))

    async def next(self):
        return await self.events.get()


class Agents(unittest.IsolatedAsyncioTestCase):
    async def work(self, *texts, verdicts=('complete',)):
        page, made = Page(), []

        class Agent(Scripted):
            def __init__(self, *args):
                super().__init__(*args)
                self.page, self.texts = page, list(texts)
                made.append(self)
                if len(made) > 1:
                    self.texts = [verdicts.pop(0)]
        AGENTS['scripted'] = Agent
        self.addCleanup(AGENTS.pop, 'scripted')
        verdicts = list(verdicts)
        with tempfile.TemporaryDirectory() as out:
            status = await asyncio.wait_for(engine.run(page, 'go', Path(out), agent='scripted'), 20)
        self.made = made
        return status, page, made[0]

    async def test_another_one_checks_whether_it_is_complete(self):
        status, page, agent = await self.work('done drafted', 'move100,200\nclick\n', 'done sent',
                                              verdicts=('missing: It was not sent.', 'complete'))
        self.assertEqual((status, len(agent.asked), len(self.made)), ('done', 3, 3))
        self.assertIn('"missing":"It was not sent."', agent.asked[1][0][0]['text'])
        (content, _), = self.made[1].asked
        self.assertIn('"goal":"go"', content[0]['text'])
        self.assertEqual((content[1]['type'], self.made[1].system), ('image', check.SYSTEM))

    async def test_it_ends_when_the_check_does_not_answer(self):
        self.assertEqual((await self.work('done it is there', verdicts=[]))[0], 'done')

    async def test_next_message_comes_after_every_command_of_the_last_reply(self):
        status, page, agent = await self.work('move100,200\nclick\ntext hello\n', 'done it is there')
        self.assertEqual(status, 'done')
        self.assertEqual(len(agent.asked), 2)
        content, before = agent.asked[1]
        self.assertIn('hello', str(before))  # typed by then
        self.assertIn('confirmed_commands', content[0]['text'])
        self.assertEqual([p['type'] for p in content], ['text', 'image', 'text'])

    async def test_a_reply_that_no_longer_counts_is_not_waited_for(self):
        """The user speaks, or a command is found stale while it is carried out, and the model goes on writing for long."""
        for end in ('said', 'cut'):
            page, words = Page(), engine.Words()

            class Slow(Scripted):
                async def send(self, message):
                    if message['type'] == 'control_request':
                        self.events.put_nowait(dict(type='result', is_error=False))
                        return await super().send(message)
                    if self.asked:
                        return await super().send(message)
                    self.asked.append((message['message']['content'], []))
                    self.events.put_nowait(said('move10,20\nmove30'))  # and then nothing for a long time

                async def open(self, log):
                    self.log = log
                    asyncio.get_running_loop().call_later(.5, lambda: words.put_nowait('stop that') if end == 'said' else setattr(session[0], 'cut', 1))

            made, session = [], []
            def make(*args):
                made.append(Slow(*args))
                made[0].page, made[0].texts = page, ['done seen']
                return made[0]
            init = engine.Session.__init__
            def remember(s, *args, **kw):
                init(s, *args, **kw)
                session.append(s)
            AGENTS['scripted'] = make
            self.addCleanup(AGENTS.pop, 'scripted', None)
            with self.subTest(end), tempfile.TemporaryDirectory() as out, patch.object(engine.Session, '__init__', remember), \
                    patch.object(engine, 'missing', AsyncMock(return_value='')):
                status = await asyncio.wait_for(engine.run(page, 'go', Path(out), words=words, agent='scripted'), 5)
                self.assertEqual((status, made[0].calls, len(made[0].asked)), ('done', ['interrupt'], 2))
                self.assertNotIn('30', str(page.done))  # half a line is not a command

    async def test_a_wrong_line_is_told_and_the_task_goes_on(self):
        status, _, agent = await self.work('I will click now.\nclick\n', 'done seen')
        self.assertEqual(status, 'done')
        self.assertIn('previous_format_error', agent.asked[1][0][0]['text'])
        self.assertEqual(agent.calls, ['interrupt'])  # its rest does not answer the next message

    async def test_rest_of_a_reply_that_is_called_off_is_not_read_as_the_next(self):
        agent = Scripted(Path('.'), '')
        agent.page, agent.texts, agent.log = Page(), ['one two three four', 'five'], lambda *a, **k: None
        ask = [dict(role='user', content=[dict(type='input_text', text='x')])]
        async with aclosing(agent.reply(ask, 1)) as first:
            await anext(first)
        self.assertEqual(''.join([t async for t in agent.reply(ask, 2)]), 'five')

    def test_errors_of_the_programs_end_the_task(self):
        with self.assertRaisesRegex(RuntimeError, 'limit'):
            Claude('.', '').read(dict(type='result', is_error=True, result='usage limit'))
        failed = dict(method='turn/completed', params=dict(turn=dict(status='failed', error=dict(message='limit'))))
        with self.assertRaisesRegex(RuntimeError, 'limit'):
            Codex('.', '').read(failed)
        self.assertEqual(Codex('.', '').read(failed, stopped=True), ('', True))

    async def test_tokens_of_each_reply_go_into_the_record(self):
        use = dict(input_tokens=4, cache_creation_input_tokens=9, cache_read_input_tokens=1101, output_tokens=3)
        last = dict(inputTokens=4018, cachedInputTokens=4001, outputTokens=5)
        tokens = dict(method='thread/tokenUsage/updated', params=dict(tokenUsage=dict(total=dict(inputTokens=8022), last=last)))
        for agent, event, want in ((Claude, dict(type='result', usage=use), dict(input=1114, cached=1101, output=3)),
                                   (Codex, tokens, dict(input=4018, cached=4001, output=5)),
                                   (Claude, dict(type='result'), None), (Codex, dict(method='turn/completed'), None)):
            program, rows = agent('.', ''), []
            program.log = lambda name, **data: rows.append((name, data))

            async def coming():
                return event
            program.next = coming
            self.assertIs(await program.heard(7), event)
            self.assertEqual(rows, [('usage', dict(reply=7, **want))] if want else [])

    async def test_names_of_the_models(self):
        agent = Claude('.', '')
        agent.send, events = AsyncMock(), [dict(type='system'), dict(type='control_response', response=dict(response=dict(
            models=[dict(value='haiku', resolvedModel='claude-haiku-5-5'), dict(value='claude-opus-5-5', resolvedModel='claude-opus-5-5')])))]
        agent.next = AsyncMock(side_effect=events)
        self.assertEqual(await agent.models(), ['haiku', 'claude-opus-5-5', 'claude-haiku-5-5'])

    async def test_claude_gets_no_tools_and_no_servers(self):
        command = await Claude('.', 'x').command()
        self.assertEqual(command[command.index('--tools')+1], '')
        self.assertIn('--strict-mcp-config', command)
        self.assertEqual(command[command.index('--setting-sources')+1], '')
        self.assertNotIn('--model', command)
        self.assertEqual((await Claude('.', 'x', 'some-model').command())[-2:], ['--model', 'some-model'])


if __name__ == '__main__':
    unittest.main()
