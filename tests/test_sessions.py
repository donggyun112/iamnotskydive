"""Earlier sessions, what the user adds during one, and the summary of a long one."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import engine
from engine.commands import Lines
from engine.conversation import Conversation, tokens
from engine.notes import look_up
from engine.session import Session
from engine.summary import summarize
from tests.fakes import Page, Terra, frame, jpg, reply, session


def ask(line):
    lines = Lines((100, 100))
    list(lines.feed(line+'\n'))
    return lines.last


def state(messages):
    return json.loads(messages[-1]['content'][0]['text'])


class Model(Terra):
    """The summaries come from `summary`, everything else from the script."""
    summary = 'The roof is red.'

    async def open(self, log):
        self.sides = []

    async def close(self):
        pass

    async def reply(self, messages, number, side=False, think=False):
        if side:
            self.sides.append(messages)
            if not self.summary:
                raise RuntimeError
            yield self.summary
            return
        async for line in super().reply(messages, number):
            yield line


class Earlier(unittest.TestCase):
    def setUp(self):
        self.runs = Path(tempfile.mkdtemp())
        for day, goal, end in ((1, 'Play a video', 'done'), (2, 'Open the calculator', None), (3, 'Now', None)):
            s = Session(Page(), goal, self.folder(day))
            chat = Conversation(s.out, goal)
            for n, said in ((1, 'move5,5\nclick\n'), (2, 'history windows\n'), (3, 'done it plays\n')):
                r = reply(s, n, frame(s, n))
                chat.ask(s, r, None, 20_000)
                r.text = said
                chat.answered(r)
            chat.save(dict(said='louder', at_ms=5))
            chat.summarized('It plays.', 2)
            if end:
                s.log('done', evidence='it plays')
                s.log('end', status=end)
            s.trace.close()
        (self.runs/'mac-20260104-000000').mkdir()       # later than this session
        (self.runs/'pong-20260101-000000').mkdir()      # of another kind

    def folder(self, day):
        out = self.runs/f'mac-2026010{day}-101500'
        out.mkdir(exist_ok=True)
        return out

    def look(self, line):
        return look_up(self.folder(3), [], 'Now', ask(line))

    def test_the_sessions_before_this_one(self):
        self.assertEqual(self.look('history windows')['sessions'], [
            dict(session='session2', started='2026-01-02 10:15', goal='Open the calculator', status='broken off'),
            dict(session='session1', started='2026-01-01 10:15', goal='Play a video', status='done', result='it plays')])

    def test_what_was_done_in_one(self):
        found = self.look('history items session1 window0')
        self.assertEqual([(i['id'], i['output']) for i in found['items']], [
            ('session1/window0/item000003', 'done it plays\n'), ('session1/window0/item000001', 'move5,5\nclick\n')])
        self.assertEqual((found['user_messages'], found['summary']), (['louder'], 'It plays.'))

    def test_one_item_with_its_screen(self):
        for ref in ('session1/window0/item000001', 'session1/window0/item000001 text', 'session1 1'):
            found = self.look('history item '+ref)
            self.assertEqual((found['items'][0]['goal'], found['image']['type']), ('Play a video', 'input_image'))

    def test_only_sessions_can_be_named(self):
        for session in (3, 4, 99):
            self.assertEqual(self.look(f'history items session{session}'), dict(error='no such session'))
        for line in ('history items ../x', 'history item session1/../2', 'history item', 'history items session1/window0/item1', 'history items 5'):
            with self.assertRaises(ValueError):
                ask(line)


class Added(unittest.IsolatedAsyncioTestCase):
    async def run_with(self, model, words, page=None):
        out = Path(tempfile.mkdtemp())
        with mock.patch('engine.Terra', return_value=model):
            status = await asyncio.wait_for(engine.run(page or Page(), 'Play', out, words=words), 6)
        return status, out

    async def test_it_reaches_the_task_and_an_older_done_does_not_count(self):
        words = asyncio.Queue()

        def finish(_):
            words.put_nowait('and make it louder')
            return 'done it plays\n'

        class Slow(Model):
            async def reply(self, messages, number, side=False, think=False):
                async for line in super().reply(messages, number, side):
                    await asyncio.sleep(.2 if number == 1 else 0)
                    yield line
        model = Slow(finish, 'click\n', 'done it is loud\n')
        status, out = await self.run_with(model, words)
        self.assertEqual((status, len(model.asked)), ('done', 3))
        self.assertNotIn('user_messages', state(model.asked[0][1]))
        for _, messages in model.asked[1:]:
            self.assertEqual([m['text'] for m in state(messages)['user_messages']], ['and make it louder'])
        self.assertIn('and make it louder', (out/'conversation.jsonl').read_text())

    async def test_it_does_not_wait_for_the_reply_under_way(self):
        words = asyncio.Queue()
        model = Model('', 'done loud\n', think=1.5)
        asyncio.get_running_loop().call_later(.3, words.put_nowait, 'louder')
        await self.run_with(model, words)
        self.assertLess(model.asked[1][0]-model.asked[0][0], .8)

    async def test_what_comes_after_the_end_is_left_for_the_next_session(self):
        words = asyncio.Queue()
        s = session()
        s.stop = 'done'
        words.put_nowait('next')
        await asyncio.wait_for(engine.hear(s, None, words), 1)
        self.assertEqual((words.get_nowait(), s.said), ('next', []))
        s.trace.close()

    async def test_the_field_reaches_the_work_through_stdin(self):
        code = ("import asyncio,launch_mac\nasync def f():\n q=asyncio.Queue(); t=asyncio.create_task(launch_mac.listen(q))\n"
                " print(await q.get(), await q.get())\nasyncio.run(f())")
        process = await asyncio.create_subprocess_exec(sys.executable, '-c', code, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        out, _ = await asyncio.wait_for(process.communicate('더 크게\n\n빨리\n'.encode()), 20)
        self.assertEqual(out.decode().strip(), '더 크게 빨리')


class Summary(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = session()
        self.addCleanup(lambda: self.s.trace.close())
        self.chat = Conversation(self.s.out, self.s.goal)
        patch = mock.patch('engine.conversation.difference', return_value=10**6)
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, *numbers, limit=6_000):
        for n in numbers:
            r = reply(self.s, n, frame(self.s, n, picture=jpg(n)))
            messages = self.chat.ask(self.s, r, None, limit)
            r.text = f'move{n},1\n'
            self.chat.answered(r)
        return messages

    def summaries(self, messages):
        return [t['summary'] for t in (json.loads(m['content'][0]['text']) for m in messages if m['role'] == 'user') if 'summary' in t]

    async def once(self, model):
        await model.open(None)
        try:
            await asyncio.wait_for(summarize(self.s, self.chat, model, every=.02), .5)
        except TimeoutError:
            pass

    async def test_what_left_is_summed_up_once_and_stays(self):
        self.ask(*range(1, 12))
        gone = [t['number'] for t in self.chat.left()]
        self.assertTrue(gone)
        model = Model()
        await self.once(model)
        self.assertEqual(len(model.sides), 1)
        parts = model.sides[0][1]['content']
        self.assertLessEqual(sum(p['type'] == 'input_image' for p in parts), 7)
        self.assertEqual([json.loads(p['text'])['turn'] for p in parts[1:] if p['type'] == 'input_text' and p['text'].startswith('{')], gone)
        self.assertEqual(self.chat.left(), [])
        for n in range(12, 60):
            messages = self.ask(n)
            self.assertEqual(self.summaries(messages), [dict(through_turn=gone[-1], text='The roof is red.')])
            self.assertLessEqual(sum(map(tokens, messages)), 6_800)

    async def test_a_newer_one_replaces_it(self):
        self.ask(*range(1, 12))
        self.chat.summarized('old', 5)
        self.ask(*range(12, 24))
        self.chat.summarized('new', 15)
        self.assertEqual(self.summaries(self.ask(*range(24, 40)))[-1]['text'], 'new')

    async def test_a_short_task_has_none_and_a_failure_does_not_matter(self):
        self.ask(1, 2)
        model = Model()
        await self.once(model)
        self.assertEqual(model.sides, [])
        self.ask(*range(3, 12))
        model.summary = None
        await self.once(model)
        self.assertGreater(len(model.sides), 1)
        self.assertIsNone(self.chat.summary)


if __name__ == '__main__':
    unittest.main()
