"""Start from a real mouse stroke. Qwen receives the screenshot and controls the menu."""
import os,asyncio,sys
import run_house
from integrated_stream import compact_contract

async def setup(s):
    p=s.p
    await p.mouse.click(15,166)
    await p.mouse.move(240,220)
    await p.mouse.down()
    await p.mouse.move(535,220,steps=18)
    await p.mouse.up()
    await p.mouse.move(*s.cursor)
    await asyncio.sleep(.25)
    await p.screenshot(path=s.out/'fixture.png')
    # Begin the measured episode after the initial condition is established.
    (s.out/'setup-events.json').write_text(await p.evaluate('JSON.stringify(window.__audit.splice(1))'))

async def main():
    os.environ.update(GESTURE_REVIEW='1',ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',
                      COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING='0',DRAIN_REPLAN='1')
    run_house.watch.SYS=compact_contract()
    run_house.goals['paint']='편집 메뉴에서 실행 취소 항목을 한 번 클릭해 마지막에 그린 검은 선을 없애고, 화면에서 선이 사라졌는지 확인해줘. 단축키는 사용하지 마.'
    async with run_house.async_playwright() as pw:
        await run_house.watch.run(pw,'paint-fast-'+str(int(sys.argv[1])),setup)
if __name__=='__main__':asyncio.run(main())
