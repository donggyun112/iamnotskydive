import asyncio
import unittest
from playwright.async_api import async_playwright
from isolated_browser import worker_browser,open_viewer

class Isolation(unittest.IsolatedAsyncioTestCase):
    async def test_drag_while_viewer_receives_input(self):
        async with async_playwright() as pw:
            worker=await worker_browser(pw)
            display,view=await open_viewer(pw)
            try:
                self.assertIsNot(worker, display)
                task=await worker.new_page(viewport=dict(width=1000,height=1000))
                await task.set_content('<body style="margin:0;height:100vh"></body>')
                for page in [task,view]:
                    await page.evaluate("""() => {
                      window.received=[]
                      for(const k of ['mousemove','mousedown','mouseup','click','keydown','wheel'])
                        document.addEventListener(k,e=>received.push([k,e.clientX,e.clientY,e.buttons]),true)
                    }""")
                await task.mouse.move(100,200)
                await task.mouse.down()
                async def drag():
                    for i in range(1,61):
                        await task.mouse.move(100+10*i,200+5*i)
                        await asyncio.sleep(.012)
                async def disturb():
                    for i in range(8):
                        await view.mouse.move(120 if i%2 else 810,300)
                        await view.mouse.click(700,400)
                        await view.keyboard.press('x')
                        await view.mouse.wheel(0,16)
                await asyncio.gather(drag(),disturb())
                await task.mouse.up()
                await task.wait_for_timeout(100)
                raw=await task.evaluate('received')
                other=await view.evaluate('received')
                self.assertEqual(sum(e[0]=='click' for e in other),8)
                self.assertEqual(sum(e[0]=='keydown' for e in other),8)
                self.assertTrue(any(e[0]=='wheel' for e in other))
                expected=[['mousemove',100,200,0],['mousedown',100,200,1]]
                expected += [['mousemove',100+i*10,200+i*5,1] for i in range(1,61)]
                expected += [['mouseup',700,500,0],['click',700,500,0]]
                self.assertEqual(raw,expected)
                print('viewer',len(other),'worker',len(raw),'exact match')
            finally:
                await display.close()
                await worker.close()
