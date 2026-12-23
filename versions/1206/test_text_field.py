"""Typing without a focused text field is told to the model and never stopped."""
import asyncio,unittest
from types import SimpleNamespace

from playwright.async_api import async_playwright
from isolated_browser import worker_browser
from freefall_input import skydive_input
from mouse import send

PAGE='''<input id=text><input id=number type=number><input id=box type=checkbox><input id=fixed readonly>
<textarea id=area></textarea><div id=edit contenteditable>x</div><button id=button>b</button>
<iframe id=frame srcdoc="<textarea></textarea>"></iframe><div id=host></div>
<script>host.attachShadow({mode:'open'}).innerHTML='<input>';window.keys=[];
addEventListener('keydown',e=>keys.push(e.key))</script>'''

class Typing(unittest.IsolatedAsyncioTestCase):
    async def typed(self,page):
        loop=asyncio.get_running_loop();record=dict(step=1,status='queued')
        s=SimpleNamespace(p=page,screen=(800,600),held=False,held_keys={},started=0,log=lambda *a,**k:None)
        await send(s,dict(action='type',value='a'),record,loop.create_future())
        return record.get('text_field_focused')

    async def test_only_a_missing_text_field_is_reported(self):
        async with async_playwright() as pw:
            browser=await worker_browser(pw)
            try:
                page=await browser.new_page();await page.set_content(PAGE)
                self.assertIs(await self.typed(page),False)
                self.assertEqual(await page.evaluate('keys'),['a'])          # still typed, a game may listen for it
                for name in ('text','number','area','edit'):
                    await page.focus('#'+name)
                    self.assertIsNone(await self.typed(page),name)
                for name in ('box','fixed','button'):
                    await page.focus('#'+name)
                    self.assertIs(await self.typed(page),False,name)
                await page.evaluate("host.shadowRoot.querySelector('input').focus()")
                self.assertIsNone(await self.typed(page))
                await page.frame_locator('#frame').locator('textarea').focus()
                self.assertIsNone(await self.typed(page))
            finally:await browser.close()

    def test_the_model_gets_the_fact_with_the_command(self):
        def row(command,**more):return dict(status='ACK',start_ms=1,command=command,action=dict(action='type'),**more)
        lost,fine=skydive_input(dict(execution_history=[row('text a',text_field_focused=False),row('text b')]))['confirmed_commands']
        self.assertEqual(lost,dict(start_ms=1,command='text a',text_field_focused=False))
        self.assertNotIn('text_field_focused',fine)

if __name__=='__main__':unittest.main()
