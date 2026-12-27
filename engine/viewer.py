"""A second browser window that shows the task's screen and pointer. Display only: nothing goes back."""
import asyncio
import json
from pathlib import Path

from .screen import data_url

PAGE = Path(__file__).with_name('viewer.html')


async def open_viewer(playwright):
    browser = await playwright.chromium.launch(channel='chrome', headless=False, chromium_sandbox=True)
    try:
        page = await browser.new_page(viewport=dict(width=1240, height=900), accept_downloads=False, service_workers='block')
        await page.context.set_offline(True)
        await page.set_content(PAGE.read_text(encoding='utf-8'))
        await page.bring_to_front()
        return page
    except BaseException:
        await browser.close()
        raise


async def follow(s, page):
    """Show new frames and pointer positions until the window is closed."""
    shown = last = 0
    await page.evaluate('args=>size(...args)', list(s.size))
    while not page.is_closed():
        if not s.frames or s.frames[-1].n == last:
            await asyncio.sleep(.025)
            continue
        frame = s.frames[-1]
        track = s.track[shown:]
        picture = data_url(frame.jpg) if frame.pixels or not last or not track else None
        last, shown = frame.n, shown+len(track)
        await page.evaluate('args=>update(...args)', [s.ms(frame.at), picture, track])


def write_replay(s, turns):
    """replay.html plays back every screen the model got, with the pointer."""
    frames = [[json.loads(t['request'][0]['text'])['capture_ms'],
               [p['image_url'] for p in t['request'] if p['type'] == 'input_image'][-1]] for t in turns]
    frames.sort(key=lambda f: f[0])
    data = json.dumps(dict(size=s.size, events=s.track, frames=frames, total=s.ms()+500)).replace('</', '<\\/')
    (s.out/'replay.html').write_text(PAGE.read_text(encoding='utf-8')+f'<script>replay({data})</script>', encoding='utf-8')
