import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless(sys.platform == 'darwin', 'only on a Mac')
class Clicks(unittest.TestCase):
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
