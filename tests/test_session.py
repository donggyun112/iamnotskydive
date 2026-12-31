import asyncio
import contextlib
import unittest
from time import monotonic, sleep
from unittest import mock

import cv2 as cv
import numpy as np

from engine.commands import Lines
from engine.screen import Changes
from engine.session import SEEN, Duplicate, Refused, Stale
from tests.fakes import BLANK, frame, jpg, reply, session

CLICK, RELEASE, DRAG = dict(action='click'), dict(action='release'), dict(action='drag', button='left')


def move(x, y=300):
    return dict(action='move', x=x, y=y, size=(1024, 660))


async def arrive():
    """On a Mac the pointer takes a while."""
    await asyncio.sleep(.02)


async def carried(s, steps):
    async with asyncio.timeout(3):
        while s.finished < steps:
            await asyncio.sleep(.001)


@contextlib.asynccontextmanager
async def working(s):
    task = asyncio.create_task(s.execute())
    try:
        yield
        await s.queue.join()
    finally:
        task.cancel()


class Carrying(unittest.IsolatedAsyncioTestCase):
    async def test_picture_pixels_become_page_pixels(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(512, 330), CLICK, move(1023, 659)):
                s.admit(r, act)
        self.assertEqual(s.page.done, [('move', 688, 445), ('down', 'left'), ('up', 'left'), ('move', 1375, 889)])
        self.assertEqual([h['status'] for h in s.history], ['ACK']*3)

    async def test_a_key_waits_until_a_click_shows_at_its_place(self):
        async def keys(*pictures):
            s = session()
            frame(s)
            r = reply(s)
            async with working(s):
                for act in (move(512, 330), CLICK, dict(action='key', value='5'), dict(action='key', value='6')):
                    s.admit(r, act)
                for n, picture in enumerate(pictures, 2):
                    await asyncio.sleep(.05)
                    self.assertEqual(s.finished, 2)
                    frame(s, n, picture=picture)
            self.assertEqual([h['status'] for h in s.history], ['ACK']*4)
            _, click, five, six = s.history
            self.assertLess(six['start_ms']-five['end_ms'], 50)  # only the first one waits
            return five['start_ms']-click['end_ms']
        elsewhere, there = jpg(100), jpg(660)  # the click is at 688,445
        self.assertLess(await keys(BLANK, elsewhere, there), 1000*SEEN-100)
        self.assertGreaterEqual(await keys(elsewhere), 1000*SEEN-10)  # it never shows there

    async def test_what_is_called_off_while_it_waits_is_not_sent(self):
        async def waiting(before, act, then):
            s = session()
            s.page.arrive = arrive
            frame(s)
            r = reply(s)
            async with working(s):
                s.admit(r, before)
                await carried(s, 1)
                s.admit(r, act)
                await asyncio.sleep(.05)
                self.assertEqual(s.history[1]['status'], 'queued')
                then(s)
                await asyncio.sleep(.01)
                frame(s, 2, picture=jpg(660))
            self.assertEqual(s.history[1]['status'], 'superseded')
            self.assertNotIn('start_ms', s.history[1])
            return [action for action, *_ in s.page.done], s
        text, everything = dict(action='text', value='TEST'), dict(action='key', value='ctrl+a')
        stop, another = lambda s: s.hear('Stop'), lambda s: setattr(s, 'replaced', s.ms())
        for then in (stop, another):
            self.assertEqual((await waiting(CLICK, text, then))[0], ['down', 'up'])
            self.assertEqual((await waiting(move(300), everything, then))[0], ['move'])
            self.assertEqual((await waiting(move(300), CLICK, then))[0], ['move'])
        done, s = await waiting(CLICK, text, another)
        self.assertEqual([x['stale'] for x in s.refused], [True])  # and the model is told

    async def test_the_first_command_of_a_reply_ends_too_when_another_screen_comes_while_it_waits(self):
        for before, act in ((CLICK, dict(action='key', value='Enter')), (move(300), CLICK), (move(300), DRAG)):
            s = session()
            s.page.arrive = arrive
            frame(s)
            r = reply(s)
            async with working(s):
                s.admit(r, before)
                await carried(s, 1)
                s.owner = None
                await asyncio.sleep(.002)
                s.admit(reply(s, 2), act)
                await asyncio.sleep(.01)
                s.replaced = s.ms()
                frame(s, 2, picture=jpg(660))
            self.assertEqual([h['status'] for h in s.history], ['ACK', 'superseded'], act)

    async def test_another_screen_during_the_comparison_ends_a_click(self):
        s = session()
        frame(s)
        r = reply(s)
        loop = asyncio.get_running_loop()

        def compare(*_):
            loop.call_soon_threadsafe(lambda: setattr(s, 'replaced', s.ms()+1))
            sleep(.02)
            return False
        with mock.patch('engine.session.jumped', compare):
            async with working(s):
                s.admit(r, CLICK)
        self.assertEqual([h['status'] for h in s.history], ['superseded'])

    async def test_another_screen_before_the_first_move_starts_ends_the_rest(self):
        s = session()
        frame(s)
        r = reply(s)
        for act in (move(10), dict(action='key', value='Enter')):
            s.admit(r, act)
        await asyncio.sleep(.005)
        s.replaced = s.ms()
        await asyncio.sleep(.005)
        async with working(s):
            pass
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'superseded'])

    async def test_a_click_behind_one_that_opened_another_screen_is_not_sent(self):
        s = session()
        s.page.slow = .03
        frame(s)
        r = reply(s)
        async with working(s):
            s.admit(r, CLICK)
            s.owner = None
            s.admit(reply(s, 2), dict(action='scroll', value=(0, 100)))
            await asyncio.sleep(.02)
            s.replaced = s.ms()
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'superseded'])

    async def test_a_window_on_another_monitor_does_not_stop_the_work(self):
        for bounds in ((1400, 300, 1900, 600), (0, 0, 0, 600)):  # right of the screen, left of it
            s = session()
            s.page.input_window = lambda point=None: ((1, 2), bounds)
            frame(s)
            r = reply(s)
            async with working(s):
                for act in (dict(action='key', value='ctrl+a'), dict(action='text', value='84000')):
                    s.admit(r, act)
                await asyncio.sleep(.05)
                frame(s, 2, picture=jpg(100))
            self.assertEqual([h['status'] for h in s.history], ['ACK', 'ACK'])

    async def test_an_error_while_a_command_waits_does_not_stop_the_work(self):
        async def broken():
            raise RuntimeError('no arrow')
        s = session()
        s.page.arrive = broken
        frame(s)
        r = reply(s)
        async with working(s):
            s.admit(r, CLICK)
            await carried(s, 1)
            s.owner = None
            s.admit(reply(s, 2), dict(action='key', value='5'))
        self.assertEqual([h['status'] for h in s.history], ['unconfirmed no arrow', 'ACK'])

    async def test_a_button_that_lights_up_under_the_pointer_is_not_the_effect_of_the_click(self):
        s = session()
        s.page.arrive = arrive
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(512, 330), CLICK, dict(action='key', value='5')):
                s.admit(r, act)
            await carried(s, 1)
            await asyncio.sleep(.01)
            self.assertEqual(s.finished, 1)
            frame(s, 2, picture=jpg(660))  # lit up
            await carried(s, 2)
            await asyncio.sleep(.05)
            frame(s, 3, picture=jpg(660))
            await asyncio.sleep(.05)
            self.assertEqual(s.finished, 2)
            frame(s, 4)  # now the click shows
            await carried(s, 3)
        self.assertLess(s.history[2]['start_ms']-s.history[1]['end_ms'], 1000*SEEN-100)

    async def test_a_capture_that_comes_during_the_comparison_is_looked_at(self):
        s = session()
        first = frame(s)
        at = monotonic()
        loop = asyncio.get_running_loop()

        def shows(before, after):
            if after.n == 2:
                loop.call_soon_threadsafe(frame, s, 3)
                sleep(.05)
            return after.n == 3
        await asyncio.sleep(.01)
        frame(s, 2)
        s.unseen = first, shows, at
        await s.taken_in()
        self.assertLess(monotonic()-at, SEEN-.1)

    async def test_only_the_window_that_gets_the_keys_shows_a_shortcut(self):
        s = session()
        s.page.input_window = lambda point=None: ((1, 2), (600, 300, 1000, 600))
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='key', value='ctrl+a'), dict(action='text', value='84000')):
                s.admit(r, act)
            for n, picture in enumerate((jpg(100), jpg(660)), 2):  # elsewhere, in the window
                await asyncio.sleep(.05)
                self.assertEqual(s.finished, 1)
                frame(s, n, picture=picture)
        self.assertLess(s.history[1]['start_ms']-s.history[0]['end_ms'], 1000*SEEN-100)

    async def test_text_waits_until_a_shortcut_shows(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='key', value='ctrl+a'), dict(action='text', value='84000'), dict(action='key', value='5')):
                s.admit(r, act)
            for n, picture in enumerate((BLANK, jpg(100)), 2):
                await asyncio.sleep(.05)
                self.assertEqual(s.finished, 1)
                frame(s, n, picture=picture)
        shortcut, text, five = s.history
        self.assertEqual([h['status'] for h in s.history], ['ACK']*3)
        self.assertLess(text['start_ms']-shortcut['end_ms'], 1000*SEEN-100)
        self.assertLess(five['start_ms']-text['end_ms'], 50)

    async def test_text_over_the_screen(self):
        s, drawn = session(), []
        frame(s)
        r = reply(s)
        acts = [act for act in Lines((1024, 660)).feed('bg on #000000\ntext1 32 512,330:hello\nbg off\npen blue 6 0,0 1023,659\nclear\n')]
        async with working(s):
            s.admit(r, acts[1])
            await s.queue.join()
            self.assertIn('nothing can be drawn', s.history[-1]['status'])  # a web page
        s, r = session(), None
        frame(s)

        async def ink(item):
            drawn.append(item)
        s.page.ink, r = ink, reply(s)
        async with working(s):
            s.admit(r, acts[0])
            await s.queue.join()
            await asyncio.sleep(.01)
            s.replaced = s.ms()  # a card can cover much of the screen, which is no reason to drop the next line
            for act in acts[1:]:
                s.admit(r, act)
        self.assertEqual([h['status'] for h in s.history], ['ACK']*5)
        self.assertEqual([i['tool'] for i in drawn], ['text', 'pen', 'clear'])
        self.assertEqual((drawn[0]['at'], drawn[0]['size'], drawn[0]['card'], drawn[0]['color']), ((688, 445), 43, [0, 0, 0, 1], [1, 1, 1, 1]))
        self.assertEqual((drawn[1]['points'], drawn[1]['size']), ([(0, 0), (1375, 889)], 8))
        self.assertEqual(s.page.done, [])  # neither the mouse nor the keyboard

    async def test_a_drag_passes_through_the_points_between(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(100, 330), DRAG, move(200, 330), RELEASE):
                s.admit(r, act)
        xs = [d[1] for d in s.page.done if d[0] == 'move']
        self.assertEqual((xs[0], xs[-1], len(xs)), (134, 269, 4))
        self.assertEqual(s.page.done[-1], ('up', 'left'))
        self.assertFalse(s.held_buttons)

    async def test_holds_last_until_release(self):
        s = session()
        frame(s)
        async with working(s):
            s.admit(reply(s), dict(action='hold', value='Shift'))
            await s.queue.join()
            self.assertEqual(s.held_keys, ['Shift'])
            s.owner = None
            r = reply(s, 2, frame(s, 2))
            s.admit(r, dict(action='text', value='a'))
            s.admit(r, RELEASE)
        self.assertEqual(s.page.done, [('down', 'Shift'), ('insert_text', 'a'), ('up', 'Shift')])

    async def test_a_held_key_repeats_until_release(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='hold', value='Backspace'), dict(action='sleep', value=500), RELEASE):
                s.admit(r, act)
        self.assertEqual((s.page.done[0], s.page.done[-1]), (('down', 'Backspace'), ('up', 'Backspace')))
        self.assertIn(len(s.page.done), range(5, 10))  # the first, one about every 40 ms after 250, and the release
        sent = len(s.page.done)
        await asyncio.sleep(.1)
        self.assertEqual(len(s.page.done), sent)

    async def test_release_goes_on_after_a_failure(self):
        s = session()
        s.held_buttons, s.held_keys = {'left'}, ['Shift']
        s.page.mouse.up = None
        with self.assertRaises(TypeError):
            await s.release()
        self.assertEqual((s.held_buttons, s.held_keys), ({'left'}, []))

    async def test_a_failure_stops_what_follows_but_not_a_release(self):
        s = session()
        s.page.broken = {'down'}
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(10), DRAG, move(20), RELEASE):
                s.admit(r, act)
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'unconfirmed down failed', 'superseded', 'ACK'])

    async def test_a_dialog_that_only_dims_the_page_is_another_screen(self):
        page = np.full((890, 1376, 3), 250, np.uint8)
        cell, dialog = page.copy(), page.copy()
        cell[300:355, 300:355] = 0
        dialog[:, :700] = 235
        changes, seen = Changes(), []
        for picture in (page, page, cell, dialog):
            changes.compare(cv.imencode('.jpg', picture)[1].tobytes(), dict(running=False), dict(running=False))
            seen.append(changes.replaced)
        self.assertEqual(seen, [False, False, False, True])

    async def test_a_click_after_an_input_waits_until_it_could_be_seen(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(10), CLICK, dict(action='key', value='7'), move(20), CLICK):
                s.admit(r, act)
            await asyncio.sleep(SEEN+.1)
            self.assertEqual(s.finished, 4)
            frame(s, 2)
        self.assertEqual(s.finished, 5)

    async def test_another_screen_ends_the_commands_meant_for_the_one_before(self):
        s = session()
        s.page.slow = .02
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='hold', value='Shift'), move(10), CLICK, move(20), CLICK, dict(action='key', value='7'), RELEASE):
                s.admit(r, act)
            while s.finished < 3:
                await asyncio.sleep(.001)
            s.replaced = s.ms()
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'ACK', 'ACK', 'ACK', 'superseded', 'superseded', 'ACK'])
        self.assertEqual((s.held_keys, [x['stale'] for x in s.refused]), ([], [True]))
        with self.assertRaises(Refused):
            s.admit(r, CLICK)
        s.owner = None  # decided on the new screen
        after = reply(s, 2, frame(s, 2))
        async with working(s):
            for act in (move(30), CLICK):
                s.admit(after, act)
        self.assertEqual([h['status'] for h in s.history[-2:]], ['ACK', 'ACK'])

    async def test_a_click_only_hits_what_the_model_saw_there(self):
        def page(text='VPN', ball=None, clock=''):
            """A line of a list: its name far left of the button that every line has."""
            image = np.full((890, 1376, 3), 250, np.uint8)
            for x, words in ((60, text), (1200, 'Open'), (800, clock)):
                cv.putText(image, words, (x, 400), cv.FONT_HERSHEY_SIMPLEX, .8, (0, 0, 0), 2)
            if ball:
                cv.circle(image, (ball, 396), 45, (0, 0, 200), -1)
            return cv.imencode('.jpg', image)[1].tobytes()

        async def clicked(*pictures, between=(), late=False, again=False, window=None):
            """Three captures from before the one the model saw, that one, and what came after."""
            s, at = session(), monotonic()
            for n, picture in enumerate(pictures[:-1] if late else pictures, 1):
                frame(s, n, picture=picture, at=at-2.5+.5*n if n < 5 else at-.4+.01*n)
                if n == 4:
                    r = reply(s, 1)
                    r.window = window
                    s.page.input_window = lambda point=None: window
            if again:
                s.sent_back = (1226, 396)
            async with working(s):
                for act in between:
                    s.admit(r, act)
                s.admit(r, move(912, 294))  # (1226, 396) on the page
                if late:  # it lit up when the pointer came
                    await s.queue.join()
                    await asyncio.sleep(.01)
                    frame(s, 9, picture=pictures[-1])
                s.admit(r, CLICK)
            self.assertNotIn('seen', s.history[-1])
            return s.history[-1]['status'] == 'ACK', s.again
        here, other = page(), page('Printer')
        window = (1, 2), (700, 200, 1300, 600)
        self.assertEqual(await clicked(here, here, here, here, other, window=window), (True, False))
        self.assertEqual(await clicked(here, here, here, here, page(clock='Changed'), window=window), (False, True))
        self.assertEqual(await clicked(here, here, here, here, here), (True, False))
        self.assertEqual(await clicked(here, here, here, here, here, other, other), (False, True))
        self.assertEqual(await clicked(here, other, page('Mail'), here, other), (False, True))  # two changes, not one all the time
        self.assertEqual(await clicked(here, here, here, here, other, again=True), (True, False))
        self.assertEqual(await clicked(here, here, here, here, other, between=[dict(action='key', value='7')]), (True, False))
        self.assertEqual(await clicked(here, here, here, here, other, late=True), (True, False))
        self.assertEqual(await clicked(*(page(ball=x) for x in range(900, 1260, 12))), (True, False))  # it gets there
        self.assertEqual(await clicked(*(page(clock=c) for c in ('12', '37', '58', '90', '41'))), (True, False))

    async def test_what_was_decided_before_the_user_spoke_is_dropped(self):
        s = session()
        s.page.slow = .02
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(10), CLICK, dict(action='sleep', value=9000), move(20), dict(action='key', value='7'), RELEASE):
                s.admit(r, act)
            while s.history[2]['status'] != 'in flight':
                await asyncio.sleep(.001)
            s.hear('something else')
            await asyncio.wait_for(s.queue.join(), 1)  # the pause is over too
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'ACK', 'ACK', 'ACK', 'superseded', 'ACK'])
        self.assertEqual([x['stale'] for x in s.refused], [True])
        with self.assertRaises(Stale):
            s.admit(r, CLICK)
        s.owner = None
        after = reply(s, 2, frame(s, 2))
        async with working(s):
            s.admit(after, CLICK)
        self.assertEqual(s.history[-1]['status'], 'ACK')

    async def test_a_click_under_way_does_not_keep_what_follows_it_when_the_user_speaks(self):
        s = session()
        s.page.slow = .02
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (CLICK, dict(action='key', value='Enter')):
                s.admit(r, act)
            while not s.held_buttons:
                await asyncio.sleep(.001)
            s.hear('Stop')
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'superseded'])
        self.assertEqual([d[0] for d in s.page.done], ['down', 'up'])

    async def test_a_shortcut_with_a_click_ends_when_the_user_speaks(self):
        s = session()
        s.page.slow = .02
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='hold', value='Shift'), CLICK, RELEASE, dict(action='key', value='Enter')):
                s.admit(r, act)
            while not s.held_buttons:
                await asyncio.sleep(.001)
            s.hear('Stop')
        self.assertEqual(([h['status'] for h in s.history], s.held_keys), (['ACK', 'ACK', 'ACK', 'superseded'], []))

    async def test_what_is_called_off_does_not_hold_up_the_next_command(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (CLICK, dict(action='text', value='TEST')):
                s.admit(r, act)
            await carried(s, 1)
            await asyncio.sleep(.02)
            s.hear('Stop')
            s.owner = None
            after, at = reply(s, 2, frame(s, 2)), s.ms()
            s.admit(after, move(300))
            await carried(s, 3)
            self.assertLess(s.history[2]['start_ms']-at, 50)
            s.admit(after, dict(action='key', value='5'))
            await asyncio.sleep(.05)
            self.assertEqual(s.finished, 3)  # the click still has to show before a key
            frame(s, 3, picture=jpg(660))
        self.assertEqual([h['status'] for h in s.history], ['ACK', 'superseded', 'ACK', 'ACK'])

    async def test_a_drag_under_way_ends_where_it_was_going_when_the_user_speaks(self):
        s = session()
        s.page.slow = .02
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (move(10), dict(action='drag', button='left'), move(90)):
                s.admit(r, act)
            while not s.held_buttons:
                await asyncio.sleep(.001)
            s.hear('something else')
            for act in (move(200), RELEASE):  # still arriving
                s.admit(r, act)
            with self.assertRaises(Stale):
                s.admit(r, CLICK)
        self.assertEqual(({h['status'] for h in s.history}, s.cursor, s.held_buttons), ({'ACK'}, s.history[3]['target'], set()))

    async def test_text_outside_a_field_is_typed_and_reported(self):
        s = session()
        s.page.focused = False
        frame(s)
        async with working(s):
            s.admit(reply(s), dict(action='text', value='a'))
        self.assertEqual((s.page.done, s.history[0]['text_field_focused']), ([('type', 'a')], False))

    async def test_the_clipboard_is_out_of_reach_of_shortcuts(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            for act in (dict(action='hold', value='Meta'), dict(action='key', value='v')):
                s.admit(r, act)
        self.assertEqual([h['status'] for h in s.history], ['ACK', "unconfirmed the clipboard is the user's own"])

    async def test_waits(self):
        s = session()
        frame(s)
        r = reply(s)
        async with working(s):
            s.admit(r, dict(action='wait', value=80))
            s.admit(r, dict(action='sleep', value=30))
            s.admit(r, dict(action='wait', value=20))
        self.assertTrue(80 <= s.history[1]['start_ms'] <= s.history[2]['start_ms']-30)
        self.assertLess(s.history[2]['end_ms']-s.history[2]['start_ms'], 10)


class Admitting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(lambda: self.s.trace.close())

    async def test_the_newer_screen_wins(self):
        s = self.s = session()
        one, two = reply(s, 1, frame(s, 1)), reply(s, 2, frame(s, 2))
        s.admit(one, move(100))
        s.admit(two, move(200))  # without waiting for the older reply to end
        self.assertEqual([h['status'] for h in s.history], ['superseded', 'queued'])
        with self.assertRaises(Refused):
            s.admit(one, move(110))
        s.owner = None
        with self.assertRaises(Stale):
            s.admit(one, move(110))

    async def test_a_running_move_has_to_work_before_its_replacement(self):
        s = self.s = session()
        one, two = reply(s, 1, frame(s, 1)), reply(s, 2, frame(s, 2))
        s.admit(one, move(100))
        s.history[0]['status'] = 'in flight'
        self.assertTrue(s.admit(two, move(200))['needs_previous'])

    async def test_a_cancelled_command_does_not_cancel_the_moves_after_it(self):
        s = self.s = session()
        asked = [reply(s, n, frame(s, n)) for n in (1, 2, 3)]  # three requests are always under way
        async with working(s):
            s.admit(asked.pop(0), CLICK)
            s.history[0]['status'] = 'superseded'  # its place had changed
            for n in range(4, 8):
                await s.queue.join()
                s.owner = None
                asked.append(reply(s, n, frame(s, n)))
                for act in (move(300), CLICK):
                    with contextlib.suppress(Refused):
                        s.admit(asked[0], act)
                asked.pop(0)
        self.assertEqual([h['status'] for h in s.history], ['superseded', 'ACK', 'ACK', 'ACK'])
        self.assertEqual(s.history[-1]['action'], 'click')

    async def test_moves_go_on_when_the_command_before_them_is_cancelled_later(self):
        s = self.s = session()
        asked = [reply(s, n, frame(s, n)) for n in (1, 2, 3)]
        s.admit(asked[0], CLICK)
        for r, x in zip(asked[1:], (210, 220)):
            s.owner = None
            self.assertTrue(s.admit(r, move(x))['needs_previous'])
        s.history[0]['status'] = 'superseded'
        async with working(s):
            pass
        self.assertEqual([h['status'] for h in s.history], ['superseded', 'ACK', 'ACK'])

    async def test_a_move_does_not_replace_one_that_failed(self):
        s = self.s = session()
        s.page.broken.add('move')
        one, two = reply(s, 1, frame(s, 1)), reply(s, 2, frame(s, 2))
        s.admit(one, move(100))
        s.history[0]['status'] = 'in flight'
        s.admit(two, move(200))
        s.history[0]['status'] = 'queued'
        async with working(s):
            pass
        self.assertEqual([h['status'] for h in s.history], ['unconfirmed move failed', 'superseded'])

    async def test_only_moves_take_over(self):
        for first, second in ((move(100), CLICK), (DRAG, move(200))):
            s = self.s = session()
            one, two = reply(s, 1, frame(s, 1)), reply(s, 2, frame(s, 2))
            s.admit(one, first)
            s.owner = None
            with self.assertRaises(Stale):
                s.admit(two, second)
        s = self.s = session()
        one, two = reply(s, 1, frame(s, 1)), reply(s, 2, frame(s, 2))
        s.held_buttons.add('left')
        s.admit(one, move(100))
        s.owner = None
        with self.assertRaises(Stale):
            s.admit(two, move(200))

    async def test_the_same_input_is_not_sent_twice(self):
        s = self.s = session()
        r = reply(s, 1, frame(s, 1))
        for act in (move(100), CLICK, dict(action='key', value='Enter')):
            s.admit(r, act)
        s.owner = None
        for act in (CLICK, dict(action='key', value='Enter')):
            with self.assertRaises(Duplicate):
                s.admit(reply(s, 2, frame(s, 2)), act)
        s.admit(reply(s, 2, frame(s, 2)), dict(action='key', value='Tab'))

    async def test_a_double_click_is_two_clicks(self):
        s = self.s = session()
        r = reply(s, 1, frame(s, 1))
        s.admit(r, CLICK)
        s.admit(r, CLICK)
        self.assertEqual(len(s.history), 2)

    async def test_a_click_under_way_is_not_a_drag(self):
        s = self.s = session()
        frame(s)
        s.page.slow = .03
        r = reply(s)
        async with working(s):
            s.admit(r, move(100))
            s.admit(r, CLICK)
            while not s.held_buttons:
                await asyncio.sleep(.001)
            s.admit(r, move(200))
            s.admit(r, CLICK)
        self.assertEqual([h['status'] for h in s.history], ['ACK']*4)

    async def test_no_click_while_dragging(self):
        s = self.s = session()
        r = reply(s, 1, frame(s, 1))
        s.admit(r, DRAG)
        for count in (1, 2):
            with self.assertRaisesRegex(Refused, 'send release'):
                s.admit(r, CLICK)
            self.assertEqual([x['count'] for x in s.repeated.values()], [count])
        s.admit(r, RELEASE)
        s.admit(r, CLICK)
        self.assertFalse(s.repeated)

    async def test_a_move_stands_after_a_late_press_decided_on_an_older_screen(self):
        press = dict(action='key', value='Space')
        for late, act, ended, stands in ((2, press, True, True), (2, dict(action='click'), True, True), (4, press, True, False),
                                         (2, press, False, False), (2, dict(action='drag', button='left'), True, False)):
            s = self.s = session()
            replies = {n: reply(s, n, frame(s, n)) for n in (2, 3, 4)}
            s.admit(replies[late], act)
            if ended:
                s.owner = None
            try:
                s.admit(replies[3], move(300))
            except Refused:
                pass
            self.assertEqual([h['action'] for h in s.history], [act['action'], 'move'][:1+stands])
            self.assertEqual(s.history[0]['status'], 'queued')  # the press is still carried out
            if stands:
                with self.assertRaises(Stale):
                    s.admit(replies[3], CLICK)  # only the move

    async def test_done_stands_against_moves_decided_on_older_screens(self):
        done = dict(action='done', value='all there')
        for late, action, stop in ((2, 'move', 'done'), (4, 'move', None), (2, 'click', None)):
            s = self.s = session()
            replies = {n: reply(s, n, frame(s, n)) for n in (2, 3, 4)}
            s.admit(replies[late], dict(action='move', x=5, y=5, size=s.size) if action == 'move' else dict(action='click'))
            s.owner = None
            try:
                s.admit(replies[3], done)
            except Stale:
                pass
            self.assertEqual(s.stop, stop)

    async def test_done_needs_the_result_but_not_a_still_screen(self):
        s = self.s = session()
        s.admit(reply(s, 1, frame(s, 1)), CLICK)
        s.owner = None
        done = dict(action='done', value='all there')
        with self.assertRaises(Refused):
            s.admit(reply(s, 2, frame(s, 2)), done)
        s.history[0]['status'], s.finished = 'ACK', 1
        s.last_major = 4
        s.admit(reply(s, 3, frame(s, 3)), done)
        self.assertEqual(s.stop, 'done')

    async def test_a_long_reply_is_read_on_once_there_is_room(self):
        s = self.s = session()
        r = reply(s, 1, frame(s, 1))
        for i in range(4):
            await s.room(r, CLICK)
            s.admit(r, CLICK)
        waiting = asyncio.create_task(s.room(r, CLICK))
        await asyncio.sleep(.02)
        self.assertFalse(waiting.done())
        await s.room(r, RELEASE)
        async with working(s):
            await asyncio.wait_for(waiting, 1)

    async def test_the_delay_is_the_median_of_first_commands(self):
        s = self.s = session()
        for n, delay in enumerate((900, 500, 700), 1):
            r = reply(s, n, frame(s, n, at=s.started+n))
            s.owner = None
            s.admit(r, dict(action='sleep', value=n))['start_ms'] = n*1000+delay
            s.admit(r, dict(action='sleep', value=n+.5))['start_ms'] = n*1000+9000
            self.assertEqual(s.input_delay(), 700 if n == 3 else None)


if __name__ == '__main__':
    unittest.main()
