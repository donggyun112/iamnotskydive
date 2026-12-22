import json
import unittest
from unittest.mock import patch

from observation_boundary import split_joined_observation
from parallel_dsl import Lines

MAC_OBSERVATION = ('{"visible":"Paint application is open with a blank white canvas. The tool palette '
                   'is on the left side. The rectangle tool is visible in the left column, fourth row '
                   'down.","criteria":[],"future":["Select rectangle tool","Draw house walls",'
                   '"Draw triangular roof","Draw chimney","Draw door with handle",'
                   '"Draw windows with cross bars","Verify final drawing"]}')

@patch.dict('os.environ', {'INPUT_CONTRACT':'skydive','COMMAND_JSONL':'0',
                           'QWEN_DSL':'1','QWEN_OBSERVE':'1','QWEN_INTENT':'0'})
class ObservationBoundaryTest(unittest.TestCase):
    def test_joined_and_newline_in_live_hybrid_parser(self):
        expected = [dict(json.loads(MAC_OBSERVATION), action='observe'),
                    dict(action='move', x=38, y=437), dict(action='click')]
        for separator in ('','\n'):
            wire = MAC_OBSERVATION + separator + 'move38,437\nclick\n'
            for i in range(len(wire)+1):
                with self.subTest(separator=repr(separator),split=i):
                    parser = Lines()
                    self.assertTrue(parser.hybrid)
                    self.assertEqual([*parser.feed(wire[:i]), *parser.feed(wire[i:])], expected)
                    parser.finish()

    def test_invalid_observation_or_command_is_not_rescued(self):
        for wire in (MAC_OBSERVATION[:-1]+'click\n',
                     '{"future":[1]}click\n',
                     MAC_OBSERVATION+'move1000,437\n',
                     MAC_OBSERVATION+'{"action":"click"}\n',
                     MAC_OBSERVATION+'not-a-command\n'):
            with self.subTest(wire=wire[-45:]), self.assertRaises(ValueError):
                parser = Lines()
                list(parser.feed(wire))
                parser.finish()

    def test_partial_suffix_waits_and_json_string_is_preserved(self):
        obs = dict(visible='한글 } "영역"', criteria=[], future=[])
        wire = json.dumps(obs, ensure_ascii=False)
        self.assertEqual(split_joined_observation(wire), (wire, None))
        parser = Lines()
        self.assertEqual(list(parser.feed(wire+'move38,')), [])
        self.assertEqual(list(parser.feed('437\n')),
                         [dict(obs, action='observe'), dict(action='move',x=38,y=437)])
        parser.finish()

    def test_pretty_json_after_actual_truncated_prefix(self):
        obs = json.loads(MAC_OBSERVATION)
        wire = json.dumps(obs, indent=2) + 'move38,437\nclick\n'
        self.assertTrue(wire.startswith('{\n  "visible":'))
        for i in range(len(wire)+1):
            with self.subTest(split=i):
                parser = Lines()
                self.assertEqual([*parser.feed(wire[:i]), *parser.feed(wire[i:])],
                    [dict(obs, action='observe'), dict(action='move', x=38, y=437), dict(action='click')])
                parser.finish()

    def test_unfinished_mismatched_and_overlong_are_not_dispatched(self):
        parser = Lines()
        self.assertEqual(list(parser.feed('{\n  "visible":')), [])
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            parser.finish()
        for malformed in ('{\n "future":[]}\nno-such-command\n', '{\n "future":]}\n',
                          '{\n' + ('"name": 0,\n'*65)):
            with self.subTest(sample=malformed[:55]), self.assertRaises(ValueError):
                list(Lines().feed(malformed))
