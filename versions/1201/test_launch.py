import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class LaunchTest(unittest.TestCase):
    def test_archived_qwen(self):
        for mode,revision in [('--qwen','c007361'),('--qwen-parallel','5d9f9f8')]:
            with self.subTest(mode=mode):
                self.check_archive(mode,revision)

    def check_archive(self,mode,revision):
        root = Path(__file__).resolve().parents[2]
        if not (root / '.git').is_dir() or not shutil.which('git'):
            self.skipTest('requires Git checkout')
        with tempfile.TemporaryDirectory() as tmp:
            launch = Path(shutil.copy(root / 'launch.py', tmp))
            (launch.parent / 'versions').symlink_to(root / 'versions')
            app = launch.parent / 'apps/jspaint'
            app.mkdir(parents=True)
            (app / 'index.html').touch()
            with patch.dict(os.environ, DOT_ENV=str(launch), GIT_DIR=str(root / '.git')), \
                    patch.object(sys, 'argv', ['launch.py','house1206',mode]), \
                    patch('os.execvp', side_effect=SystemExit) as execute:
                with self.assertRaises(SystemExit):
                    runpy.run_path(str(launch))
                run = Path(execute.call_args.args[1][1]).parent
                self.assertFalse((run / 'code').is_symlink())
                expected=subprocess.check_output(['git','show',revision+':versions/1206/code/rolling.py'])
                rolling=(run / 'code/rolling.py').read_bytes()
                if mode=='--qwen':
                    self.assertIn(b'action_window.attach',rolling)
                    self.assertIn(b'action_window.observe',(run / 'code/watch.py').read_bytes())
                    self.assertTrue((run / 'code/qwen_frames.py').is_file())
                    rolling=b''.join(line for line in rolling.splitlines(True) if b'action_window.attach' not in line and b'visual_context' not in line)
                self.assertEqual(rolling,expected)
                policy=(run / 'code/operator_policy/AGENTS.md').read_text()
                self.assertEqual('## Acting in a changing scene' in policy,mode=='--qwen')
                self.assertEqual(os.environ['PARALLEL_DSL'], '0')
                self.assertEqual(os.environ['INPUT_CONTRACT'], 'legacy')
            real_run=subprocess.run
            def launch_stub(args,**kwargs):
                if args[0]=='git':return real_run(args,**kwargs)
                self.assertEqual(args[0],sys.executable)
                return subprocess.CompletedProcess(args,0)
            with patch.dict(os.environ,DOT_ENV=str(launch),GIT_DIR=str(root/'.git')), \
                    patch.object(sys,'argv',['launch.py','pong',mode]), \
                    patch('subprocess.run',side_effect=launch_stub) as start:
                with self.assertRaises(SystemExit) as exit:
                    runpy.run_path(str(launch))
                self.assertEqual(exit.exception.code,0)
                env=start.call_args.kwargs['env']
                self.assertEqual((env['ARCHIVED_QWEN'],env['VER'],env['PARALLEL_DSL'],env['CAP']),('1','1206','0','65'))
                self.assertEqual((start.call_args.kwargs['cwd']/'code/rolling.py').read_bytes(),(run/'code/rolling.py').read_bytes())

    def test_house1206_uses_original_engine(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            launch = Path(shutil.copy(root / 'launch.py', tmp))
            (launch.parent / 'versions').symlink_to(root / 'versions')
            app = launch.parent / 'apps/jspaint'
            app.mkdir(parents=True)
            (app / 'index.html').touch()
            for flags, expected in [
                ([], ('skydive','1','0')),
                (['--qwen-dsl'], ('skydive','1','1')),
            ]:
                with self.subTest(flags=flags), patch.object(sys, 'argv', ['launch.py','house1206',*flags]), \
                        patch.dict(os.environ, DOT_ENV=str(launch)), \
                        patch('os.execvp', side_effect=SystemExit) as execute:
                    os.environ.pop('INPUT_CONTRACT',None)
                    os.environ['SKYDIVE_ACCUMULATE_IMAGES']='latest'
                    os.environ['SKYDIVE_LINE_TIMEOUT']='0'
                    with self.assertRaises(SystemExit):
                        runpy.run_path(str(launch))
                    self.assertEqual(os.environ['SKYDIVE_ACCUMULATE_IMAGES'],'latest')
                    self.assertEqual(os.environ['SKYDIVE_LINE_TIMEOUT'],'0')
                    self.assertEqual(tuple(os.environ[k] for k in ('INPUT_CONTRACT','PARALLEL_DSL','QWEN_DSL')), expected)
                    run = Path(execute.call_args.args[1][1]).parent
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
                ('square', ['--qwen-dsl'], '0', '45'),
                ('pong', ['--qwen-json'], '0', '65'),
                ('pong', ['--qwen-e'], '0', '65'),
                ('paint', [], '0', '90'), ('sudoku', [], '0', '45'),
                ('jspaint', [], '0', '120'),
                ('pulse', ['--json'], '0', '63'), ('paint', ['--dsl'], '1', '90'),
            ]:
                with self.subTest(game=game, flag=flag), patch.object(sys, 'argv', ['launch.py', game, *flag]), \
                        patch.dict(os.environ, DOT_ENV=str(key)), patch('subprocess.run') as run:
                    for name in ('INPUT_CONTRACT','SKYDIVE_ACCUMULATE_IMAGES','SKYDIVE_LINE_TIMEOUT','SKYDIVE_REQUEST_OVERLAP','SKYDIVE_NO_WAIT',
                                 'SKYDIVE_REQUEST_INTERVAL_MS','SKYDIVE_HISTORY_MAX','TERRA_WS'):
                        os.environ.pop(name,None)
                    run.return_value.returncode = 0
                    with self.assertRaises(SystemExit) as exit:
                        runpy.run_path(str(launch))
                    self.assertEqual(exit.exception.code, 0)
                    env = run.call_args.kwargs['env']
                    self.assertEqual(env['QWEN_E'],str(int(flag==['--qwen-e'])))
                    self.assertEqual(env['QWEN_JSON'],str(int(flag in (['--qwen-json'],['--qwen-e']))))
                    if flag in (['--qwen-json'],['--qwen-e']):
                        self.assertEqual((env['INPUT_CONTRACT'],env['PARALLEL_DSL'],env['QWEN_DSL']),('skydive','1','0'))
                    self.assertEqual((env['SINGLE_DSL'], env['CAP']), (dsl, cap))
                    if not flag and game in ('square','sudoku','bricks','pong'):
                        self.assertEqual((env['VER'], env['PARALLEL_DSL'], env['INPUT_CONTRACT']), ('1206','1','skydive'))
                        self.assertEqual((env['SKYDIVE_ACCUMULATE_IMAGES'],env['SKYDIVE_LINE_TIMEOUT']),('latest','1'))
                        self.assertEqual([env[k] for k in ('SKYDIVE_REQUEST_OVERLAP','SKYDIVE_NO_WAIT','SKYDIVE_REQUEST_INTERVAL_MS',
                                          'SKYDIVE_HISTORY_MAX','TERRA_WS')],['1','1','250','2','1'])
                    else:
                        self.assertNotIn('SKYDIVE_ACCUMULATE_IMAGES',env)
                        self.assertNotIn('SKYDIVE_LINE_TIMEOUT',env)
                        self.assertNotIn('SKYDIVE_NO_WAIT',env)
                    if flag==['--qwen-dsl']:
                        self.assertEqual((env['VER'],env['PARALLEL_DSL'],env['QWEN_DSL'],env['COMMAND_JSONL']),('1206','1','1','0'))
                    self.assertEqual(env['ARCHIVED_QWEN'],'0')
                    self.assertTrue((root / 'goals' / game).is_file())
                    app_root=launch.parent if game=='jspaint' else root
                    self.assertTrue((app_root / 'apps' / game / 'index.html').is_file())
