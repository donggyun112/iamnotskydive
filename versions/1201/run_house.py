"""Run the detailed house goal through the generic Qwen agent."""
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

goals["paint"]="흰 작업 영역 안에 정교하고 균형 잡힌 주택 한 채를 정면에서 본 모습으로 크게 그려줘. 네모난 외벽에 좌우가 대칭인 삼각 지붕과 굴뚝을 얹고, 가운데 현관문에는 손잡이를 달아줘. 문 양쪽에는 크기와 높이가 같은 창문을 하나씩 두고, 각 창문 안에 십자 창살을 넣어줘. 모서리와 선이 깔끔하게 맞닿고 모든 요소가 제자리에 보이도록 완성한 뒤 실제 그림을 확인해줘."

async def main():
    os.environ['GESTURE_REVIEW']='1'
    if not os.environ.get('DOT_ENV') or not Path(os.environ['DOT_ENV']).is_file():
        sys.exit('Set DOT_ENV to the path to the file containing LLM_API_KEY.')
    async with async_playwright() as pw:
        await watch.run(pw, 'paint-fast-'+datetime.now().strftime('%y%m%d%H%M%S'))

if __name__=='__main__':
    asyncio.run(main())
