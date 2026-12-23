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
mode.add_argument('--qwen',dest='mode',action='store_const',const='qwen',help='Qwen 1206 single-inference structured JSON (c007361)')
mode.add_argument('--qwen-parallel',dest='mode',action='store_const',const='qwen-parallel',help='house1206 or pong, archived parallel Qwen JSON (5d9f9f8)')
mode.add_argument('--qwen-json',dest='mode',action='store_const',const='qwen-json',help='Qwen with Terra visual context and streaming JSON actions')
mode.add_argument('--qwen-e',dest='mode',action='store_const',const='qwen-e',help='Qwen4 JSONL with previous observation and non-thinking sampling')
mode.add_argument('--qwen-dsl',dest='mode',action='store_const',const='qwen-dsl',help='Qwen with the current Skydive line DSL')
args=parser.parse_args()
g=args.game
if g=='house1206' and args.mode=='dsl':
 parser.error('house1206은 --json, --jsonl 또는 --parallel-dsl을 지원합니다.')
if g in ('jspaint','house1206') and not (root/'apps/jspaint/index.html').is_file():
 parser.error('먼저 README의 JS Paint 설치 단계를 실행하세요.')
profile=args.mode or ('parallel-dsl' if g in ('house1206','square','sudoku','bricks','pong') else 'dsl' if g=='pulse' else 'json')
os.environ['QWEN_DSL']=str(int(profile=='qwen-dsl'))
os.environ['QWEN_E']=str(int(profile=='qwen-e'))
os.environ['QWEN_JSON']=str(int(profile in ('qwen-json','qwen-e')))
if profile in ('qwen-dsl','qwen-json','qwen-e'):
 os.environ['INPUT_CONTRACT']='skydive'
elif profile in ('qwen','qwen-parallel'):
 if profile=='qwen-parallel' and g not in ('house1206','pong'):
  parser.error('--qwen-parallel requires house1206 or pong')
 os.environ['INPUT_CONTRACT']='legacy'
elif profile=='parallel-dsl':
 os.environ.setdefault('INPUT_CONTRACT','skydive')
 if os.environ['INPUT_CONTRACT']=='skydive':
  # A light request every 250 ms. Nothing waits for an earlier reply or move, the newest screen wins.
  for name,value in dict(TERRA_WS='1',SKYDIVE_REQUEST_OVERLAP='1',SKYDIVE_NO_WAIT='1',SKYDIVE_NEWER_MOVE='1',
    SKYDIVE_REPLACE_QUEUED_MOVE='1',SKYDIVE_REQUEST_INTERVAL_MS='250',SKYDIVE_APPEND_HISTORY='1',SKYDIVE_HISTORY_MAX='2',
    SKYDIVE_ACCUMULATE_IMAGES='latest',SKYDIVE_LINE_TIMEOUT='1',RECENT_INPUT_TIMING='1',
    SKYDIVE_IGNORE_UNPRESSED='1').items():os.environ.setdefault(name,value)
  # Pace requests by the screen, unless this run chose another structure.
  if all(os.environ[name]=='1' for name in ('SKYDIVE_REQUEST_OVERLAP','SKYDIVE_NO_WAIT','SKYDIVE_APPEND_HISTORY')):
   for name in ('SKYDIVE_ADAPTIVE','SKYDIVE_PREDICT_HOLD'):os.environ.setdefault(name,'1')
if os.getenv('INPUT_CONTRACT','legacy') not in ('legacy','skydive'):
 parser.error('INPUT_CONTRACT must be legacy or skydive')
parallel=profile in ('parallel-dsl','jsonl','qwen-dsl','qwen-json','qwen-e')
if os.getenv('INPUT_CONTRACT')=='skydive' and (not parallel or profile=='jsonl'):
 parser.error('INPUT_CONTRACT=skydive requires --parallel-dsl (1206 line DSL)')
use_1206=parallel or profile in ('qwen','qwen-parallel')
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
revision={'qwen':'c00736178aecf38232fc33cd14832553dfd67700',
          'qwen-parallel':'5d9f9f8f615af274668ab316056734423a3e1057'}.get(profile)
if revision:
 import io,tarfile
 tree=revision+':versions/1206'
 try:
  data=subprocess.check_output(['git','archive',tree],cwd=root)
 except (FileNotFoundError,subprocess.CalledProcessError):
  parser.error(f'이 JSON 실행에는 Git과 커밋 {revision[:7]}이 필요합니다.')
 with tarfile.open(fileobj=io.BytesIO(data)) as archive:
  archive.extractall(d,filter='data')
 if profile=='qwen':
  import shutil
  source=root/'versions/1206'
  for name in ('temporal.py','qwen_frames.py'):
   shutil.copyfile(source/'code'/name,d/'code'/name)
  subprocess.run(['git','apply','--no-index','--directory='+str(d.relative_to(root)),
                  str(source/'qwen_frames.patch')],cwd=root,check=True)
  with (d/'code/operator_policy/AGENTS.md').open('a',encoding='utf-8') as policy:
   policy.write('\n\n'+(root/'versions/1206/qwen_motion.md').read_text(encoding='utf-8'))
 if profile=='qwen' and os.getenv('QWEN_NO_GEOMETRY')=='1':
  # The archived engine imports just these two functions for geometry hints.
  (d/'code/visual_geometry.py').write_text('def regions(image): return []\ndef nearby_edges(image,history): return []\n')
if g=='house1206':
 if not revision:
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
source=d if revision else root/('versions/1206' if use_1206 else 'versions/1201')
for name in ['operator_policy','recorded.json','replay1132.json']:
 p=source/name
 if use_1206 and name=='operator_policy':p=p.parent/'code'/name
 if p.exists() and p!=d/name:(d/name).symlink_to(p)
cap={'pulse':63,'paint':90,'jspaint':120,'bricks':0,'pong':65}.get(g,45)
limit=f'시작 대기 {cap}s · 시작 후 {cap}s' if g=='pong' else (f'{cap}s' if cap else '시간 제한 없음')
print(f'{g} · {profile} · '+limit,flush=True)
env=dict(os.environ,GAME=g,VER='1206' if use_1206 else '1201',CAP=str(cap),SINGLE_DSL=str(int(profile=='dsl')),PYTHONUNBUFFERED='1')
env['ARCHIVED_QWEN']=str(int(bool(revision)))
with (d/'process.log').open('w') as f:
 r=subprocess.run([sys.executable,str(root/'own.py')],cwd=d,env=env,stdout=f,stderr=f)
(d/'exit').write_text(str(r.returncode))
sys.exit(r.returncode)
