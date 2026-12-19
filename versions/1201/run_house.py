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

goals["paint"]=(Path(__file__).resolve().parents[2]/'goals'/'paint').read_text().strip()

async def main():
    os.environ['GESTURE_REVIEW']='1'
    if not os.environ.get('DOT_ENV') or not Path(os.environ['DOT_ENV']).is_file():
        sys.exit('Set DOT_ENV to the path to the file containing LLM_API_KEY.')
    async with async_playwright() as pw:
        await watch.run(pw, 'paint-fast-'+datetime.now().strftime('%y%m%d%H%M%S'))

if __name__=='__main__':
    asyncio.run(main())
