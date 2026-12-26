from common import *
import sys
v=int(os.environ['VER'])
source=Path.cwd() if os.getenv('ARCHIVED_QWEN')=='1' else base/'versions'/str(v)
sys.path.insert(0,str(source/'code' if v==1206 else source))
os.environ.update(EVENT_REQUESTS=str(int(v>=1183)),SLOW_PARALLEL=str(int(v>=1191)),ROLLING_TRIAL=str(int(v!=1127)),STREAM_PATHS=str(int(v>=1183)),INPUT_CAUSALITY='1',FREEFALL_INPUT='1',INDEPENDENT_READER='0',CROSS_TURN_SHEETS='1',LIVE_GATEWAY='0',CLOCK_STEERING='0',QWEN_REASONING='0',REPLAY_SEED='1063',MOVE_INTERVAL_MS='16' if slow else '4',MIN_MOVE_MS='1280' if slow else '0',FULL_HISTORY='1',HISTORY_DEDUP='1',VISUAL_CONTROL='1',PREDICTIONS='1')
import run_house as a
from integrated_stream import compact_contract
os.environ.update(KEEP_OPEN='0',SHOW_TRAIL=str(int(os.getenv('HEADLESS') != '1')),SHOW='0',UNIT_VIEW='1',MOTION_FILTER='1',ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING='0',DRAIN_REPLAN='1')
if os.environ.get('SINGLE_DSL')=='1':
 from short_commands import CONTRACT
 a.watch.SYS=CONTRACT
else:
 a.watch.SYS=compact_contract()
a.goals[app]=goal
a.watch.fixture_script=script
async def main():
 async def setup(s):
  if game=='pong':
   def grade(msg):
    if msg.text=='pong-start':
     record(s.out,'pong_start')
     if cap and not timer.expired():timer.reschedule(asyncio.get_running_loop().time()+cap)
    if msg.text.startswith('{"i":'):record(s.out,'pong',**json.loads(msg.text))
   s.p.on('console',grade)
  else:await arm(s.p,s.out)
 timer=asyncio.timeout(None)
 original=a.watch.Session.log
 def measured(self,event,**kw):
  if event in ('sent','review_sent','end'):
   record(self.out,event)
   if event=='end' and not timer.expired():
    timer.reschedule(None)  # Let Playwright finish saving the recording.
   if event=='sent' and cap and timer.when() is None:
    timer.reschedule(asyncio.get_running_loop().time()+cap)
    if game=='pulse':asyncio.create_task(self.p.evaluate('window.beginTrial()'))
  original(self,event,**kw)
 a.watch.Session.log=measured
 async with a.async_playwright() as pw:
  try:
   async with timer:await a.watch.run(pw,app+'-fast-1202',setup)
  except TimeoutError:
   if not timer.expired():raise
   record(Path(app+'-fast-1202'),'cutoff')
asyncio.run(main())
