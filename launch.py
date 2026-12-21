from pathlib import Path
import sys,subprocess,os
root=Path(__file__).resolve().parent
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('game',choices=['pulse','sudoku','stable','move','vanish','delayed','square','paint','jspaint','house1206','bricks','pong'])
parser.add_argument('--signal',choices=list('ABCD'),default='C')
mode=parser.add_mutually_exclusive_group()
mode.add_argument('--dsl',dest='mode',action='store_const',const='dsl',help='One short command per request')
mode.add_argument('--parallel-dsl',dest='mode',action='store_const',const='parallel-dsl',help='1206 streaming commands, one inference at a time')
mode.add_argument('--jsonl',dest='mode',action='store_const',const='jsonl',help='1206 streaming with one JSON object per line')
mode.add_argument('--json',dest='mode',action='store_const',const='json',help='Plan and group independent actions')
args=parser.parse_args()
g=args.game
if g=='house1206' and args.mode=='dsl':
 parser.error('house1206은 --json, --jsonl 또는 --parallel-dsl을 지원합니다.')
if g in ('jspaint','house1206') and not (root/'apps/jspaint/index.html').is_file():
 parser.error('먼저 README의 JS Paint 설치 단계를 실행하세요.')
profile=args.mode or ('parallel-dsl' if g in ('house1206','square','sudoku','bricks','pong') else 'dsl' if g=='pulse' else 'json')
if profile=='parallel-dsl':
 os.environ.setdefault('INPUT_CONTRACT','skydive')
if os.getenv('INPUT_CONTRACT','legacy') not in ('legacy','skydive'):
 parser.error('INPUT_CONTRACT must be legacy or skydive')
if os.getenv('INPUT_CONTRACT')=='skydive' and profile!='parallel-dsl':
 parser.error('INPUT_CONTRACT=skydive requires --parallel-dsl (1206 line DSL)')
parallel=profile in ('parallel-dsl','jsonl')
os.environ['COMMAND_JSONL']=str(int(profile=='jsonl'))
os.environ['PARALLEL_DSL']=str(int(parallel))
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
if g=='house1206':
 source=root/'versions/1206'
 for name in ('house1206.sh','house1206.py','code','recorded.json'):
  (d/name).symlink_to(source/name)
 (d/'apps').mkdir()
 (d/'apps/paint').symlink_to(root/'apps/jspaint')
 os.environ['PATH']=str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH']
 os.environ.pop('PYTHONPATH',None)
 print(f'house1206 · {profile} · Chrome · 시간 제한 없음 (Ctrl+C 종료)',flush=True)
 os.execvp('sh',['sh',str(d/'house1206.sh'),'1206'])
(d/'apps').symlink_to(root/'apps')
for name in ['operator_policy','recorded.json','replay1132.json']:
 p=root/('versions/1206' if parallel else 'versions/1201')/name
 if parallel and name=='operator_policy':p=p.parent/'code'/name
 if p.exists():(d/name).symlink_to(p)
cap={'pulse':63,'paint':90,'jspaint':120,'bricks':0,'pong':65}.get(g,45)
print(f'{g} · {profile} · '+(f'{cap}s' if cap else '시간 제한 없음'),flush=True)
env=dict(os.environ,GAME=g,VER='1206' if parallel else '1201',CAP=str(cap),SINGLE_DSL=str(int(profile=='dsl')),PYTHONUNBUFFERED='1')
with (d/'process.log').open('w') as f:
 r=subprocess.run([sys.executable,str(root/'own.py')],cwd=d,env=env,stdout=f,stderr=f)
(d/'exit').write_text(str(r.returncode))
sys.exit(r.returncode)
