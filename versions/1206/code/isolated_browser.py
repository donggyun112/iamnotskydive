"""One headless worker process and an independent, display-only browser."""
import trail

async def worker_browser(pw):
    return await pw.chromium.launch(channel='chrome', headless=True,
                                    chromium_sandbox=True, args=['--disable-gpu'])

async def open_viewer(pw):
    display = await pw.chromium.launch(channel='chrome', headless=False,
                                       chromium_sandbox=True)
    try:
        page = await display.new_page(viewport=dict(width=940, height=900),
                                      accept_downloads=False, service_workers='block')
        await page.context.set_offline(True)
        await page.set_content(trail.page())
        await page.bring_to_front()
        return display, page
    except BaseException:
        await display.close()
        raise
