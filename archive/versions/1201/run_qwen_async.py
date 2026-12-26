"""Single Qwen stream. Observe and execute independently while planning ahead."""
import asyncio
import os
import sys
from pathlib import Path
import run_house

async def main():
    os.environ['GESTURE_REVIEW']='1'
    os.environ['ALL_FRAMES']='1'
    os.environ.setdefault('DECISION_HISTORY','1')
    os.environ.setdefault('FACT_HISTORY','1')
    if not os.getenv('DOT_ENV') or not Path(os.environ['DOT_ENV']).is_file():
        sys.exit('Set DOT_ENV to the file containing LLM_API_KEY.')
    from integrated_stream import compact_contract
    run_house.watch.SYS=compact_contract()
    os.environ.update(COMPACT_PROGRESS='1', LOOKAHEAD='1', STEERING='0', DRAIN_REPLAN='1')
    app=sys.argv[2] if len(sys.argv)>2 else 'paint'
    if app not in ('paint','square','motion'):raise ValueError('unknown fixture')
    if app=='motion':
        run_house.goals['motion']='초록색 점을 한 번 클릭해. 위치가 바뀌면 최신 위치를 따라가고, 사라지면 클릭하지 말고 종료해. 적중 1이면 종료해.'
        run_house.watch.fixture_script="window.fixture='move';window.delayMs="+str(int(os.getenv('CHANGE_MS','500')))
    async with run_house.async_playwright() as pw:
        await run_house.watch.run(pw,app+'-fast-'+str(int(sys.argv[1])))

if __name__=='__main__':
    asyncio.run(main())
