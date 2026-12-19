"""Start with a fresh blank document and the same toolbar scale."""
import asyncio,os,sys
import run_house as app
from integrated_stream import compact_contract

async def blank(s):
    await s.p.wait_for_selector('.tools-component .tool')
    await s.p.locator('.tools-component').first.evaluate('(box,scale)=>box.style.zoom=scale',float(os.getenv('PAINT_TOOL_SCALE','1')))
    await asyncio.sleep(.25)
    await s.p.screenshot(path=s.out/'fixture.png')

async def main():
    os.environ.update(INDEPENDENT_READER=os.getenv('INDEPENDENT_READER','0'),ALL_FRAMES='1',DECISION_HISTORY='1',FACT_HISTORY='1',
                      COMPACT_PROGRESS='1',LOOKAHEAD='1',STEERING=os.getenv('CLOCK_STEERING','0'),DRAIN_REPLAN='1')
    app.watch.SYS=compact_contract()
    app.goals['paint']='빈 그림판의 흰 영역 중앙에 연필로 숫자 8 하나를 크고 부드러운 곡선으로 그려줘. 위아래가 각각 둥글게 닫히고 가운데에서 교차하도록 해줘. smooth 보간을 쓰는 path 명령 하나로 한 획에 그려줘. 좌표는 직접 정해. drag, 도형, 텍스트 입력은 사용하지 마. 한 획이 끝나면 화면을 확인하고 추가로 덧그리지 마.'
    async with app.async_playwright() as pw:
        await app.watch.run(pw,'paint-fast-'+str(int(sys.argv[1])),blank)
if __name__=='__main__':asyncio.run(main())
