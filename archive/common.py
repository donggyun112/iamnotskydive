from pathlib import Path
import os,json,asyncio,time,math
base=Path(__file__).resolve().parent
game=os.environ['GAME']
app='motion' if game in ('stable','move','vanish') else game
goal=(base/'goals'/game).read_text().strip()
script="window.fixture='%s';window.delayMs=500;"%game if app=='motion' else ''
slow=app in ('motion','delayed')
cap=float(os.environ.get('CAP',45))
def record(out,event_name,**data):
 with (out/'grade.jsonl').open('a') as f:print(json.dumps(dict(t=time.monotonic(),event=event_name,**data),ensure_ascii=False),file=f)
async def arm(p,out):
 if game=='jspaint':
  await p.add_style_tag(content='.tools-component { zoom: 2; }')
 await asyncio.sleep(.25)
 await p.screenshot(path=out/'fixture.png')
 def save(msg):
  if msg.type=='debug' and msg.text.startswith('grade='):record(out,'page',**json.loads(msg.text[6:]))
 p.on('console',save)
 await p.evaluate("""() => {
 const s=q=>document.querySelector(q),board=s('#board'),o=s('output')||s('#statusText')
 const save=(kind,e)=>console.debug('grade='+JSON.stringify({kind,ms:performance.now(),x:e?.clientX,y:e?.clientY,tag:e?.target?.tagName,id:e?.target?.id,button:e?.target?.tagName==='BUTTON'?e.target.textContent:null,board:board?.getAttribute('src'),score:o?.textContent||[s('#hits')?.textContent,s('#miss')?.textContent].join('/')}))
 for(const k of ['pointermove','pointerdown','pointerup','click']) document.addEventListener(k,e=>save(k,e))
 if(board)new MutationObserver(()=>save('switch')).observe(board,{attributes:true,attributeFilter:['src']})
 if(o)new MutationObserver(()=>save('status')).observe(o,{childList:true,subtree:true})
 save('initial')
 }""")
async def motion(p,old,new):
 n=max(80 if slow else 1,math.ceil(math.dist(old,new)/16))
 for i in range(1,n+1):
  await p.mouse.move(*(a+(b-a)*i/n for a,b in zip(old,new)))
  if i<n:await asyncio.sleep(.016 if slow else .004)

if game=='delayed':script='window.signalIndex='+str(int(os.environ['SIGNAL']))+';'
