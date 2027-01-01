import asyncio
import itertools
import json
import time
import unittest
from unittest import mock

from engine.requests import LANES, Reply
from tests.fakes import Page, Terra, frame, jpg, play, reply, requests, session, trace


def state(messages):
    """The facts of the newest screen in a request."""
    return json.loads(messages[-1]['content'][0]['text'])


async def answer(r, one, *texts):
    async def arriving():
        for text in texts:
            yield text
    await r.read(one, arriving())


class Moving(Page):
    x = 0

    async def screenshot(self, **_):
        await asyncio.sleep(.005)
        self.x = (self.x+40) % 1200
        return jpg(self.x)

    async def closer_look(self):
        return jpg(self.x)


class Replies(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = session()
        self.r = requests(self.s)
        self.addCleanup(lambda: self.s.trace.close())
        frame(self.s)

    async def test_tracking_uses_first_text_even_when_no_input_follows(self):
        s, r = self.s, self.r
        for n in range(1, 4):
            one = reply(s, n, frame(s, n, at=s.started+n))
            one.first_text_ms = n*1000+900
            s.owner = None
            s.admit(one, dict(action='sleep', value=n))['start_ms'] = n*1000+1000
        for n in range(4, 7):
            self.assertEqual(s.input_delay(tracking=True), 1000)
            one = reply(s, n, frame(s, n, at=s.started+n))
            one.tracking = True
            with mock.patch.object(s, 'ms', side_effect=lambda at=None: n*1000+500 if at is None else round((at-s.started)*1000)):
                await answer(r, one, '', 'screen ', 'moving\n')
        self.assertEqual(s.input_delay(), 1000)
        self.assertEqual(len(s.first_text_delays), 3)
        r.pace.tracking = True
        r.pace.speeds.append((time.monotonic(), 2))
        _, messages, _ = r.ask(frame(s, 7))
        self.assertEqual(state(messages)['input_delay_ms'], 800)
        self.assertEqual(r.pace.delay_ms, 1000)
        r.pace.tracking = False
        _, messages, _ = r.ask(frame(s, 8))
        self.assertEqual(state(messages)['input_delay_ms'], 1000)

    async def test_commands_go_out_while_the_reply_arrives(self):
        async def arriving():
            yield 'move10,20\ncli'
            self.assertEqual([h['command'] for h in self.s.history], ['move10,20'])
            yield 'ck'  # the last line needs no newline
        one = reply(self.s)
        await self.r.read(one, arriving())
        self.assertEqual([h['command'] for h in self.s.history], ['move10,20', 'click'])
        self.assertEqual((one.text, one.acted, one.format_error), ('move10,20\nclick', True, None))

    async def test_a_format_error_keeps_what_ran_and_ends_the_reply(self):
        one = reply(self.s)
        await answer(self.r, one, 'move10,20\nNow I click\nclick\n')
        self.assertEqual([h['command'] for h in self.s.history], ['move10,20'])
        self.assertTrue(one.format_error)

    async def test_a_duplicate_drops_one_line(self):
        await answer(self.r, reply(self.s), 'move10,20\nclick\n')
        self.s.owner = None
        two = reply(self.s, 2, frame(self.s, 2))
        await answer(self.r, two, 'move10,20\nmove30,40\n')
        self.assertEqual([h['command'] for h in self.s.history], ['move10,20', 'click', 'move30,40'])

    async def test_the_same_line_over_and_over_ends_the_reply(self):
        one = reply(self.s)
        await answer(self.r, one, 'scroll 5\n'*6)
        self.assertEqual(len(self.s.history), 3)
        self.assertIn('Repeated', one.format_error)

    async def test_a_key_may_be_pressed_many_times(self):
        one = reply(self.s)
        self.s.owner = None
        with mock.patch('engine.session.MOST_WAITING', 99):
            await answer(self.r, one, 'key Backspace\n'*11)
        self.assertEqual((len(self.s.history), one.format_error), (11, None))

    async def test_words_without_any_input_end_as_blocked(self):
        class Saying(Terra):
            text = ''

            async def reply(self, messages, number, think=False):
                yield self.text
        self.r.terra = Saying()
        for text, times, stop in (('tasks\n', 19, None), ('click\n', 1, None), ('', 30, None), ('tasks\n', 19, None), ('tasks\n', 1, 'blocked')):
            Saying.text = text
            for _ in range(times):
                self.s.asked += 1
                await self.r.one(reply(self.s, self.s.asked), [], None)
            self.assertEqual(self.s.stop, stop)

    async def test_looking_through_the_history_is_not_stuck_until_it_repeats(self):
        class Looking(Terra):
            async def reply(self, messages, number, think=False):
                yield f'history item {item}\n'
        self.r.terra = Looking()
        for items, stop in ((range(1, 41), None), ([7]*19, None), ([7], 'blocked')):
            for item in items:
                self.s.asked += 1
                await self.r.one(reply(self.s, self.s.asked), [], None)
            self.assertEqual(self.s.stop, stop)

    async def test_a_plan_alone_is_noticed(self):
        one, two = reply(self.s), reply(self.s, 2)
        await answer(self.r, one, 'plan paint the roof\n')
        await answer(self.r, two, 'click\nplan paint the roof\n')
        self.assertEqual((one.planned, two.planned), (True, False))

    async def test_inspect_asks_for_the_closer_look(self):
        one = reply(self.s)
        await answer(self.r, one, 'inspect\nclick\n')
        self.assertEqual((self.s.detail, self.s.history), (True, []))

    async def test_a_reply_older_than_the_closer_look_does_not_ask_again(self):
        self.s.looked = 2
        await answer(self.r, reply(self.s), 'inspect\n')
        self.assertEqual((self.s.detail, self.s.refused[-1]['status']), (False, 'skipped'))

    async def test_the_closer_look_does_not_wait_for_a_slow_reply(self):
        class Slow(Terra):
            async def reply(self, messages, number, think=False):
                self.think = 1.5 if number == 3 else .02
                async for line in super().reply(messages, number):
                    yield line

        def prepare(s):
            s.page = Moving()
        s, r = await play(Slow('', '', '', 'inspect\n'), seconds=2.5, prepare=prepare)
        s.trace.close()
        asked = next(x['t'] for x in trace(s, 'refused') if x['status'] == 'inspection')
        third = next(x['t'] for x in trace(s, 'reply') if x['reply'] == 3)
        closer = next(x['t'] for x in trace(s, 'request') if x['reply'] == s.looked)
        self.assertLess(closer-asked, 400)
        self.assertLess(closer, third)

    async def test_guesses_beside_the_reasoning_are_not_carried_out(self):
        s, r = self.s, self.r
        asks, guesses, late = (reply(s, n) for n in (1, 2, 3))
        await answer(r, asks, 'think\n')
        reasoned, *_ = r.ask(s.frames[-1])
        reasoned.n = s.thinking = s.looked = 4
        await answer(r, guesses, 'think\nmove10,20\nclick\n')
        await answer(r, late, 'move10,20\nclick\n')
        self.assertEqual(s.history, [])
        s.thinking = None  # it has ended without an input
        await answer(r, reply(s, 3), 'think\nmove10,20\nclick\n')
        self.assertEqual(s.history, [])
        await answer(r, reasoned, 'move30,40\nclick\n')
        self.assertEqual([h['command'] for h in s.history], ['move30,40', 'click'])

    async def test_nothing_else_is_asked_while_a_reply_reasons(self):
        thought = []

        class Reasoning(Terra):
            async def reply(self, messages, number, think=False):
                self.think = .8 if think else .3
                thought.extend([number] if think else [])
                async for line in super().reply(messages, number):
                    yield line

        def prepare(s):
            s.page = Moving()
        s, r = await play(Reasoning('', '', '', 'think\n'), seconds=3, prepare=prepare)
        s.trace.close()
        self.assertEqual(len(thought), 1)
        start = next(x['t'] for x in trace(s, 'request') if x['reply'] == thought[0])
        end = next(x['t'] for x in trace(s, 'reply') if x['reply'] == thought[0])
        others = [x['t'] for x in trace(s, 'request') if x['reply'] > thought[0]]
        self.assertGreater(min(others), start+750)
        self.assertGreaterEqual(min(others), end-5)

    async def test_a_reply_to_the_question_before_is_stale(self):
        s, r = self.s, self.r
        before = reply(s, 1)
        after = reply(s, 2, frame(s, s.frames[-1].n+1))
        s.effect = after.frame.n
        await answer(r, before, 'key Enter\n')
        self.assertEqual((before.count, len(s.history)), (0, 0))
        await answer(r, after, 'key Enter\n')
        self.assertEqual(after.count, 1)

    async def test_only_background_changes_spare_the_same_input_window(self):
        s = self.s
        window = (1, 2), (300, 200, 900, 600)
        s.page.input_window = lambda point=None: window
        before, *_ = self.r.ask(s.frames[-1])
        s.effect = frame(s, 2, picture=jpg(30)).n
        await answer(self.r, before, 'move400,300\nclick')
        self.assertEqual(before.count, 2)

    async def test_changed_target_unknown_window_or_external_move_still_stale(self):
        s = self.s
        window = (1, 2), (300, 200, 900, 600)
        s.page.input_window = mock.Mock(return_value=window)
        for n, (x, command, current) in enumerate([(400, 'text hello', window), (30, 'move15,300', window),
                                                   (30, 'key Enter', None), (30, 'hold Meta', ((1, 3), window[1]))], 1):
            before = reply(s, n, frame(s, 2*n))
            before.window = window
            s.page.input_window.return_value = current
            s.effect = frame(s, 2*n+1, picture=jpg(x)).n
            await answer(self.r, before, command)
            self.assertEqual(before.count, 0, command)
            self.assertTrue(s.refused[-1]['stale'])

    async def test_only_a_change_soon_after_a_click_or_key_is_its_effect(self):
        s = self.s
        s.history[:] = [dict(action='click', status='ACK', end_ms=1000), dict(action='move', status='ACK', end_ms=1010)]
        at = lambda ms: s.started+ms/1000
        self.assertEqual([s.shows_effect(2, at(1400), 50), s.shows_effect(2, at(2600), 50), s.shows_effect(0, at(1400), 50)],
                         [True, False, False])
        for n in range(8):
            frame(s, 10+n, 1700)  # moving dashes
        self.assertEqual([s.shows_effect(2, at(1400), 1790), s.shows_effect(2, at(1400), 7800)], [False, True])

    async def test_a_cancelled_click_has_no_effect_and_the_one_before_it_still_does(self):
        s = session()
        self.addCleanup(s.trace.close)
        at = lambda ms: s.started+ms/1000
        s.history = [dict(action='click', status='superseded', end_ms=1000)]
        self.assertFalse(s.shows_effect(1, at(1400), 50))
        s.history[0]['status'] = 'unconfirmed: no answer'  # it may have got there
        self.assertTrue(s.shows_effect(1, at(1400), 50))
        s.history = [dict(action='click', status='ACK', end_ms=500), dict(action='click', status='superseded', end_ms=1000)]
        self.assertEqual([s.shows_effect(2, at(1400), 50), s.shows_effect(2, at(2200), 50)], [True, False])

    async def test_a_slow_reply_is_told_later(self):
        one, two = reply(self.s, 1), reply(self.s, 2, frame(self.s, 2))
        await answer(self.r, two, 'move1,1\n')
        self.s.owner = None
        await answer(self.r, one, 'click\n')
        self.assertEqual([(x['reply'], x['told'], x['stale']) for x in self.s.refused], [(1, 2, True)])

    async def test_a_click_on_unseen_results_waits_for_them(self):
        s = self.s
        await answer(self.r, reply(s), 'click\n')
        s.owner = None
        two = reply(s, 2, frame(s, 2, finished=0), unseen=True)
        reading = asyncio.create_task(answer(self.r, two, 'move5,5\n'))
        await reading  # moves do not wait, but a move after a click is not decided on its result
        self.assertEqual(len(s.history), 2)
        s.owner = None
        three = reply(s, 3, frame(s, 3, finished=0), unseen=True)
        reading = asyncio.create_task(answer(self.r, three, 'drag\n'))
        await asyncio.sleep(.02)
        self.assertEqual(len(s.history), 2)
        for row in s.history:
            row['status'] = 'ACK'
        s.finished = 2
        frame(s, 4)
        await asyncio.wait_for(reading, 1)
        self.assertEqual(s.history[-1]['command'], 'drag')

    async def test_a_click_on_unseen_results_is_dropped_when_the_scene_changed(self):
        s = self.s
        await answer(self.r, reply(s), 'click\n')
        s.owner = None
        two = reply(s, 2, frame(s, 2, finished=0), unseen=True)
        s.history[0]['status'], s.finished, s.last_major = 'ACK', 1, 3
        frame(s, 3)
        await answer(self.r, two, 'drag\n')
        self.assertEqual((len(s.history), s.refused[-1]['stale']), (1, True))

    async def test_nothing_but_the_pointer_acts_on_unseen_results(self):
        s = self.s
        await answer(self.r, reply(s), 'move5,5\n')
        s.owner = None
        two = reply(s, 2, frame(s, 2, finished=0), unseen=True)
        s.history[0]['status'], s.finished = 'ACK', 1
        frame(s, 3)
        for text in ('key Enter\n', 'done it is there\n'):
            await asyncio.wait_for(answer(self.r, two, text), 1)
        self.assertEqual((len(s.history), s.stop), (1, None))


class Asking(unittest.IsolatedAsyncioTestCase):
    async def test_a_task_from_start_to_end(self):
        terra = Terra('move100,100\nclick\nplan then check\n', 'done the square is gone\n')
        s, _ = await play(terra)
        self.assertEqual(s.stop, 'done')
        self.assertEqual([d[0] for d in s.page.done], ['move', 'down', 'up'])
        first, second = terra.asked[0][1], terra.asked[1][1]
        self.assertEqual(second[:2], first)  # what was sent stays the beginning of what is sent next
        self.assertEqual([c['command'] for c in state(second)['confirmed_commands']], ['move100,100', 'click'])

    async def test_a_still_screen_is_asked_about_one_at_a_time_and_rests(self):
        terra = Terra(think=.05)
        s, _ = await play(terra, seconds=1)
        self.assertEqual(len(terra.asked), 1)
        self.assertTrue(all(r['pace'] == 'work' for r in trace(s, 'request')))

    async def test_what_shows_only_briefly_is_not_missed(self):
        class Numbers(Page):
            shown, started = 0, None

            async def screenshot(self, **_):
                await asyncio.sleep(.005)
                self.started = self.started or time.monotonic()
                self.shown = min(6, int((time.monotonic()-self.started)/.4))
                return jpg(100+150*self.shown)

        class Slow(Terra):
            async def reply(self, messages, number, think=False):
                seen.append(page.shown)
                await asyncio.sleep(1)  # longer than two of them
                yield ''
        page, seen = Numbers(), []
        s, _ = await play(Slow(), seconds=3, prepare=lambda s: setattr(s, 'page', page))
        self.assertEqual(sorted(set(seen)), list(range(7)))
        self.assertFalse(trace(s, 'pace'))

    async def test_a_moving_screen_overlaps_requests(self):
        def moving(s):
            x = itertools.cycle(range(0, 1200, 25))

            async def screenshot(**_):
                await asyncio.sleep(.01)
                return jpg(next(x))
            s.page.screenshot = screenshot
        terra = Terra(think=1)
        s, _ = await play(terra, seconds=2.6, prepare=moving)
        asked = [r for r in trace(s, 'request') if r['pace'] == 'track']
        self.assertGreaterEqual(max(r['under_way'] for r in asked), 2)
        gaps = [b['t']-a['t'] for a, b in zip(asked, asked[1:])]
        self.assertGreaterEqual(min(gaps), 240)

    async def test_an_absolute_wait_pauses_requests(self):
        terra = Terra('wait 600\n')
        await play(terra, seconds=.5)
        self.assertEqual(len(terra.asked), 1)

    async def test_the_result_of_a_note_and_an_old_screen(self):
        terra = Terra('memo write roof red\n', 'memo read roof\n', 'history item 1\n', 'done found\n')
        await play(terra)
        told = [state(m) for _, m in terra.asked]
        self.assertEqual([t.get('task_result') for t in told[:3]], [None, dict(saved='roof', length=3), dict(name='roof', body='red')])
        self.assertEqual(told[3]['task_result']['items'][0]['output'], 'memo write roof red\n')
        self.assertEqual(sum(p['type'] == 'input_image' for p in terra.asked[3][1][-1]['content']), 2)

    async def test_a_done_with_something_missing_goes_on(self):
        checked, left = [], ['The reply was not sent.', '']

        async def missing(s, conversation, one, evidence):
            checked.append((evidence, s.stop, len(terra.asked)))
            await asyncio.sleep(.1)
            self.assertEqual(len(terra.asked), checked[-1][2])  # nobody asks meanwhile
            return left.pop(0)
        terra = Terra('done drafted\n', 'move9,9\nclick\n', 'done sent\n')
        s, _ = await play(terra, missing=missing)
        self.assertEqual((s.stop, [c[:2] for c in checked]), ('done', [('drafted', None), ('sent', None)]))
        self.assertEqual(state(terra.asked[1][1])['task_result']['missing'], 'The reply was not sent.')
        self.assertEqual([h['action'] for h in s.history], ['move', 'click'])

    async def test_a_done_said_again_without_input_is_the_answer(self):
        checked = []

        async def missing(*_):
            checked.append(1)
            return 'The sound is off.'
        s, _ = await play(Terra('done it plays\n', 'done nobody asked for sound\n'), missing=missing)
        self.assertEqual((s.stop, len(checked)), ('done', 1))

    async def test_what_the_user_says_during_the_check_counts(self):
        async def missing(s, *_):
            if not s.said:
                s.hear('and louder')
            return ''
        terra = Terra('done it plays\n', 'click\n', 'done it is loud\n')
        s, _ = await play(terra, missing=missing)
        self.assertEqual((s.stop, len(terra.asked), len(s.history)), ('done', 3, 1))

    async def test_a_lost_reply_is_asked_for_again_until_too_many_are(self):
        s, _ = await play(Terra('move1,1\n', None, 'done fine\n'))
        self.assertEqual(s.stop, 'done')
        with self.assertRaises(TimeoutError):
            r = requests(session())
            r.lost, r.terra = LANES, Terra(None, None)
            f = frame(r.s)
            await r.one(Reply(2, f, 0, 0, False, False), [], None)

    async def test_the_first_reply_may_be_lost_too(self):
        s, _ = await play(Terra(None, 'done fine\n'))
        self.assertEqual(s.stop, 'done')

    async def test_a_reply_that_broke_off_stays_in_the_conversation(self):
        class Broken(Terra):
            async def reply(self, messages, number, think=False):
                async for line in super().reply(messages, number):
                    yield line
                if number == 1:
                    raise TimeoutError
        terra = Broken('move5,6\n', 'done fine\n')
        s, _ = await play(terra)
        self.assertEqual(s.stop, 'done')
        self.assertIn(dict(role='assistant', content='move5,6\n'), terra.asked[1][1])

    async def test_the_model_is_told_what_was_wrong(self):
        terra = Terra('Let me click\n', 'click\n', 'done yes\n')
        await play(terra)
        self.assertIn('previous_format_error', state(terra.asked[1][1]))
        self.assertIn('format error', terra.asked[1][1][-1]['content'][-1]['text'])
        self.assertNotIn('previous_format_error', state(terra.asked[2][1]))


if __name__ == '__main__':
    unittest.main()


class Spoken(unittest.IsolatedAsyncioTestCase):
    async def test_a_stale_command_is_asked_about_at_once_on_a_still_screen(self):
        def stale(_):
            s.refuse(reply(s, 1), dict(action='click'), 'skipped', 'gone', stale=True)
            return ''
        s = None

        def prepare(made):
            nonlocal s
            s = made
        terra = Terra(stale)
        await play(terra, 1, prepare)
        self.assertEqual(len(terra.asked), 2)  # and after the empty reply to that one it rests
        self.assertLess(terra.asked[1][0]-terra.asked[0][0], .3)
        self.assertEqual(state(terra.asked[1][1])['command_results'][0]['code'], 'stale_context')

    async def test_reasoning_about_the_old_request_holds_nothing_up(self):
        class Slow(Terra):
            async def reply(self, messages, number, think=False):
                if think:
                    self.asked.append((time.monotonic(), messages))
                    s.hear('something else')
                    await asyncio.sleep(9)
                async for text in super().reply(messages, number):
                    yield text
        s = None

        def prepare(made):
            nonlocal s
            s = made
            s.page.closer_look = s.page.screenshot
        terra = Slow('think\n', '', 'move5,5\nclick\n', 'done it\n')
        _, r = await play(terra, 3, prepare)
        self.assertEqual(([h['action'] for h in s.history], s.stop), (['move', 'click'], 'done'))
        self.assertEqual(state(terra.asked[2][1])['user_messages'][0]['text'], 'something else')
