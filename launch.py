from pathlib import Path
import sys,subprocess,os
root=Path(__file__).resolve().parent
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('game',choices=['pulse','sudoku','stable','move','vanish','delayed','square'])
parser.add_argument('--signal',choices=list('ABCD'),default='C')
parser.add_argument('--dsl',action='store_true',help='Run one inference at a time with short commands')
args=parser.parse_args()
os.environ['SINGLE_DSL']='1' if args.dsl else '0'
g=args.game
if not os.getenv('DOT_ENV') or not Path(os.environ['DOT_ENV']).is_file():
 parser.error('DOT_ENV 환경 변수에 LLM_API_KEY 파일 경로를 지정하세요.')
os.environ['DOT_ENV']=str(Path(os.environ['DOT_ENV']).resolve())
os.environ['SIGNAL']=str('ABCD'.index(args.signal))
d=root/'runs'/g
if d.exists():
 import time
 d=d.with_name(g+'-'+str(time.time_ns()))
d.mkdir(parents=True)
print(d,flush=True)
(d/'apps').symlink_to(root/'apps')
for name in ['operator_policy','recorded.json','replay1132.json']:
 p=root/'versions/1201'/name
 if p.exists():(d/name).symlink_to(p)
env=dict(os.environ,GAME=g,VER='1201',CAP='63' if g=='pulse' else '45',PYTHONUNBUFFERED='1')
with (d/'process.log').open('w') as f:
 r=subprocess.run([sys.executable,str(root/'own.py')],cwd=d,env=env,stdout=f,stderr=f)
(d/'exit').write_text(str(r.returncode))
sys.exit(r.returncode)
