"""Earlier sessions, what the user adds during one, and the summary of a long one."""
import asyncio
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import engine
from engine.commands import Lines
from engine.conversation import Conversation, tokens
from engine.notes import forget, lines, look_up, remembered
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

    def test_a_later_task_is_told_what_was_noted(self):
        def told(day, count=1, limit=20_000):
            s = session()
            s.out = self.folder(day)
            chat, states = Conversation(s.out, 'Now'), []
            for n in range(1, count+1):
                r = reply(s, n, frame(s, n))
                messages = chat.ask(s, r, None, limit)
                states.append(json.loads(messages[-1]['content'][0]['text']).get('memory'))
                r.text = f'move{n},1\n'
                chat.answered(r)
                if n == 2:
                    look_up(s.out, [], 'Now', ask('memo append memory Speaks Korean.'))
            s.trace.close()
            return states
        self.assertEqual(told(3), [None])
        self.look('memo write memory Likes the "window" seat.')
        self.look('memo write trains Line 2 is faster.')
        noted = dict(text='Likes the "window" seat.', other_notes=['trains'])
        self.assertEqual(told(4, 6), [noted, None, None, None, None, None])  # once, so that the cache holds
        noted['text'] += '\nSpeaks Korean.'
        self.assertEqual(told(5), [noted])
        again = [m for m in told(5, 60, 3000) if m]
        self.assertGreater(len(again), 1)  # and again once it has left a long task
        self.assertEqual(again[-1], noted)
        self.assertEqual(oct((self.runs/'memory-mac.sqlite3').stat().st_mode)[-3:], '600')
        self.assertIsNone(remembered(self.runs/'pong-20260105-000000'))  # another kind

    def test_the_user_can_remove_a_line(self):
        path = self.runs/'memory-mac.sqlite3'
        self.assertEqual(lines(path), [])
        self.look('memo write apps The wiki needs Chrome.')
        self.look('memo write memory Likes aisle seats.')
        self.look('memo append memory Speaks Korean.')
        found = lines(path)
        self.assertEqual(found, [('memory', 'Likes aisle seats.'), ('memory', 'Speaks Korean.'), ('apps', 'The wiki needs Chrome.')])
        forget(path, [found[0]])
        self.assertEqual(lines(path), found[1:])
        self.look('memo append memory Lives in Seoul.')  # after the window had read them
        forget(path, found[1:])
        self.assertEqual(lines(path), [('memory', 'Lives in Seoul.')])
        self.assertEqual(self.look('memo list')['names'], ['memory'])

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

    def test_a_search_finds_what_an_earlier_session_said_and_what_was_spoken(self):
        (self.folder(2)/'conversation.jsonl').unlink()
        s = Session(Page(), 'x', self.folder(2))
        chat = Conversation(s.out, engine.SPOKEN)
        r = reply(s, 7, frame(s))
        chat.ask(s, r, None, 10**6)
        r.text = 'text1 white 24 5,5:Fine\n'*20+'text1 white 24 5,9:The first page is too full\n'
        chat.answered(r)
        chat.save(dict(said='read it and tell me what you think', at_ms=5))
        s.trace.close()
        found = self.look('history search too FULL')
        self.assertEqual([(i['id'], i['goal']) for i in found['items']], [('session2/window0/item000007', 'read it and tell me what you think')])
        self.assertIn('too full', found['items'][0]['output'])
        self.assertEqual(self.look('history item '+found['items'][0]['id'])['items'][0]['output'], r.text)
        self.assertEqual([w['goal'] for w in self.look('history windows')['sessions']], ['read it and tell me what you think', 'Play a video'])
        self.assertEqual([w['session'] for w in self.look('history search what you think')['sessions']], ['session2'])
        self.assertEqual(self.look('history search nowhere'), dict(items=[]))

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
        code = ("import asyncio,launch_mac,types\nasync def f():\n q=launch_mac.engine.Words(); had=[]\n"
                " t=asyncio.create_task(launch_mac.listen(q, types.SimpleNamespace(field=had.append)))\n"
                " print(await q.get(), await q.get(), repr(await q.get()), q.listening, type(await q.get()).__name__, had)\nasyncio.run(f())")
        process = await asyncio.create_subprocess_exec(sys.executable, '-c', code, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        out, _ = await asyncio.wait_for(process.communicate(
            '{"said": "더 크게"}\n{"field": true}\n{"said": "빨리"}\n{"listening": true}\n{"heard": "메모"}\n'.encode()), 20)
        self.assertEqual(out.decode().strip(), "더 크게 빨리 '' True Heard [True]")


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
            self.assertLessEqual(sum(map(tokens, messages[1:])), 2_895)  # without the system prompt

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


class Speech(unittest.IsolatedAsyncioTestCase):
    async def talk(self, model, *pieces, words=None):
        """Pieces are what the microphone has heard so far, each with the seconds before it."""
        words, out = words or engine.Words(), Path(tempfile.mkdtemp())
        at = 0
        for wait, heard in pieces:
            at += wait
            asyncio.get_running_loop().call_later(at, words.put_nowait, engine.Heard(heard))
        with mock.patch('engine.Terra', return_value=model):
            return await asyncio.wait_for(engine.run(Page(), None, out, words=words), 8), words

    async def test_new_words_are_asked_about_at_once_and_an_older_done_does_not_count(self):
        def answer(messages):
            heard = state(messages).get('voice', {}).get('heard', '')
            return 'done calendar\n' if 'calendar' in heard else 'done memo\n' if heard else ''
        model = Model(*[answer]*9, think=.4)
        status, words = await self.talk(model, (0, 'open the memo'), (.25, 'open the memo no the calendar'))
        self.assertEqual(status, 'done')
        voices = [state(m)['voice'] for _, m in model.asked if 'voice' in state(m)]
        self.assertEqual(voices[-1]['heard'], 'open the memo no the calendar')
        self.assertNotIn('before', voices[-1])
        self.assertEqual((words.done, words.rest(words.done)), (words.heard, ''))
        self.assertNotIn('first screen of the task', json.dumps(model.asked[0][1][1:]))
        self.assertFalse(model.plans)

    async def test_talk_that_asks_for_nothing_ends_quietly_and_is_kept_for_what_follows(self):
        model = Model(*['']*30)
        with mock.patch('engine.requests.QUIET', .3), mock.patch('engine.pace.RECHECK', .2):
            status, words = await self.talk(model, (0, 'that file'))
        self.assertEqual((status, words.done, words.heard), ('quiet', '', 'that file'))
        self.assertLess(len(model.asked), 8)
        self.assertFalse(words.news('That file.'))
        self.assertTrue(words.news('that file open it'))
        self.assertEqual(words.rest('that file open it'), 'that file open it')

    async def test_what_was_answered_is_not_asked_again_when_the_task_ends_without_done(self):
        model = Model(*[lambda m: 'click\n' if state(m).get('voice') and not state(m).get('confirmed_commands') else '']*40)
        began = time.monotonic()
        with mock.patch('engine.requests.QUIET', .1), mock.patch('engine.requests.LEFT', 1), mock.patch('engine.pace.RECHECK', .2):
            model.think = .5  # the answer itself takes a while
            status, words = await self.talk(model, (0, 'tell me what you think'))
        self.assertEqual((status, words.done), ('quiet', 'tell me what you think'))
        self.assertGreater(time.monotonic()-began, 1.5)  # counted from the click
        self.assertEqual(words.rest('tell me what you think. clear the screen'), 'clear the screen')

    async def test_a_reply_that_waits_keeps_the_task_open(self):
        for left, end in ((9, 'done'), (.3, 'quiet')):  # an empty reply in between does not end it, a long row of them does
            replies = ['wait\n']*3+['']*2+(['wait\n']*25+['done it appeared\n'] if left == 9 else ['']*30)
            model = Model(*replies)
            with (mock.patch('engine.requests.QUIET', .05), mock.patch('engine.requests.LEFT', left), mock.patch('engine.pace.RECHECK', .05)):
                status, words = await self.talk(model, (0, 'when it appears open it'))
            self.assertEqual(status, end)

    async def test_a_new_piece_keeps_what_was_decided_and_ends_a_wait(self):
        s = session()
        frame(s)
        s.asked = 1
        for action in ('wait', 'click'):
            s.history.append(dict(action=action, status='queued', reply=1))
        spoke = s.spoke
        s.listen('blue', '')
        self.assertTrue(spoke.is_set())
        self.assertEqual([r['status'] for r in s.history], ['queued', 'queued'])
        self.assertFalse(s.outdated(1))
        s.unheard = False
        s.listen('Blue.', '')  # only the full stop is new
        self.assertFalse(s.unheard)
        s.trace.close()

    def test_only_what_was_said_since_the_last_task(self):
        async def rest(done, heard):
            words = engine.Words()
            words.done = done
            return words.rest(heard)
        for done, heard, new in (('메모 열어줘', '메모 열어줘. 아니 달력', '아니 달력'), ('이름 바꿔줘', '이름 바꿔 줘.', ''),
                                 ('메모 열', '메모 열고 우유', '열고 우유'), ('메모 열러', '메모 열어 줘', '열어 줘'), ('', '메모', '메모'),
                                 ('open the memo', 'Open the memo', '')):
            self.assertEqual(asyncio.run(rest(done, heard)), new)

    def test_the_starter_waits_for_words_and_ends_when_the_microphone_is_off(self):
        import launch_mac

        async def go():
            words = engine.Words()
            words.listening = True
            words.put_nowait(engine.Heard('메모'))
            self.assertIsNone(await launch_mac.request(words))
            self.assertEqual(words.get_nowait(), '메모')  # left for the session
            words.put_nowait('typed')
            self.assertEqual(await launch_mac.request(words), 'typed')
            waiting = asyncio.create_task(launch_mac.request(words))
            await asyncio.sleep(0)
            words.listening = False
            words.put_nowait('')
            self.assertEqual(await waiting, '')
        asyncio.run(go())


if __name__ == '__main__':
    unittest.main()
