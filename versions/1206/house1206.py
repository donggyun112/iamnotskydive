"""Start with a fresh blank document and the same toolbar scale."""
import asyncio,os,sys
import run_house as app
from integrated_stream import compact_contract
from house_repair import RECOVERY_RULE, deletion_hold

async def blank(s):
    await s.p.wait_for_selector('.tools-component .tool')
    await s.p.locator('.tools-component').first.evaluate('(box,scale)=>box.style.zoom=scale',float(os.getenv('PAINT_TOOL_SCALE','1')))
    await asyncio.sleep(.25)
    await s.p.screenshot(path=s.out/'fixture.png')
    s.command_hold=deletion_hold

async def main():
    os.environ.update(INDEPENDENT_READER=os.getenv('INDEPENDENT_READER','0'),ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',
                      COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING=os.getenv('CLOCK_STEERING','0'),DRAIN_REPLAN='1')
    os.environ.update(KEEP_OPEN="0",EVENT_REQUESTS="1",SLOW_PARALLEL="1")
    app.watch.SYS=compact_contract()
    if os.getenv('QWEN_E')!='1':app.watch.SYS+='\n'+RECOVERY_RULE
    async with app.async_playwright() as pw:
        await app.watch.run(pw,'paint-fast-'+str(int(sys.argv[1])),blank)
if __name__=='__main__':asyncio.run(main())
