import unittest

from engine.pace import MOST, SHORTEST, Pace
from engine.screen import Changes
from tests.fakes import frame, jpg, session


def play(changes, step=.05, prepare=lambda s: None):
    """The pace after captures with this many changed pixels each."""
    s, pace = session(), Pace()
    prepare(s)
    for n, pixels in enumerate(changes, 1):
        frame(s, n, pixels, at=s.started+n*step)
        pace.update(s)
    s.trace.close()
    return pace


class Tracking(unittest.TestCase):
    def test_starts_soon_and_ends_after_stillness(self):
        self.assertTrue(play([0]*5+[50]*21).tracking)
        self.assertTrue(play([50]*22+[0]*15).tracking)
        self.assertFalse(play([50]*22+[0]*25).tracking)

    def test_things_that_appear_one_by_one_are_not_motion_for_long(self):
        one_by_one = ([50]*4+[0]*14)*3
        self.assertTrue(play([50]*22+one_by_one[:30]).tracking)
        self.assertFalse(play([50]*22+one_by_one).tracking)
        self.assertTrue(play([50]*22+([50]*3+[0]*2)*20).tracking)

    def test_sliding_to_another_desktop_is_not_motion(self):
        self.assertFalse(play([0]*20+[400_000]*12+[0]*20).tracking)
        self.assertFalse(play([0]*20+[400_000]*12).tracking)

    def test_still_and_blinking_screens(self):
        self.assertFalse(play([0]*60).tracking)
        self.assertFalse(play(([50]+[0]*9)*6).tracking)

    def test_our_own_input_is_not_motion(self):
        def clicking(s):
            s.history.append(dict(action='click', status='in flight'))
        self.assertFalse(play([50]*40, prepare=clicking).tracking)

    def test_rests_until_something_changes(self):
        pace = play([0]*5)
        pace.replied(acted=False)
        self.assertTrue(pace.resting(asked_at=pace.changed_at))
        self.assertFalse(pace.resting(asked_at=pace.changed_at-1))
        pace.replied(acted=True)
        self.assertFalse(pace.resting(asked_at=pace.changed_at))


class News(unittest.TestCase):
    def test_a_scene_that_changed_by_itself_and_came_to_rest(self):
        for major, later, own, last, news in ((2, .15, False, 1, True), (2, .05, False, 1, False), (0, .15, False, 1, False),
                                              (2, .15, True, 1, True), (2, .15, False, 2, False)):
            s = session()
            self.addCleanup(s.trace.close)
            if own:
                s.history.append(dict(action='click', end_ms=s.ms(s.started+.95)))
                s.finished = 1
            for n, at in ((1, 0), (2, 1), (3, 1+later)):
                frame(s, n, at=s.started+at)
            s.last_major = major
            self.assertEqual(Pace().news(s, last), news)

    def test_the_effect_of_an_input_is_news_while_other_things_change(self):
        s = session()
        self.addCleanup(s.trace.close)
        for n in range(1, 6):
            frame(s, n, 1700, at=s.started+n*.05)
        s.last_major = 5
        self.assertFalse(Pace().news(s, 1))
        s.effect = 2
        self.assertTrue(Pace().news(s, 1))
        self.assertFalse(Pace().news(s, 2))


class Interval(unittest.TestCase):
    def at(self, *speeds, delay=750, onsets=()):
        pace = Pace()
        pace.tracking, pace.delay_ms = True, delay
        pace.speeds.extend(enumerate(speeds))
        pace.onsets.extend(onsets)
        return pace

    def test_follows_the_fastest_thing(self):
        self.assertEqual(self.at().interval(), .75)  # nothing seen moving yet: one whole reply apart
        self.assertAlmostEqual(self.at(*[.3]*16).interval(), .5)
        self.assertAlmostEqual(self.at(*[.1]*15, .3).interval(), .5)
        self.assertEqual(self.at(*[2]*16).interval(), SHORTEST)
        self.assertEqual(self.at(*[.01]*16).interval(), .75)  # at the slowest one whole reply apart

    def test_what_changes_without_going_anywhere_does_not_overlap(self):
        for speeds, onsets, overlapping in (((), (), False), ((0, .07, 0), (), False), ((0, .6, 0), (), True), ((), (0, 1.2, 2.4, 3.6), True)):
            pace = self.at(*speeds, onsets=onsets)
            self.assertEqual(pace.overlapping, overlapping, (speeds, onsets))
            self.assertEqual(pace.input_limit() < MOST, overlapping)

    def test_follows_new_events(self):
        self.assertAlmostEqual(self.at(*[0]*16, onsets=[0, 1.2, 2.4, 3.6, 6]).interval(), .45)

    def test_closer_requests_are_smaller(self):
        pace = self.at(*[2]*16)
        self.assertEqual(pace.input_limit(), 15_000)
        pace.tracking = False
        self.assertEqual(pace.input_limit(), MOST)

    def test_a_new_event_stands_out_from_steady_motion(self):
        self.assertEqual(len(play([50]*20).onsets), 0)
        self.assertEqual(len(play(([50]*10+[400]*2)*3).onsets), 3)

    def test_speed_is_measured_from_the_pictures(self):
        s, pace = session(), Pace()
        for n in range(8):
            frame(s, n, at=n*.05, picture=jpg(200+n*20))  # 400 pixels of 1376 in a second
        pace.measure(list(s.frames))
        s.trace.close()
        self.assertAlmostEqual(pace.speeds[-1][1], 400/1376, delta=.03)


class Scene(unittest.TestCase):
    IDLE = dict(cursor=(10, 10), pressed=False, running=False, finished=0)

    def test_what_changed(self):
        changes = Changes()
        self.assertEqual(changes.compare(jpg(), self.IDLE, self.IDLE), (0, False))
        self.assertEqual(changes.compare(jpg(), self.IDLE, self.IDLE), (0, False))
        pixels, major = changes.compare(jpg(300), self.IDLE, self.IDLE)
        self.assertAlmostEqual(pixels, 3600, delta=400)
        self.assertTrue(major)


if __name__ == '__main__':
    unittest.main()
