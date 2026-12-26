"""Create an incorrect clock with real mouse input, then let Qwen repair it."""
import os,asyncio,sys
import run_house
from integrated_stream import compact_contract

async def setup(s):
    p=s.p
    async def stroke(x,y,u,v):
        await p.mouse.move(x,y)
        await p.mouse.down()
        await p.mouse.move(u,v,steps=16)
        await p.mouse.up()
    # Only the fixture builder uses the original button locations.
    scale=float(os.getenv('PAINT_TOOL_SCALE','1'))
    ellipse,line=(15,216),(15,166)
    if scale!=1:
        import json
        await p.wait_for_selector('.tools-component .tool')
        sizes=await p.evaluate('''async scale=>{
            const box=document.querySelector('.tools-component');
            const buttons=[216,166].map(y=>document.elementFromPoint(15,y).closest('.tool'));
            const measure=()=>buttons.map(b=>{
                const {x,y,width,height}=b.getBoundingClientRect();
                return {center:[x+width/2,y+height/2],width,height};
            });
            const before=measure();
            box.style.zoom=scale;
            await new Promise(requestAnimationFrame);
            return {before,after:measure()};
        }''',scale)
        (s.out/'toolbar.json').write_text(json.dumps(sizes))
        ellipse,line=[b['center'] for b in sizes['after']]
    await p.mouse.click(*ellipse)
    await stroke(250,75,550,375)
    await p.mouse.click(*line)
    for points in [(400,76,400,94),(549,225,531,225),(400,374,400,356),(251,225,269,225),
                   (400,225,330,176)]:
        await stroke(*points)
    await p.mouse.move(*s.cursor)
    await p.screenshot(path=s.out/'preserve.png')
    await stroke(400,225,500,300)
    await p.mouse.move(*s.cursor)
    await asyncio.sleep(.25)
    await p.screenshot(path=s.out/'fixture.png')
    if os.getenv('PREVIEW_ONLY')=='1':
        await p.context.close()
        raise SystemExit(0)
    # Begin the measured episode after the initial condition is established.
    (s.out/'setup-events.json').write_text(await p.evaluate('JSON.stringify(window.__audit.splice(1))'))

async def main():
    os.environ.update(GESTURE_REVIEW='1',ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',
                      COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING=os.getenv('CLOCK_STEERING','result'),DRAIN_REPLAN='1')
    run_house.watch.SYS=compact_contract()
    run_house.goals['paint']='화면의 아날로그 시계가 정확히 10시 10분을 가리키도록 잘못 그려진 부분만 수정해줘. 기존의 원 테두리, 네 눈금, 올바른 짧은 시침은 그대로 보존해. 잘못된 긴 바늘은 흔적 없이 없애고 올바른 긴 바늘을 그려서 바늘이 두 개만 보이게 해줘. 실행 취소(메뉴와 단축키 모두), 전체 삭제, 새 그림으로 다시 시작하기는 금지야. 최종 화면을 확인해줘.'
    async with run_house.async_playwright() as pw:
        await run_house.watch.run(pw,'paint-fast-'+str(int(sys.argv[1])),setup)
if __name__=='__main__':asyncio.run(main())
