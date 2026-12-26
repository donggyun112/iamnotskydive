"""Restore the previous clock by replaying browser input before starting a fresh task."""
import asyncio,json,os,sys
from pathlib import Path
import run_clock_repair as clock

async def restore(s):
    await clock.setup(s)
    p=s.p
    for e in json.loads(Path('paint-fast-1096/audit.json').read_text()):
        if e['kind']=='mousemove':await p.mouse.move(e['x'],e['y'])
        elif e['kind']=='mousedown':await p.mouse.down()
        elif e['kind']=='mouseup':await p.mouse.up()
    await p.mouse.move(*s.cursor)
    await asyncio.sleep(.25)
    (s.out/'fixture.png').rename(s.out/'original.png')
    await p.screenshot(path=s.out/'fixture.png')
    (s.out/'replay-events.json').write_text(await p.evaluate('JSON.stringify(window.__audit.splice(1))'))

async def main():
    os.environ.update(GESTURE_REVIEW='1',ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',
                      COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING=os.getenv('CLOCK_STEERING','0'),DRAIN_REPLAN='1')
    app=clock.run_house
    app.watch.SYS=clock.compact_contract()
    app.goals['paint']='지금 화면에 있는 아날로그 시계를 6시 정각으로 바꿔줘. 기존 시계 테두리와 눈금은 유지하고, 실행 취소나 전체 삭제 없이 수정한 뒤 최종 화면을 확인해줘.'
    async with app.async_playwright() as pw:
        await app.watch.run(pw,'paint-fast-'+str(int(sys.argv[1])),restore)
if __name__=='__main__':asyncio.run(main())
