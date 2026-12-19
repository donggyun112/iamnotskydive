"""One headless worker process and an independent, display-only browser."""
import os
import trail

browser_path = os.getenv('BROWSER_EXECUTABLE')
browser_options = {'executable_path': browser_path} if browser_path else {'channel': 'chrome'}

async def worker_browser(pw):
    return await pw.chromium.launch(**browser_options, headless=True,
                                    chromium_sandbox=True, args=['--disable-gpu'])

async def open_viewer(pw):
    display = await pw.chromium.launch(**browser_options, headless=False,
                                       chromium_sandbox=True)
    try:
        page = await display.new_page(no_viewport=True,
                                      accept_downloads=False, service_workers='block')
        await page.context.set_offline(True)
        await page.set_content(trail.page())
        await page.bring_to_front()
        return display, page
    except BaseException:
        await display.close()
        raise
