"""Visible, single-policy browser benchmark. Only fixture setup varies."""
import os,sys,asyncio
from pathlib import Path
os.environ.update(GESTURE_REVIEW='1',REACTIVE='1',STEERING='1',LOOKAHEAD='0',INTEGRATED='1',
                  MOTION_FILTER='1',UNIT_VIEW='1',SHOW='1')
os.environ.setdefault('KEEP_OPEN','1')
os.environ.setdefault('SHOW_TRAIL','1')
import watch
from goals import goals
from playwright.async_api import async_playwright
from clock import run as paint_rig

goals['motion']='초록색 점을 한 번 클릭해. 위치가 바뀌면 최신 위치를 따라가고, 사라지면 클릭하지 말고 종료해. 적중 1이면 종료해.'
goals['paint']='흰 작업 영역에 삼각형 지붕과 네모난 벽, 문 하나가 있는 간단한 집 한 채를 그려줘.'

async def main():
    name,run_id=sys.argv[1:3]
    app='motion' if name in ('stable','move','vanish') else name
    if app=='motion':
        watch.fixture_script='window.fixture='+repr(name)+';window.delayMs='+str(int(os.getenv('CHANGE_MS','500')))
    if app=='paint':
        watch.send=paint_rig.stress
    async with async_playwright() as pw:
        await watch.run(pw,f'{app}-fast-{int(run_id)}',paint_rig.setup if app=='paint' else None)
if __name__=='__main__':asyncio.run(main())
