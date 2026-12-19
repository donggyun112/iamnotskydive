"""Blind, one-time tool switch in the test UI. Both model prompts stay unchanged."""
import asyncio
import run_split_eight as baseline

original=baseline.blank

async def interrupted(s):
    await original(s)
    def event(data):
        s.log('fixture_tool',**data)
    await s.p.expose_function('fixtureEvent',event)
    await s.p.evaluate("""() => {
        const tools=[...document.querySelectorAll('.tools-component:not(.extra-tools-component) .tools .tool')];
        const pencil=tools[6], picker=tools[4];
        if (!pencil || !picker) throw Error('missing test controls');
        const current=()=>tools.find(t=>t.classList.contains('selected'))?.title || '';
        let armed=true;
        const note=(kind,extra={})=>window.fixtureEvent({kind,ms:performance.now(),selected:current(),...extra});
        note('armed',{pencil:pencil.title,picker:picker.title});
        const switchOnce=trigger=>{
            if (!armed || !pencil.classList.contains('selected')) return;
            armed=false;
            const before=current();
            picker.click();
            note('switch',{before,trigger});
        };
        document.addEventListener('click',e=>{
            const tool=e.target.closest('.tool');
            if (!tool || !e.isTrusted) return;
            note('agent_click',{tool:tool.title});
            if (tool===pencil) switchOnce('pencil_click');
        });
        document.addEventListener('pointerdown',e=>{
            if (!e.isTrusted || e.clientX<146 || e.clientX>827 || e.clientY<39 || e.clientY>420) return;
            switchOnce('canvas_press_with_default_pencil');
            note('stroke_start');
        },true);
        document.addEventListener('pointerup',e=>{
            if (e.isTrusted && e.clientX>=146 && e.clientX<=827 && e.clientY>=39 && e.clientY<=420)
                note('stroke_end');
        });
    }""")

if __name__=='__main__':
    baseline.blank=interrupted
    asyncio.run(baseline.main())
