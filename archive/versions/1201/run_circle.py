"""Run the strict circle goal through the generic Qwen agent."""
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

os.environ.update(REACTIVE='1', STEERING='1', LOOKAHEAD='0', INTEGRATED='1',
                  MOTION_FILTER='1', UNIT_VIEW='1', SHOW='1', SHOW_TRAIL='1',
                  KEEP_OPEN='1')
import watch
from goals import goals
from playwright.async_api import async_playwright

goals['paint']="흰 작업 영역에 연필로 정확한 정원(正圓) 하나를 한 획으로 그려줘. 타원 도구는 사용하지 마. 가로와 세로 지름이 같고 중심에서 둘레까지 거리가 모든 방향에서 일정해야 해. 둘레가 매끄럽도록 촘촘한 좌표를 직접 정하고 시작점과 끝점을 정확히 일치시켜. 긴 직선 구간, 모서리, 찌그러짐, 틈, 불필요한 선이 보이면 실패야. 완성된 화면에서 엄격하게 검토하고, 다각형처럼 보이거나 조건이 하나라도 부족하면 고쳐서 다시 확인해. 모든 조건이 충족된 경우에만 완료를 선언해."

async def main():
    if not os.environ.get('DOT_ENV') or not Path(os.environ['DOT_ENV']).is_file():
        sys.exit('Set DOT_ENV to the path to the file containing LLM_API_KEY.')
    async with async_playwright() as pw:
        await watch.run(pw, 'paint-fast-'+datetime.now().strftime('%y%m%d%H%M%S'))

if __name__=='__main__':
    asyncio.run(main())
