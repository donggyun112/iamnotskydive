"""One headless worker process and an independent, display-only browser."""
import trail

async def connect_input(viewer, session):
    """Only the local viewer surface can notify the executor. Never forward keys or coordinates."""
    async def notify(source, scope, active):
        if source['frame'] != viewer.main_frame or getattr(session,'stop',None):return
        if active:await session.user_input(scope)
        else:session.clear_user_input(scope)
    await viewer.expose_binding('notifyInputScope',notify)
    await viewer.evaluate("""() => {
        const area = document.querySelector('section'), timers = new Map()
        area.tabIndex = 0
        document.querySelector('header small').textContent = '개입 감지 켜짐'
        area.title = '개입 감지 중 · 키보드는 이 영역에 포커스가 있을 때만 감지'
        for (const type of ['pointermove','pointerdown','wheel','keydown']) {
            area.addEventListener(type, e => {
                if (!e.isTrusted || !live) return
                const scope = type === 'keydown' ? 'keyboard' :
                    type === 'pointermove' && !e.buttons ? 'pointer' : 'all'
                window.notifyInputScope(scope,true)
                clearTimeout(timers.get(scope))
                timers.set(scope,setTimeout(() => window.notifyInputScope(scope,false),1000))
            }, {passive:true})
        }
    }""")

async def worker_browser(pw):
    return await pw.chromium.launch(channel='chrome', headless=True,
                                    chromium_sandbox=True, args=['--disable-gpu'])

async def open_viewer(pw):
    display = await pw.chromium.launch(channel='chrome', headless=False,
                                       chromium_sandbox=True)
    try:
        page = await display.new_page(viewport=dict(width=1240, height=900),
                                      accept_downloads=False, service_workers='block')
        await page.context.set_offline(True)
        await page.set_content(trail.page())
        await page.bring_to_front()
        return display, page
    except BaseException:
        await display.close()
        raise
