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


if __name__ == '__main__':
    unittest.main()
