import os
import runpy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LaunchTest(unittest.TestCase):
    def test_house1206_uses_original_engine(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            launch = Path(shutil.copy(root / 'launch.py', tmp))
            (launch.parent / 'versions').symlink_to(root / 'versions')
            app = launch.parent / 'apps/jspaint'
            app.mkdir(parents=True)
            (app / 'index.html').touch()
            with patch.object(sys, 'argv', ['launch.py', 'house1206']), \
                    patch.dict(os.environ, DOT_ENV=str(launch)), \
                    patch('os.execvp', side_effect=SystemExit) as execute:
                with self.assertRaises(SystemExit):
                    runpy.run_path(str(launch))
                    self.assertEqual(os.environ['INPUT_CONTRACT'], 'skydive')
                    self.assertEqual(os.environ['PARALLEL_DSL'], '1')
            run = launch.resolve().parent / 'runs/house1206'
            execute.assert_called_once_with('sh', ['sh', str(run / 'house1206.sh'), '1206'])
            self.assertTrue((run / 'apps/paint').samefile(app))
            for name in ('house1206.sh', 'house1206.py', 'code/watch.py', 'recorded.json'):
                self.assertTrue((run / name).samefile(root / 'versions/1206' / name))

    def test_profiles(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            launch = Path(shutil.copy(root / 'launch.py', tmp))
            (launch.parent / 'apps').mkdir()
            key = Path(tmp) / 'test.env'
            key.touch()
            board=launch.parent/'apps/jspaint/index.html'
            board.parent.mkdir()
            board.touch()
            for game, flag, dsl, cap in [
                ('pulse', [], '1', '63'), ('square', [], '0', '45'),
                ('square', ['--dsl'], '1', '45'), ('pong', [], '0', '65'),
                ('bricks', [], '0', '0'), ('sudoku', ['--json'], '0', '45'),
                ('paint', [], '0', '90'), ('sudoku', [], '0', '45'),
                ('jspaint', [], '0', '120'),
                ('pulse', ['--json'], '0', '63'), ('paint', ['--dsl'], '1', '90'),
            ]:
                with self.subTest(game=game, flag=flag), patch.object(sys, 'argv', ['launch.py', game, *flag]), \
                        patch.dict(os.environ, DOT_ENV=str(key)), patch('subprocess.run') as run:
                    run.return_value.returncode = 0
                    with self.assertRaises(SystemExit) as exit:
                        runpy.run_path(str(launch))
                    self.assertEqual(exit.exception.code, 0)
                    env = run.call_args.kwargs['env']
                    self.assertEqual((env['SINGLE_DSL'], env['CAP']), (dsl, cap))
                    if not flag and game in ('square','sudoku','bricks','pong'):
                        self.assertEqual((env['VER'], env['PARALLEL_DSL'], env['INPUT_CONTRACT']), ('1206','1','skydive'))
                    self.assertTrue((root / 'goals' / game).is_file())
                    app_root=launch.parent if game=='jspaint' else root
                    self.assertTrue((app_root / 'apps' / game / 'index.html').is_file())
