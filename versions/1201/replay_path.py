"""Offline control using previously recorded model coordinates and real browser input."""
import asyncio,json,sys
from types import SimpleNamespace as NS
from pathlib import Path
from playwright.async_api import async_playwright
from isolated_browser import worker_browser
from mouse import send
from operate import serve,ORIGIN
from pointer_path import samples

async def replay(src,out):
    out.mkdir()
    commands=[r for r in map(json.loads,src.open()) if r['event']=='dispatch']
    pts=[r['point'] for r in commands if r['op']=='move']
    act=dict(action='path',points=pts,interpolation='smooth')
    (out/'action.json').write_text(json.dumps(act))
    async with async_playwright() as pw:
        b=await worker_browser(pw)
        ctx=await b.new_context(viewport=dict(width=1000,height=1000),record_video_dir=out/'video',record_video_size=dict(width=1000,height=1000),service_workers='block')
        class Response:
            def abort(self):self.opts=None
            def fulfill(self,**opts):self.opts=opts
        async def route(r):
            res=Response()
            res.request=r.request
            serve(res,Path('apps/paint').resolve())
            if res.opts:await r.fulfill(**res.opts)
            else:await r.abort()
        await ctx.route('**/*',route)
        p=await ctx.new_page()
        await p.goto(ORIGIN)
        await p.locator('.tools-component').first.evaluate("box=>box.style.zoom=2.5")
        await asyncio.sleep(.6)
        await p.mouse.click(*commands[0]['point'])
        await p.evaluate("""()=>{window.events=[];for(const k of ['mousedown','mousemove','mouseup'])document.addEventListener(k,e=>{if(e.buttons||k==='mouseup')events.push([e.clientX,e.clientY])},true)}""")
        s=NS(p=p,screen=(1000,1000),cursor=commands[0]['point'],held=False,move_interval_ms=4,log=lambda *a,**kw:None)
        await send(s,act,dict(step=1),asyncio.get_running_loop().create_future())
        await asyncio.sleep(.3)
        await p.screenshot(path=out/'eight.png',clip=dict(x=367,y=72,width=237,height=318))
        events=await p.evaluate('window.events')
        (out/'events.json').write_text(json.dumps(events))
        vid=p.video
        await ctx.close()
        (await vid.path()).rename(out/'screen.webm')
        await b.close()
        assert [tuple(v) for v in events[:-1]]==samples(act,s.screen)
        print('replay verified',len(pts),'points',len(events)-2,'moves')
asyncio.run(replay(Path(sys.argv[1]),Path(sys.argv[2])))
