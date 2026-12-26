"""Open one of the apps in apps/ in an isolated browser and let the engine work on its goal."""
import argparse
import asyncio
import mimetypes
import os
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.async_api import async_playwright

import engine
from engine.viewer import open_viewer

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://127.0.0.1:8977'  # nothing listens there: every request is answered from the app's folder
WINDOW = dict(width=1376, height=890)
POLICY = ("default-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
          "script-src 'self' 'unsafe-inline' blob: 'wasm-unsafe-eval'; connect-src 'self' blob:; "
          "form-action 'none'; object-src 'none'")


async def larger_tools(page):
    """JS Paint's tool buttons are 25 pixels wide, too small in the picture the model gets."""
    await page.wait_for_selector('.tools-component .tool')
    await page.locator('.tools-component').first.evaluate('box => box.style.zoom = 2.5')

PREPARE = dict(jspaint=larger_tools)


async def open_app(browser, folder, out):
    """The app's files and nothing else: no network, no other window, no service worker."""
    folder = Path(folder).resolve()
    context = await browser.new_context(viewport=WINDOW, record_video_dir=out/'video', record_video_size=WINDOW,
                                        service_workers='block', accept_downloads=True)

    async def serve(route):
        url = urlsplit(route.request.url)
        file = (folder/(unquote(url.path).lstrip('/') or 'index.html')).resolve()
        if (f'{url.scheme}://{url.netloc}' != ORIGIN or route.request.method != 'GET'
                or not file.is_relative_to(folder) or not file.is_file()):
            return await route.abort()
        await route.fulfill(path=file, headers={'Content-Security-Policy': POLICY,
                                                'Content-Type': mimetypes.guess_type(file)[0] or 'application/octet-stream'})

    async def close(opened):
        await opened.close()
    await context.route('**/*', serve)
    await context.route_web_socket('**/*', close)
    page = await context.new_page()
    page.set_default_timeout(2400)
    page.on('popup', close)
    await page.goto(ORIGIN, timeout=12000)
    return page


async def play(app, goal, out, seconds=None, headless=False):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel='chrome', headless=True, chromium_sandbox=True, args=['--disable-gpu'])
        viewer = None
        try:
            page = await open_app(browser, ROOT/'apps'/app, out)
            if app in PREPARE:
                await PREPARE[app](page)
            viewer = None if headless else await open_viewer(playwright)
            try:
                async with asyncio.timeout(seconds):
                    return await engine.run(page, goal, out, viewer)
            except TimeoutError:
                return 'stopped'
        finally:
            if viewer:
                await viewer.context.browser.close()
            for context in browser.contexts:
                await context.close()  # finishes the video
            await browser.close()


def main():
    apps = sorted(p.name for p in (ROOT/'goals').iterdir())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', choices=apps)
    parser.add_argument('--goal', help='what to do, instead of the text in goals/')
    parser.add_argument('--seconds', type=float, help='stop after this time')
    parser.add_argument('--headless', action='store_true', help='do not open the window that shows the task')
    args = parser.parse_args()
    if not (ROOT/'apps'/args.app/'index.html').is_file():
        parser.error(f'apps/{args.app} is not installed, see README.md')
    if (ROOT/'.env').is_file():
        os.environ.setdefault('DOT_ENV', str(ROOT/'.env'))
    out = ROOT/'runs'/f'{args.app}-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True, mode=0o700)
    print(out, flush=True)
    goal = args.goal or (ROOT/'goals'/args.app).read_text(encoding='utf-8').strip()
    status = asyncio.run(play(args.app, goal, out, args.seconds, args.headless))
    print(status)
    return 0 if status == 'done' else 1


if __name__ == '__main__':
    sys.exit(main())
