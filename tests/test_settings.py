import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from engine import login, settings, terra


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.keys = {}
        for patch in (mock.patch.object(settings, 'FILE', self.folder/'settings.json'), mock.patch.object(login, 'FILE', self.folder/'chatgpt.json'),
                      mock.patch.object(terra, 'kept', self.keys.get), mock.patch.object(settings, 'has', self.keys.__contains__),
                      mock.patch.dict('os.environ', clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_each_mode(self):
        self.assertEqual(settings.options(), dict(agent=None, model=None, plan=False))  # nothing was chosen yet
        settings.save(model='claude-haiku-5-5')
        self.assertEqual(settings.options(), dict(agent=None, model='claude-haiku-5-5', plan=False))
        settings.save(mode='plan')
        self.assertEqual(settings.options(), dict(agent=None, model=terra.MODEL, plan=True))
        settings.save(plan_model='gpt-6.3-astra')
        self.assertEqual((settings.options()['model'], settings.names(settings.load())), ('gpt-6.3-astra', ('ChatGPT plan', 'GPT-6.3 Astra')))
        settings.save(mode='agent', agent='codex', agent_models=dict(claude='opus'))
        self.assertEqual(settings.options(), dict(agent='codex', model=None, plan=False))  # not the model of the other one

    def test_a_broken_file_or_unknown_choice(self):
        for text in ('', '[]', '{"mode": "x", "model": "gone", "agent_models": 3, "plan_model": 4, "color": [1]}'):
            settings.FILE.write_text(text)
            self.assertEqual(settings.load(), settings.FIRST)

    def test_the_colour_is_for_the_field_and_the_pointer(self):
        from engine import bar, desktop
        seen = []
        part = SimpleNamespace(layer=lambda: SimpleNamespace(setBorderColor_=seen.append), paint_=seen.append, setTintColor_=seen.append)
        for name in (None, 'teal'):
            if name:
                settings.save(color=name)
            self.assertEqual(settings.color(), settings.COLORS[name or 'pink'])
            bar.Bar.paint(SimpleNamespace(ring=part, flower=part, back=part))
            with mock.patch.object(desktop, 'NSWindow') as window:  # not on the user's screen
                window.alloc().initWithContentRect_styleMask_backing_defer_().backingScaleFactor.return_value = 2
                arrow = desktop.Arrow(100, 100)
            found = [desktop.Quartz.CGColorGetComponents(getattr(c, 'CGColor', lambda: c)())[0:3] for c in (*seen, arrow.color)]
            for one in found:
                for ours, theirs in zip(one, settings.color(), strict=True):
                    self.assertAlmostEqual(ours, theirs, 3)
            self.assertEqual(len(found), 4)
            seen.clear()

    def test_missing(self):
        self.assertIn('OpenAI', settings.missing())
        self.keys['OPENAI_API_KEY'] = 'sk-x'
        self.assertEqual(settings.missing(), '')
        settings.save(model='claude-opus-5-6')
        self.assertIn('Anthropic', settings.missing())
        settings.save(mode='plan')
        self.assertIn('Sign in', settings.missing())
        login.FILE.write_text(json.dumps(dict(active='a', accounts=dict(a=dict(email='x@example.com', refresh_token='r')))))
        self.assertEqual(settings.missing(), '')
        settings.save(mode='agent')
        with mock.patch('shutil.which', return_value=None):
            self.assertIn('not installed', settings.missing())

    def test_names(self):
        self.assertEqual(settings.names(settings.load()), ('API key', 'GPT-6.1 Terra'))
        settings.save(agent_models=dict(claude='claude-sonnet-4-6', codex='gpt-6-luna'))
        self.assertEqual([settings.names(way) for way in settings.ways()], [
            ('API key', 'GPT-6.1 Terra'), ('ChatGPT plan', 'GPT-6.1 Terra'), ('Claude Code', 'Sonnet 4.6'), ('Codex', 'GPT-6 Luna')])
        self.assertEqual(settings.names(dict(mode='api', model='claude-opus-5-5')), ('API key', 'Opus 5.5'))  # not in the menu
        self.assertEqual(settings.names(dict(mode='agent', agent='codex', model=None, agent_models=dict(codex=''))), ('Codex', 'Default model'))

    def test_the_newest_models_come_first(self):
        self.assertEqual(settings.newest(['default', 'opus', 'claude-opus-5-5', 'claude-haiku-4-5-20251001', 'claude-opus-5', 'claude-opus-5-6', 'claude-sonnet-5-6']),
                         ['claude-opus-5-6', 'claude-sonnet-5-6', 'claude-opus-5-5', 'claude-opus-5', 'claude-haiku-4-5-20251001'])
        self.assertEqual(settings.newest(['gpt-6.1-terra', 'gpt-6-luna']), ['gpt-6.1-terra', 'gpt-6-luna'])  # as Codex gives them
        self.assertEqual([settings.title(x) for x in ('claude-haiku-4-5-20251001', 'claude-opus-5', 'gpt-6-luna')], ['Haiku 4.5', 'Opus 5', 'GPT-6 Luna'])

    def test_a_key_goes_only_to_its_company(self):
        with mock.patch('urllib.request.urlopen') as opened:
            for name, value in (('OPENAI_API_KEY', 'sk-ant-x'), ('OPENAI_API_KEY', 'sk-or-x'), ('ANTHROPIC_API_KEY', 'sk-proj-x'), ('OPENAI_API_KEY', 'x')):
                self.assertIn('not an', settings.fault(name, value))
            opened.assert_not_called()
            self.assertEqual(settings.fault('ANTHROPIC_API_KEY', 'sk-ant-x'), '')
            self.assertEqual(opened.call_args[0][0].host, 'api.anthropic.com')
            self.assertEqual(settings.fault('OPENAI_API_KEY', 'sk-x'), '')
            self.assertEqual(opened.call_args[0][0].host, 'api.openai.com')
            for code, fine in ((401, False), (403, True)):
                opened.side_effect = urllib.error.HTTPError('', code, '', {}, io.BytesIO())
                self.assertEqual(settings.fault('OPENAI_API_KEY', 'sk-x') == '', fine)

    def test_records_are_only_the_sessions_of_the_app(self):
        for name in ('mac-1', 'Engine-x'):
            (self.folder/name).mkdir()
            (self.folder/name/'a').write_bytes(b'12345')
        (self.folder/'mac-link').symlink_to(self.folder/'Engine-x')
        found, size = settings.records(self.folder)
        self.assertEqual(([x.name for x in found], size), (['mac-1'], 5))


if __name__ == '__main__':
    unittest.main()
