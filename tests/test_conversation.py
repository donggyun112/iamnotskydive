import json
import unittest
from unittest import mock

from engine import terra
from engine.conversation import SYSTEM, Conversation, tokens
from engine.notes import look_up
from tests.fakes import frame, reply, session


class Requests(unittest.TestCase):
    def setUp(self):
        self.s = session()
        self.addCleanup(lambda: self.s.trace.close())
        self.chat = Conversation(self.s.out, self.s.goal)

    def ask(self, n, text='', limit=20_000, answer=None):
        r = reply(self.s, n, frame(self.s, n))
        messages = self.chat.ask(self.s, r, answer, limit)
        r.text = text
        self.chat.answered(r)
        return messages

    def test_only_the_first_request_asks_for_a_plan(self):
        self.assertIn('first screen of the task', self.ask(1)[-1]['content'][-1]['text'])
        self.assertNotIn('first screen of the task', self.ask(2)[-1]['content'][-1]['text'])

    def test_the_step_it_is_at_is_told_once(self):
        told = []
        self.chat.named = told.append
        for n, text in enumerate(('move1,1\n', 'click\nplan 1. Open 2048. 2. Reach 2048. 3. Check it.\n', 'screen Game open. finished 1\n',
                                  'move2,2\n', 'screen Won. finished 1-2\n', 'screen Checked. finished 1-3\n',
                                  'plan Start again\n'), 1):
            self.ask(n, text)
        self.assertEqual(told, ['Open 2048', 'Reach 2048', 'Check it', 'Start again'])

    def test_a_stale_command_comes_with_its_reason(self):
        r = reply(self.s, 1, frame(self.s, 1))
        self.s.refuse(r, dict(action='key', key='r'), 'skipped', 'the reason', stale=True)
        state = json.loads(self.ask(2)[-1]['content'][0]['text'])
        self.assertEqual(state['command_results'],
                         [dict(action='key', status='skipped', code='stale_context', reason='the reason', turn=1)])

    def test_a_late_reply_stands_behind_its_own_screen(self):
        s, chat = self.s, self.chat
        first, second = (reply(s, n, frame(s, n)) for n in (1, 2))
        chat.ask(s, first, None, 60_000)
        chat.ask(s, second, None, 60_000)
        second.text, first.text = 'press b\n', 'press a\n'
        chat.answered(second)
        chat.answered(first)
        self.assertEqual([m['content'] if m['role'] == 'assistant' else 'screen' for m in chat.events],
                         ['screen', 'press a\n', 'screen', 'press b\n'])
        third, fourth = (reply(s, n, frame(s, n)) for n in (3, 4))
        chat.ask(s, third, None, 60_000)
        chat.ask(s, fourth, None, 60_000)
        third.text = 'move1,1\n'
        chat.answered(third, moving=True)  # what was sent stays as it was, for the cache
        self.assertEqual(chat.events[-1]['content'], 'move1,1\n')

    @mock.patch('engine.conversation.difference', return_value=10**6)  # every screen is a new picture
    def test_grows_only_at_the_end_until_it_is_full(self, _):
        before = self.ask(1, 'click\n')
        shrunk = 0
        for n in range(2, 60):
            now = self.ask(n, 'click\n')
            self.assertLessEqual(sum(map(tokens, now)), 20_000)
            if now[:len(before)] != before:
                shrunk += 1
                self.assertLess(sum(map(tokens, now)), 17_000)  # half of it, or .8 where the last 30 s fit
            before = now
        self.assertIn(shrunk, range(2, 8))

    @mock.patch('engine.conversation.difference', return_value=10**6)  # every screen is a new picture
    def test_the_newest_two_screens_and_the_plan_stay(self, _):
        self.ask(1, 'click\nplan roof, then door\n')
        for n in range(2, 9):
            messages = self.ask(n, 'click\n', limit=4_000)
        self.assertEqual(messages[1]['content'], 'click\nplan roof, then door\n')
        self.assertEqual(sum(p['type'] == 'input_image' for m in messages[2:] if m['role'] == 'user' for p in m['content']), 2)

    @mock.patch('engine.conversation.difference', return_value=10**6)  # every screen is a new picture
    def test_a_line_keeps_the_place_of_an_old_screen(self, _):
        for n in range(1, 30):
            messages = self.ask(n, 'click\n')
        lines = [json.loads(m['content'][0]['text']) for m in messages if m['role'] == 'user' and len(m['content']) == 1]
        self.assertTrue(lines)
        for line in lines:
            self.assertEqual(line['screen'], f"no longer shown, history item {line['observation_turn']} shows it again")

    def test_everything_is_on_disk(self):
        self.ask(1, 'click\n')
        saved = [json.loads(line) for line in (self.s.out/'conversation.jsonl').open()]
        self.assertEqual((saved[0]['goal'], saved[1]['reply']), (self.s.goal, 'click\n'))

    def test_results_of_commands(self):
        r = reply(self.s, 1, frame(self.s, 1))
        for command, status in (('click', 'ACK'), ('drag', 'unconfirmed no'), ('release', 'superseded'), ('key Tab', 'queued')):
            row = self.s.enqueue(r, dict(action=command.split()[0]), None)
            row.update(command=command, status=status, **(dict(start_ms=5) if status[0] in 'Au' else {}))
        self.s.finished = 3
        told = json.loads(self.ask(2)[-1]['content'][0]['text'])
        self.assertEqual(told['confirmed_commands'], [dict(start_ms=5, command='click')])
        self.assertEqual(told['command_results'], [dict(command='drag', status='unconfirmed no', start_ms=5),
                                                   dict(command='release', status='superseded')])
        self.assertEqual((told['pending_at_capture'], told['pending_now']), (1, 1))

    def screens(self, messages):
        """Turns whose screen is in the request."""
        return [json.loads(m['content'][0]['text'])['observation_turn'] for m in messages
                if m['role'] == 'user' and any(p['type'] == 'input_image' for p in m['content'])]

    def test_screens_of_the_last_30_seconds_stay(self):
        """One request every 2 seconds, each with a new picture."""
        cuts, before = 0, []
        for n in range(1, 61):
            with mock.patch('engine.conversation.difference', return_value=10**6), mock.patch.object(self.s, 'ms', side_effect=lambda at=None: n*2000):
                now = self.ask(n, 'click\n', limit=30_000)
            self.assertLessEqual(sum(map(tokens, now)), 30_000)
            self.assertLessEqual(self.screens(now)[0], max(1, n-15))
            cuts += now[:len(before)] != before
            before = now
        self.assertIn(cuts, range(1, 12))

    def test_a_cut_takes_the_repeats(self):
        """Turn 2 shows the same as turn 3, and turn 4 as turn 5, answered with nothing. Turn 1 had no answer either, but
        nothing else shows its screen. Before the cut all are left alone."""
        for n, answer in enumerate(('', 'click\n', 'click\n', '', 'click\n', 'click\n'), 1):
            with mock.patch('engine.conversation.difference', return_value=0 if n in (3, 5) else 10**6):
                messages = self.ask(n, answer)
        self.assertEqual(self.screens(messages), [1, 2, 3, 4, 5, 6])
        with mock.patch('engine.conversation.difference', return_value=10**6):
            messages = self.ask(7, limit=sum(map(tokens, messages))+500)  # less than one more screen
        self.assertEqual(self.screens(messages), [1, 3, 5, 6, 7])
        self.assertEqual([len(m['content']) for m in messages if m['role'] == 'user'], [2, 1, 2, 2, 3, 3])

    def test_what_came_back_is_not_a_repeat(self):
        """Turns 1 to 3 show the same picture. Between 1 and 2 it was gone for a moment."""
        self.ask(1, 'click\n')
        self.s.last_major = 2
        self.ask(2, 'click\n')
        self.ask(3, 'click\n')
        self.assertEqual(self.chat.same, {2})

    def test_its_own_replies_stay_when_there_is_only_room_for_two_screens(self):
        for n in range(1, 41):
            messages = self.ask(n, 'press r\n' if n == 1 else f'move{n},1\n', limit=100)
        said = [m['content'] for m in messages if m['role'] == 'assistant']
        self.assertEqual((said[0], len(said), self.screens(messages)), ('press r\n', 39, [39, 40]))
        for n in range(41, 400):
            messages = self.ask(n, f'move{n},1\n', limit=100)
        self.assertLessEqual(sum(tokens(m) for m in messages if m['role'] == 'assistant'), 1600)

    def test_history_and_notes(self):
        for n in range(1, 11):
            self.ask(n, f'move{n},1\n')

        def look(action, verb, text='', **more):
            return look_up(self.s.out, self.chat.turns, self.s.goal, dict(action=action, verb=verb, text=text, **more))
        self.assertEqual([i['id'] for i in look('history', 'items')['items']], list(range(10, 0, -1)))
        self.assertEqual([i['id'] for i in look('history', 'search', 'MOVE7')['items']], [7])
        self.assertEqual(look('history', 'item', '3')['image']['type'], 'input_image')
        self.assertEqual(look('history', 'item', '99'), dict(items=[]))
        look('memo', 'write', 'red', name='roof')
        look('memo', 'append', 'blue', name='roof')
        self.assertEqual(look('memo', 'read', name='roof')['body'], 'red\nblue')
        self.assertEqual(look('memo', 'search', 'BLUE'), dict(names=['roof']))
        self.assertIn('error', look('memo', 'write', 'x'*5000, name='roof'))
        look('memo', 'append', 'blue', name='roof')  # said twice by replies that overlap
        self.assertEqual(look('memo', 'read', name='roof')['body'], 'red\nblue')
        look('memo', 'delete', name='roof')
        self.assertEqual((look('memo', 'list')['names'], look('memo', 'read', name='roof')['body']), ([], None))


class Service(unittest.IsolatedAsyncioTestCase):
    def test_only_the_first_request_thinks(self):
        first, later = terra.payload([SYSTEM], True), terra.payload([SYSTEM], False)
        self.assertEqual((first['reasoning'], 'temperature' in first), (dict(effort='high'), False))
        self.assertEqual((later['reasoning'], later['temperature']), (dict(effort='none'), .3))
        self.assertEqual([terra.payload([SYSTEM], False, m)['reasoning']['effort'] for m in ('gpt-6-luna', 'gpt-6.3-astra')], ['none', 'low'])
        self.assertFalse(later['store'])
        login = terra.codex_payload(later)
        self.assertEqual((login['instructions'], login['input'], 'temperature' in login), (SYSTEM['content'], [], False))
        plan = terra.plan_payload(later)
        self.assertEqual((plan['type'], plan['store'], plan['instructions'], 'temperature' in plan), ('response.create', False, SYSTEM['content'], False))

    def test_an_openrouter_key_is_never_sent_to_openai(self):
        with mock.patch.dict('os.environ', dict(OPENAI_API_KEY='sk-or-x'), clear=True), self.assertRaises(RuntimeError):
            terra.api_key()

    async def test_lanes(self):
        import asyncio

        class Lane:
            def __init__(self):
                self.events, self.sent = asyncio.Queue(), []

            async def send(self, data):
                self.sent.append(json.loads(data))

            async def close(self):
                self.events.put_nowait(None)

            async def __aiter__(self):
                while (event := await self.events.get()) is not None:
                    yield json.dumps(event)
        lanes = [Lane() for _ in range(terra.LANES)]

        async def opened(plan):
            return lanes
        t = terra.Terra()
        with mock.patch.object(terra, 'api_lanes', opened), mock.patch.dict('os.environ', clear=True):
            await t.open(lambda *a, **k: None)

        def says(lane, text):
            lane.events.put_nowait(dict(type='response.output_text.delta', delta=text))
            lane.events.put_nowait(dict(type='response.completed', response=dict(usage=dict(input_tokens=5))))

        async def read(n):
            return ''.join([x async for x in t.reply([SYSTEM], n)])
        one, two = asyncio.create_task(read(1)), asyncio.create_task(read(2))
        await asyncio.sleep(.01)
        says(lanes[1], 'b')
        says(lanes[0], 'a')
        self.assertEqual(await asyncio.gather(one, two), ['a', 'b'])  # each on a lane of its own
        self.assertEqual(t.idle[-1], 0)  # the one that finished last is used next

        three = t.reply([SYSTEM], 3)
        reading = asyncio.create_task(anext(three))
        await asyncio.sleep(.01)
        lanes[0].events.put_nowait(dict(type='response.output_text.delta', delta='x'))
        await reading
        await three.aclose()  # a refused command stops the reading early
        says(lanes[0], 'rest')
        await asyncio.sleep(.01)
        self.assertEqual(len(t.idle), terra.LANES)

        four = asyncio.create_task(read(4))
        await asyncio.sleep(.01)
        lanes[0].events.put_nowait(dict(type='response.failed', response=dict(error=dict(code='x'))))
        with self.assertRaises(TimeoutError):
            await four
        await t.close()


if __name__ == '__main__':
    unittest.main()
