import asyncio
import itertools
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless(sys.platform == 'darwin', 'only on a Mac')
class Clicks(unittest.TestCase):
    def test_only_scope_to_the_window_that_receives_the_input(self):
        from engine import desktop
        mac = SimpleNamespace(typing=(1, 2), held=None, target=lambda at: ((1, 2) if at == (50, 50) else (3, 4), 0, 0))
        window = dict(kCGWindowOwnerPID=1, kCGWindowNumber=2, kCGWindowLayer=0, kCGWindowIsOnscreen=True,
                      kCGWindowBounds=dict(X=10, Y=20, Width=300, Height=200))
        with patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=[window]):
            self.assertEqual(desktop.Desktop.input_window(mac, (50, 50)), ((1, 2), (10, 20, 310, 220)))
            self.assertIsNone(desktop.Desktop.input_window(mac, (60, 60)))  # covered by another window
            window['kCGWindowBounds'] = dict(X=-900, Y=20, Width=300, Height=200)  # a monitor to the left
            self.assertEqual(desktop.Desktop.input_window(mac), ((1, 2), (0, 20, 0, 220)))
            window['kCGWindowIsOnscreen'] = False
            self.assertIsNone(desktop.Desktop.input_window(mac))

    def test_only_a_quick_press_at_the_same_place_is_the_second_of_a_double_click(self):
        from engine import desktop
        mac = SimpleNamespace(pressed=(None, (0, 0), 0, 1), at=None)
        with patch.object(desktop.time, 'monotonic') as clock, patch.object(desktop, 'NSEvent') as event:
            event.doubleClickInterval.return_value = .5
            for now, at, button, count in ((10, (50, 50), 0, 1), (10.1, (51, 50), 0, 2), (10.2, (51, 50), 1, 1),
                                           (10.3, (51, 50), 0, 1), (10.4, (90, 50), 0, 1), (11, (90, 50), 0, 1)):
                clock.return_value, mac.at = now, at
                desktop.Desktop.count(mac, button)
                self.assertEqual(mac.pressed[-1], count, (now, at, button))

    def test_a_window_that_could_not_be_selected_is_not_pressed(self):
        from engine import desktop
        window, sent = (1, 2), []

        def press(selected, woken):
            sent.clear()
            library = SimpleNamespace(cua_select=lambda *_: selected, cua_wake=lambda *_: woken, cua_clicks=lambda *_: None,
                                      cua_pointer=lambda session, phase, *_: sent.append(phase) or 0)
            mac = SimpleNamespace(cua=library, typing=(8, 9), switched=False, unheard=False, away=False, taken=None, held=None, inner={}, at=(50, 50), modifiers=0, pressed=(None, (0, 0), 0, 1),
                                  target=lambda: (window, .5, .5), session=lambda window: 1, count=lambda button: None,
                                  did=lambda code: None)
            mac.select, mac.choose = lambda window: desktop.Desktop.select(mac, window), lambda window: desktop.Desktop.choose(mac, window)
            try:
                desktop.Desktop.point(mac, desktop.PRESS)
            except desktop.Error:
                pass
            desktop.Desktop.point(mac, desktop.RELEASE)
            return mac.typing, sent[:]
        with (patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=[dict(kCGWindowLayer=0, kCGWindowBounds=dict(X=0, Y=0))]),
              patch.object(desktop, 'inside', side_effect=lambda window: window)):
            self.assertEqual(press(True, True), (window, [desktop.PRESS, desktop.RELEASE]))
            self.assertEqual(press(False, True), (None, []))  # nor do keys go to the window before
            self.assertEqual(press(True, False), (None, []))

    def test_a_window_is_selected_again_after_another_app_came_forward(self):
        from engine import desktop
        window, chosen, fronts = (1, 2), [], iter((7, 7, 7))  # the user goes to the window's app and back
        mac = SimpleNamespace(cua=SimpleNamespace(cua_front_app=lambda: next(fronts), cua_clicks=lambda *_: None, cua_pointer=lambda *_: 0),
                              typing=window, switched=False, unheard=False, away=False, taken=None, held=None, inner={}, modifiers=0, pressed=(None, (0, 0), 0, 1),
                              posted=0, acted=-100, borrowed=None, lifting=False, soon=None, target=lambda: (window, .5, .5),
                              session=lambda window: 1, count=lambda button: None, did=lambda code: None, select=chosen.append)
        mac.closed = SimpleNamespace(wait=lambda _: next(ends))
        with (patch.object(desktop, 'inside', side_effect=lambda window: window), patch.object(desktop, 'Quartz') as quartz):
            quartz.CGEventSourceSecondsSinceLastEventType.return_value = 1000
            quartz.CGEventSourceFlagsState.return_value, quartz.kCGEventFlagMaskCommand = 0, 1
            ends = iter((False, False, True))
            desktop.Desktop.keep(mac)
            desktop.Desktop.point(mac, desktop.PRESS)
            self.assertEqual(chosen, [])
            ends = iter((False, False, True))
            fronts = iter((7, 1, 7))
            desktop.Desktop.keep(mac)
            for _ in range(2):
                desktop.Desktop.point(mac, desktop.PRESS)
        self.assertEqual(chosen, [window])  # once, not with every press

    def test_the_rest_of_a_text_arrives_after_the_user_went_to_another_app(self):
        from engine import desktop
        window, sent, front = (1, 2), [], [7]

        def letter(session, text):
            sent.append(text.decode())
            mac.unheard = mac.unheard or text == b'b'  # the user goes to another app after this one
            return 0
        library = SimpleNamespace(cua_text=letter, cua_select=lambda *_: sent.append('select') or True, cua_front_app=lambda: front[0])
        mac = SimpleNamespace(cua=library, begun=True, typing=window, unheard=False, taken=None, session=lambda window: 1, did=lambda code: None, stay=lambda: None)
        mac.choose = lambda window: desktop.Desktop.choose(mac, window)
        mac.keys, mac.listen = lambda: desktop.Desktop.keys(mac), lambda: desktop.Desktop.listen(mac)
        with patch.object(desktop, 'visible', return_value=True), patch.object(desktop, 'is_system', return_value=False):
            asyncio.run(desktop.Desktop.type(mac, 'abcd'))
            self.assertEqual(sent, ['a', 'b', 'select', 'c', 'd'])
            sent.clear()
            front[0] = window[0]  # the user is in that app, whose windows are left as they are
            asyncio.run(desktop.Desktop.type(mac, 'bc'))
            self.assertEqual(sent, ['b', 'c'])
            front[0], library.cua_select = 7, lambda *_: False
            with self.assertRaises(desktop.Error):
                asyncio.run(desktop.Desktop.type(mac, 'd'))
            self.assertEqual(sent, ['b', 'c'])

    def test_the_user_s_app_gets_the_keyboard_back_from_an_app_that_opens_and_the_field_does_not(self):
        from engine import desktop
        field = desktop.OURS[1]
        windows = [dict(kCGWindowOwnerPID=8, kCGWindowNumber=6, kCGWindowLayer=0), dict(kCGWindowOwnerPID=9, kCGWindowNumber=7, kCGWindowLayer=0)]
        fronts, back, ends = iter(()), [], iter(())
        mac = SimpleNamespace(cua=SimpleNamespace(cua_front_app=lambda: next(fronts)), typing=None, switched=False, unheard=False, posted=0, acted=10**9,
                              borrowed=None, lifting=False, soon=None, hand_back=back.append, closed=SimpleNamespace(wait=lambda _: next(ends)))
        with patch.object(desktop, 'Quartz') as quartz:
            quartz.CGEventSourceSecondsSinceLastEventType.return_value = 10**9
            quartz.CGEventSourceFlagsState.return_value = 0
            quartz.kCGEventFlagMaskCommand = 1
            quartz.CGWindowListCopyWindowInfo.return_value = windows
            for first, home, given in ((8, 8, [(8, 6)]), (field, 9, [])):
                back.clear()
                fronts, ends = iter((first, 9)), iter((False, True))
                desktop.Desktop.keep(mac)
                self.assertEqual((mac.home, back), (home, given))

    def test_only_a_window_that_another_app_covers_is_put_on_top(self):
        from engine import desktop

        def w(pid, number, x, width, layer=0):
            return dict(kCGWindowOwnerPID=pid, kCGWindowNumber=number, kCGWindowLayer=layer, kCGWindowBounds=dict(X=x, Y=0, Width=width, Height=100))
        for above, want in (([w(8, 1, 0, 60)], True), ([w(8, 1, 0, 50)], False), ([w(9, 1, 0, 60)], False), ([w(8, 1, 0, 60, 3)], False), ([], False)):
            with patch.object(desktop, 'Quartz') as quartz:
                quartz.CGWindowListCopyWindowInfo.return_value = above+[w(9, 2, 50, 100), w(8, 3, 0, 200)]
                self.assertEqual(desktop.covered((9, 2)), want, above)
        calls = []
        mac = SimpleNamespace(home=8, lifting=False, hand_back=lambda window: calls.append(('back', window)), cua=SimpleNamespace(
            cua_keyboard=lambda *window: calls.append(('keyboard', window)), cua_raise=lambda *window: calls.append(('top', window, mac.lifting))))
        with patch.object(desktop, 'window_of', return_value=(8, 3)), patch.object(desktop, 'front_window', return_value=(9, 2)):
            desktop.Desktop.lift(mac, (9, 2))
        self.assertEqual(calls, [('keyboard', (9, 2)), ('top', (9, 2), True), ('back', (8, 3))])
        self.assertFalse(mac.lifting)

    def test_the_first_keys_of_a_task_go_to_the_window_on_top_when_its_app_is_in_front(self):
        from engine import desktop
        for begun, front, want in ((False, 1, (1, 2)), (False, 7, None), (True, 1, None)):
            async def listen():
                pass
            mac = SimpleNamespace(begun=begun, typing=None, listen=listen, session=lambda window: window, cua=SimpleNamespace(cua_front_app=lambda: front))
            with (patch.object(desktop, 'front_window', return_value=(1, 2)), patch.object(desktop, 'spotlight', return_value=None),
                  patch.object(desktop.time, 'monotonic', side_effect=itertools.count())):
                if want:
                    self.assertEqual(asyncio.run(desktop.Desktop.keys(mac)), want)
                else:
                    with self.assertRaises(desktop.Error):
                        asyncio.run(desktop.Desktop.keys(mac))
            self.assertTrue(mac.begun)

    def test_a_press_does_not_reach_another_window_that_came_there_while_its_own_was_put_on_top(self):
        from engine import desktop
        for after, pressed in (((1, 2), True), ((3, 4), False)):
            calls, found = [], iter((((1, 2), .5, .5), (after, .5, .5)))
            mac = SimpleNamespace(target=lambda: next(found), unnoticed=lambda window: None, lift=lambda window: calls.append('lift'),
                                  point=lambda *args: calls.append(args), soon=None)
            with (patch.object(desktop, 'is_system', return_value=False), patch.object(desktop, 'covered', return_value=True),
                  patch.object(desktop, 'is_browser', return_value=False)):
                if pressed:
                    desktop.Desktop.press_button(mac, 0)
                    self.assertEqual(calls, ['lift', (desktop.PRESS, 0, ((1, 2), .5, .5))])
                else:
                    with self.assertRaises(desktop.Error):
                        desktop.Desktop.press_button(mac, 0)
                    self.assertEqual(calls, ['lift'])

    def test_a_press_in_a_browser_does_not_reach_another_window_that_came_there_before_it_was_sent(self):
        from engine import desktop
        own, other, user = ((1, 2), .5, .5), ((3, 4), .1, .1), (8, 9)
        press = desktop.REAL[0][desktop.PRESS]
        for there in own, other:
            under, sent, posted, fronts = [own], [], [], []
            mac = SimpleNamespace(at=(50, 50), borrowed=None, soon=None, typing=None, target=lambda: under[0], unnoticed=lambda window: None,
                                  count=lambda button: None, post=lambda kind, button: posted.append(kind), turn=asyncio.Lock(),
                                  point=lambda *args: sent.append(args), lifting=False, cua=SimpleNamespace(
                                      cua_front=lambda *window: fronts.append(window), cua_front_app=lambda: (fronts or [user])[-1][0]))
            mac.borrow, mac.bring = lambda: desktop.Desktop.borrow(mac), lambda window: desktop.Desktop.bring(mac, window)
            with (patch.object(desktop, 'is_system', return_value=False), patch.object(desktop, 'covered', return_value=False),
                  patch.object(desktop, 'is_browser', return_value=True),
                  patch.object(desktop, 'window_of', side_effect=lambda process: (fronts or [user])[-1])):
                desktop.Desktop.press_button(mac, 0)
                under[0] = there
                desktop.Desktop.lift_button(mac, 0)  # a click
                self.assertEqual(sent, [(desktop.PRESS, 0, own), (desktop.RELEASE, 0)])
                sent.clear()
                under[0] = own
                desktop.Desktop.press_button(mac, 0)
                under[0] = there
                asyncio.run(desktop.Desktop.hold(mac))  # a drag, which takes the user's pointer
                if there == own:
                    self.assertEqual((posted[-1], mac.borrowed[2], mac.soon), (press, user, None))
                    continue
                self.assertEqual((posted, mac.borrowed, fronts), ([], None, [own[0], user]))
                with self.assertRaises(desktop.Error):
                    desktop.Desktop.go(mac, (60, 50))  # the model hears of it with its next command
                desktop.Desktop.lift_button(mac, 0)
                self.assertEqual((posted, sent), ([], [(desktop.RELEASE, 0)]))

    def test_the_browser_is_not_taken_for_the_user_s_app_while_a_line_is_drawn_in_it(self):
        from engine import desktop
        own, user = (1, 2), (8, 9)
        front, asked = [user], []

        def bring(*window):
            front.append(front[-1])  # macOS takes a moment
            front.append(window)
        mac = SimpleNamespace(at=(50, 50), borrowed=None, lifting=False, soon=(0, (own, .5, .5)), typing=None, target=lambda: (own, .5, .5),
                              count=lambda button: None, post=lambda kind, button: None)

        def front_app():
            asked.append(bool(mac.borrowed or mac.lifting or mac.soon))  # whether `keep` stands still
            return (front.pop(0) if len(front) > 1 else front[0])[0]
        mac.cua = SimpleNamespace(cua_front=bring, cua_front_app=front_app)
        mac.bring = lambda window: desktop.Desktop.bring(mac, window)
        with (patch.object(desktop, 'is_system', return_value=False), patch.object(desktop.Quartz, 'CGWarpMouseCursorPosition'),
              patch.object(desktop, 'front_window', return_value=own),  # it lies on top, and the user still works in the other
              patch.object(desktop, 'window_of', side_effect=lambda process: {1: own, 8: user}[process])):
            desktop.Desktop.borrow(mac)
            self.assertEqual((front, mac.borrowed[2], mac.lifting), ([own], user, False))
            desktop.Desktop.give_back(mac)
            self.assertEqual((front, mac.borrowed), ([user], None))
            mac.soon, mac.target = (0, (own, .5, .5)), lambda: ((3, 4), .5, .5)
            with self.assertRaises(desktop.Error):
                desktop.Desktop.borrow(mac)
            self.assertEqual((front, mac.borrowed, mac.lifting), ([user], None, False))
        self.assertTrue(len(asked) > 7 and all(asked), asked)

    def test_a_second_click_is_not_taken_for_a_drag_by_the_timer_of_the_first(self):
        from engine import desktop
        at = []

        async def clicks():
            mac = SimpleNamespace(soon=(0, object()), turn=asyncio.Lock())
            mac.borrow = lambda: at.append(time.monotonic()-pressed) or setattr(mac, 'soon', None)
            first = asyncio.create_task(desktop.Desktop.hold(mac))
            await asyncio.sleep(desktop.CLICK_S/3)
            mac.soon = None  # released
            await asyncio.sleep(desktop.CLICK_S/3)
            mac.soon, pressed = (0, object()), time.monotonic()
            await asyncio.gather(first, desktop.Desktop.hold(mac))
        asyncio.run(clicks())
        self.assertEqual(len(at), 1)
        self.assertGreaterEqual(at[0], desktop.CLICK_S*.95)  # only once the second one is held that long itself

    def test_keys_stop_when_the_user_chose_another_window_of_the_same_app(self):
        from engine import desktop
        own, other, sent, chosen = (1, 2), (1, 3), [], []
        mac = SimpleNamespace(typing=own, begun=True, switched=False, unheard=False, away=False, taken=None, held=None, inner={}, modifiers=0, pressed=(None, (0, 0), 0, 1),
                              posted=0, acted=-100, borrowed=None, lifting=False, soon=None, target=lambda: (own, .5, .5),
                              session=lambda window: 1, at=(50, 50), count=lambda button: desktop.Desktop.count(mac, button), did=lambda code: None,
                              select=chosen.append, cua=SimpleNamespace(cua_front_app=lambda: 1, cua_clicks=lambda *_: None, cua_pointer=lambda *_: 0,
                                                  cua_text=lambda session, text: sent.append(text.decode()) or 0,
                                                  cua_key=lambda session, name, down, modifiers: sent.append((name.decode(), down)) or 0))
        mac.keys, mac.listen, mac.stay = (lambda: desktop.Desktop.keys(mac)), (lambda: desktop.Desktop.listen(mac)), (lambda: desktop.Desktop.stay(mac))

        def user(top, ago):
            windows = [dict(kCGWindowOwnerPID=w[0], kCGWindowNumber=w[1], kCGWindowLayer=0) for w in (top, own, other)]
            ends = iter((False, True))
            mac.closed = SimpleNamespace(wait=lambda _: next(ends))
            with patch.object(desktop, 'Quartz') as quartz:
                quartz.CGEventSourceSecondsSinceLastEventType.return_value = ago
                quartz.CGEventSourceFlagsState.return_value, quartz.kCGEventFlagMaskCommand = 0, 1
                quartz.CGWindowListCopyWindowInfo.return_value = windows
                desktop.Desktop.keep(mac)

        def typed():
            with patch.object(desktop, 'visible', return_value=True):
                asyncio.run(desktop.Desktop.type(mac, 'a'))
        with patch.object(desktop, 'inside', side_effect=lambda window: window), patch.object(desktop, 'is_system', return_value=False):
            user(own, 0)  # clicked in the window itself
            typed()
            user(other, 10)  # no click of the user: the engine's own keys opened it, and the next ones are meant for it
            typed()
            self.assertEqual(sent, ['a', 'a'])
            user(other, 0)
            with self.assertRaises(desktop.Error):
                typed()
            with patch.object(desktop, 'visible', return_value=True):
                with self.assertRaises(desktop.Error):
                    asyncio.run(desktop.Desktop.key(mac, 'a', True))
                self.assertEqual(sent, ['a', 'a'])
                asyncio.run(desktop.Desktop.key(mac, 'a', False))  # a key that is down can always go up
            self.assertEqual((sent[2:], chosen), ([('a', False)], []))  # and the user's window keeps the user's keys
            desktop.Desktop.point(mac, desktop.PRESS)  # a press chooses the window again, as a person's does
            typed()
            user(other, .5)  # from before that press
            typed()
            self.assertEqual((sent[3:], chosen), (['a', 'a'], [own]))

    def test_a_scroll_tells_the_window_first_where_the_pointer_is(self):
        from engine import desktop
        sent, under = [], iter((((1, 2), .5, .4), ((3, 4), .1, .1)))  # another window comes under the pointer meanwhile
        library = SimpleNamespace(cua_scroll=lambda window, *given: sent.append(('scroll', window, *given)) or 0,
                                  cua_pointer=lambda window, phase, button, modifiers, x, y: sent.append((phase, window, x, y)) or 0)
        mac = SimpleNamespace(cua=library, inner={}, held=None, taken=None, modifiers=0, target=lambda: next(under), session=lambda window: window,
                              did=lambda code: None)
        mac.point = lambda *given, **named: desktop.Desktop.point(mac, *given, **named)
        with (patch.object(desktop, 'inside', side_effect=lambda window: window), patch.object(desktop, 'is_system', return_value=False),
              patch.object(desktop, 'is_browser', return_value=False)):
            asyncio.run(desktop.Desktop.wheel(mac, 0, 300))
        self.assertEqual(sent, [(desktop.MOVE, (1, 2), .5, .4), ('scroll', (1, 2), .5, .4, 300, 0)])

    def test_a_window_that_lost_the_keyboard_to_the_field_is_selected_anew_once_for_a_press_or_a_key(self):
        from engine import desktop
        window, sent = (7, 2), []
        library = SimpleNamespace(cua_front_app=lambda: 7, cua_select=lambda *_: sent.append('select') or True,
                                  cua_again=lambda *_: sent.append('again') or True, cua_wake=lambda *_: True, cua_clicks=lambda *_: None,
                                  cua_pointer=lambda session, phase, *_: phase == desktop.PRESS and sent.append('press') or 0,
                                  cua_scroll=lambda *_: sent.append('scroll') or 0, cua_text=lambda session, text: sent.append(text.decode()) or 0)

        class Mac(desktop.Desktop):
            def __init__(self):
                self.cua, self.typing, self.begun, self.held, self.inner, self.at, self.modifiers = library, window, True, None, {}, (5, 5), 0
                self.switched = self.unheard = self.away = False
                self.pressed, self.taken = (None, (0, 0), 0, 1), None
                self.target, self.session, self.did = lambda: (window, .5, .5), lambda window: 1, lambda code: None

        ways = dict(press=lambda mac: mac.point(desktop.PRESS), scroll=lambda mac: asyncio.run(mac.wheel(0, 300)), a=lambda mac: asyncio.run(mac.type('a')))
        with (patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=[dict(kCGWindowLayer=0, kCGWindowBounds=dict(X=0, Y=0))]),
              patch.object(desktop, 'inside', side_effect=lambda window: window), patch.object(desktop, 'is_system', return_value=False),
              patch.object(desktop, 'is_browser', return_value=False), patch.object(desktop, 'visible', return_value=True)):
            for name, do in ways.items():
                for events, wanted in (((True,), ['again'][name == 'scroll':]+[name, name]), ((True, False), [name, name]), ((), [name, name])):
                    with self.subTest(name, events=events):
                        mac = Mac()
                        for has in events:
                            mac.field(has)
                        sent.clear()
                        do(mac)
                        do(mac)
                        self.assertEqual((sent, mac.typing), (wanted, window))

    def test_an_app_that_floats_above_the_menus_is_not_the_system(self):
        from engine import desktop
        layers = {-2147483603: True, 0: False, 3: False, 20: True, 24: True, 101: True, 104: False}  # desktop to Skydive's field
        for layer, system in layers.items():
            with patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=[dict(kCGWindowLayer=layer)]):
                self.assertEqual(desktop.is_system((1, 2)), system, layer)

    def test_the_eraser_and_the_cards(self):
        from engine import ink
        line = dict(tool='pen', points=[(0, 0), (100, 0)], size=6, color=(1, 0, 0, 1))
        word = lambda y, x=10, **kw: dict(dict(tool='text', at=(x, y), box=(80, 30), size=28, card=(1, 1, 1, 1)), **kw)
        rub = lambda *points: dict(tool='eraser', points=points, size=20)
        self.assertTrue(ink.touches(rub((50, -50), (50, 50)), line))
        self.assertTrue(ink.touches(rub((50, 12)), line))
        self.assertFalse(ink.touches(rub((50, 40), (90, 40)), line))
        self.assertTrue(ink.touches(rub((20, 110)), word(100)))
        self.assertTrue(ink.touches(rub((0, 115), (200, 115)), word(100)))
        self.assertFalse(ink.touches(rub((0, 200), (200, 200)), word(100)))
        self.assertEqual(len(ink.cards([word(100), word(145), word(300), word(145, x=200), word(190, card=None)])), 3)

    def test_what_one_x_closes(self):
        from engine import ink
        word = lambda y, x=100, card=(1, 1, 1, 1): dict(tool='text', points=[(x, y)], at=(x, y), box=(80, 30), size=28, card=card)
        pen = lambda *points: dict(tool='pen', points=points, size=6, color=(1, 0, 0, 1))
        items = [word(145), word(100), word(190), word(400), word(450, card=None), pen((0, 600), (50, 600)), pen((40, 590), (50, 600), (40, 610)),
                 pen((300, 600), (350, 600)), pen((0, 0), (900, 0), (900, 900), (0, 900))]
        self.assertEqual(sorted(len(g) for g in ink.together(items)), [1, 1, 1, 1, 2, 3])
        groups = ink.together(items)
        self.assertEqual(len(ink.pointed(groups, 120, 160)), 3)
        self.assertEqual(ink.pointed(groups, 320, 600), [items[7]])
        self.assertEqual(ink.pointed(groups, 600, 300), [items[8]])
        self.assertIsNone(ink.pointed(groups, 1200, 300))

    def test_a_see_through_stroke_is_a_flat_background(self):
        from engine import ink
        pen = lambda alpha, size, *points: dict(tool='pen', points=points, size=size, color=(1, 1, 1, alpha))
        rub = lambda *points: dict(tool='eraser', points=points, size=10)
        ground, mouth, far = pen(.8, 480, (600, 300), (600, 700)), pen(1, 6, (540, 600), (600, 630), (680, 610)), pen(1, 6, (600, 200), (620, 200))
        self.assertEqual(ink.bounds([ground]), (360, 300, 840, 700))
        items = [ground, mouth, far]
        self.assertEqual(ink.erased(rub((600, 620), (610, 622)), items), [ground, far])  # only what is on it
        self.assertEqual(ink.erased(rub((400, 350)), items), [mouth, far])
        self.assertEqual(ink.erased(rub((600, 250)), items), items)  # past its flat end
        self.assertEqual(ink.erased(rub((600, 200)), items), [ground, mouth])
        self.assertEqual(sorted(len(g) for g in ink.together(items)), [1, 2])

    def test_a_figure_in_a_clear_window_is_noticed(self):
        from engine import desktop
        window = lambda pid, layer: dict(kCGWindowOwnerPID=pid, kCGWindowNumber=pid*10, kCGWindowLayer=layer,
                                         kCGWindowBounds=dict(X=0, Y=0, Width=500, Height=500))
        pet, app = window(7, 3), window(8, 0)
        for windows, at, drawn, browser, found in (
                ([pet, app], (50, 50), True, True, (7, 70)), ([pet, app], (50, 50), False, True, None),  # its clear part
                ([pet, app], (50, 50), True, False, None), ([pet, app], (600, 50), True, True, None),
                ([app, pet], (50, 50), True, True, None)):  # behind the app
            with patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=windows), \
                    patch.object(desktop, 'is_browser', return_value=browser), patch.object(desktop, 'shows', return_value=drawn):
                self.assertEqual(desktop.Desktop.unnoticed(SimpleNamespace(at=at), (8, 80)), found)

    def test_a_save_panel_takes_its_input_in_the_process_that_draws_it(self):
        from engine import desktop
        window = lambda pid, number, width, shown: dict(kCGWindowOwnerPID=pid, kCGWindowNumber=number, kCGWindowIsOnscreen=shown,
                                                        kCGWindowBounds=dict(X=0, Y=0, Width=width, Height=200))
        every = [window(1, 10, 370, True), window(1, 11, 900, True), window(2, 20, 370, False), window(3, 30, 900, False),
                 window(3, 31, 370, False)]
        with patch.object(desktop.Quartz, 'CGWindowListCopyWindowInfo', return_value=every), \
                patch.object(desktop, 'program', lambda pid: desktop.PANELS if pid == 3 else 'other'):
            self.assertEqual(desktop.inside((1, 10)), (3, 31))
            every[3]['kCGWindowOwnerPID'] = 2  # the same size alone is not enough
            self.assertEqual(desktop.inside((1, 11)), (1, 11))


if __name__ == '__main__':
    unittest.main()
