import unittest

from engine.commands import BUTTONS, FORMAT, HOLDS, KEYS, Lines, playwright_key
from engine.conversation import SYSTEM


def read(*chunks, size=(1024, 660)):
    lines = Lines(size)
    return [act for chunk in chunks for act in lines.feed(chunk)], lines


class Commands(unittest.TestCase):
    def test_a_command_is_complete_with_its_line(self):
        acts, lines = read('move12,', '34\ncli')
        self.assertEqual(acts, [dict(action='move', x=12, y=34, size=(1024, 660))])
        self.assertEqual(list(lines.feed('ck\n')), [dict(action='click')])
        self.assertEqual(lines.line, 'click')

    def test_every_command(self):
        text = 'move5,6\ndrag\ndrag right\nrelease\nhold shift\nkey ENTER\ntext a b\nscroll -900\nsleep\nsleep12.5\nwait 2500\ninspect\n'
        self.assertEqual([(a['action'], a.get('value', a.get('button'))) for a in read(text)[0]], [
            ('move', None), ('drag', 'left'), ('drag', 'right'), ('release', None), ('hold', 'Shift'), ('key', 'Enter'),
            ('text', 'a b'), ('scroll', -800), ('sleep', 32), ('sleep', 12.5), ('wait', 2500), ('inspect', None)])

    def test_the_screen_is_described_after_the_commands(self):
        acts, lines = read('move1,2\nclick\nplan search first\nscreen A list, Play at (1,2)\n')
        self.assertEqual(([a['action'] for a in acts], lines.notes), (['move', 'click'], {'plan', 'screen'}))
        self.assertEqual(read('screen It plays\n')[1].notes, {'screen'})
        for text in ('click\nscreen A list\nclick\n', 'screen a\nscreen b\n', 'screen\n', 'screen a\nhistory items\n'):
            with self.assertRaises(ValueError):
                read(text)

    def test_one_character(self):
        self.assertEqual([(a['action'], a['value']) for a in read('hold Meta\npress r\nrelease\npress A\nhold w\nkey pagedown\n')[0] if 'value' in a],
                         [('hold', 'Meta'), ('key', 'r'), ('key', 'A'), ('hold', 'w'), ('key', 'PageDown')])

    def test_the_pointer_stops_at_the_edge(self):
        self.assertEqual([(a['x'], a['y']) for a in read('move9999,9999\nmoveX3,4\nmove 5 6\n')[0]], [(1023, 659), (3, 4), (5, 6)])

    def test_anything_else_is_an_error(self):
        for line in ('move12', 'move-1,2', 'click 1,2', 'drag 1,2 3,4', 'drag up', 'path linear 1,2 3,4', 'inspect 3,4', 'hold xy', 'press', 'press Enter',
                     'key F5', 'key c', 'scroll up', 'sleep99999', 'wait soon', 'Clicking now', '{"action":"click"}', 'done',
                     'memo write ../x y', 'memo read a b', 'history item x', 'release all', 'text'):
            with self.subTest(line), self.assertRaises(ValueError):
                read(line+'\n')

    def test_what_may_follow_what(self):
        for text in ('click\ndone all there\n', 'click\nmemo list\n', 'plan a\nmemo list\n', 'click\nplan a\nclick\n', 'wait\nclick\n',
                     'plan a\nplan b\n', 'done a\nclick\n', 'click\nwait\n'):
            with self.subTest(text), self.assertRaises(ValueError):
                read(text)
        acts, lines = read('plan first\nclick\n')
        self.assertTrue(acts and lines.notes == {'plan'})
        self.assertEqual(read('plan a\ndone it shows 10\n')[1].last, dict(action='done', value='it shows 10'))
        self.assertEqual(read('history item 3\n')[1].last, dict(action='history', verb='item', text='3'))
        self.assertEqual(read('memo write a b c\n')[1].last, dict(action='memo', verb='write', name='a', text='b c'))

    def test_the_prompt_offers_what_is_accepted(self):
        prompt = SYSTEM['content']
        self.assertTrue(prompt.startswith(FORMAT))
        self.assertIn('one of: '+', '.join(KEYS)+'.', prompt)
        self.assertIn('until release: '+', '.join(HOLDS)+'.', prompt)
        self.assertIn(', '.join('drag '+b for b in BUTTONS), prompt)
        self.assertTrue(prompt.isascii())

    def test_the_clipboard_is_out_of_reach(self):
        # It is the user's own, and every screen goes to the model.
        self.assertFalse([k for k in KEYS+HOLDS if k.lower().split('+')[-1] in ('c', 'v', 'x', 'insert')])

    def test_shortcuts_use_command_on_a_mac(self):
        self.assertEqual([playwright_key(k) for k in ('Enter', 'ctrl+z', 'ctrl+shift+z')],
                         ['Enter', 'ControlOrMeta+z', 'ControlOrMeta+Shift+z'])


if __name__ == '__main__':
    unittest.main()
