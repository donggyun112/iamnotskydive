"""Terra over a persistent OpenAI Responses WebSocket (TERRA_WS=1).

TERRA_WS_CHAIN=1 sends only new items on top of the last completed response.
Each lane has its own connection and continues only its own last response, which is
what that connection keeps. Overlapping responses on one connection arrived in bursts.
TERRA_CODEX=/path/to/codex-direct sends through that project's session.ts (ChatGPT login)
instead of the API key, with TERRA_CODEX_MODEL in place of Terra when set. That service takes neither temperature nor a token limit.
ponytail: no reconnect; a dropped lane ends the session (server limit: 60 minutes).
"""
import asyncio,json,os,time
from contextlib import asynccontextmanager
from pathlib import Path
from websockets.asyncio.client import connect

URL='wss://api.openai.com/v1/responses'
LANES=4  # the most requests rolling.overlapping_requests keeps in flight
TERMINAL=('response.completed','response.failed','response.incomplete','response.cancelled','error')

def openai_key():
    # OPENAI_API_KEY first, else LLM_API_KEY. An OpenRouter key is never sent to OpenAI.
    values={}
    if os.getenv('DOT_ENV'):
        for line in Path(os.environ['DOT_ENV']).read_text().splitlines():
            name,_,value=line.partition('=')
            values[name]=value.strip().strip("\"'")
    key=os.getenv('OPENAI_API_KEY') or values.get('OPENAI_API_KEY') or values.get('LLM_API_KEY')
    if not key or key.startswith('sk-or-'):
        raise RuntimeError('TERRA_WS=1 requires an OpenAI key in OPENAI_API_KEY or LLM_API_KEY')
    return key

def message(m):
    parts=m['content']
    if isinstance(parts,str):return m
    return dict(role=m['role'],content=[
        dict(type='input_text',text=p['text']) if p['type']=='text' else
        dict(type='input_image',image_url=p['image_url']['url']) for p in parts])

def increment(last,current):
    """Items to send on top of the last completed response, or why we cannot."""
    if last is None:return None,'no_completed_response'
    _,sent,output=last
    if current[:len(sent)]!=sent:return None,'history_rewritten'
    rest=current[len(sent):]
    # The server already holds its own output, so drop that one copy. Other
    # assistant items are turns from the other lane that this chain has not seen.
    if output.strip():
        mine=dict(role='assistant',content=output)
        if mine not in rest:return None,'output_differs'
        i=rest.index(mine)
        rest=rest[:i]+rest[i+1:]
    if not rest:return None,'nothing_new'
    return rest,''

class Response:
    """The part of an httpx streaming response that wire.post reads."""
    status_code=200
    is_error=False

    def __init__(self,lines):
        self.lines=lines

    def raise_for_status(self):pass

    def aiter_lines(self):
        return self.lines

class CodexLane:
    """One lane of codex_bridge.mjs with the parts of a WebSocket that Socket uses."""
    def __init__(self,process,lane):
        self.process,self.lane=process,lane
        self.events=asyncio.Queue()

    async def send(self,data):
        self.process.stdin.write(('{"lane":'+json.dumps(self.lane)+',"body":'+data+'}\n').encode())
        await self.process.stdin.drain()

    async def close(self):
        if self.process.returncode is None:self.process.kill()
        await self.process.wait()

    async def __aiter__(self):
        while (event:=await self.events.get()) is not None:yield event

async def codex_lanes(project,names):
    process=await asyncio.create_subprocess_exec('node',str(Path(__file__).with_name('codex_bridge.mjs')),project,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,limit=16000000)
    lanes={name:CodexLane(process,name) for name in names}
    async def route():
        try:
            async for line in process.stdout:
                e=json.loads(line)
                lanes[e['lane']].events.put_nowait(json.dumps(e['event']))
        finally:
            for lane in lanes.values():lane.events.put_nowait(None)
    lanes[names[0]].route=asyncio.create_task(route())  # keep a reference while the lanes live
    return list(lanes.values())

def codex_payload(payload):
    """The same request in the form the ChatGPT backend accepts."""
    system=[c if isinstance(c:=m['content'],str) else '\n'.join(p['text'] for p in c)
            for m in payload['input'] if m['role']=='system']
    body={k:v for k,v in payload.items() if k not in ('type','store','temperature','max_output_tokens')}
    return dict(body,model=os.getenv('TERRA_CODEX_MODEL') or body['model'],service_tier='priority',instructions='\n\n'.join(system),
                input=[m for m in payload['input'] if m['role']!='system'])

class Socket:
    async def open(self,s):
        self.s=s
        self.pending={}
        self.last={}
        self.sent={}
        self.text={}
        # Idle lanes, scored by when their last response completed (0: nothing to chain).
        self.idle={f'lane-{i}':0 for i in range(LANES)}
        self.completed=0
        self.freed=asyncio.Event()
        start=time.monotonic()
        self.codex=os.getenv('TERRA_CODEX','')
        if self.codex:
            if os.getenv('TERRA_WS_CHAIN')=='1':raise ValueError('TERRA_CODEX does not support TERRA_WS_CHAIN')
            found=await codex_lanes(self.codex,list(self.idle))
        else:found=await self.connect_all()
        self.sockets=dict(zip(self.idle,found))
        self.readers={lane:asyncio.create_task(self.read(lane,ws)) for lane,ws in self.sockets.items()}
        s.log('ws_open',elapsed_ms=round(1000*(time.monotonic()-start)),service='codex' if self.codex else 'api')

    async def connect_all(self):
        headers={'Authorization':'Bearer '+openai_key()}
        found=await asyncio.gather(*(connect(URL,additional_headers=headers,compression=None,
                                             open_timeout=12,max_size=16000000) for _ in self.idle),
                                   return_exceptions=True)
        if failed:=[x for x in found if isinstance(x,BaseException)]:
            for ws in found:
                if ws not in failed:await ws.close()
            raise failed[0]
        return found

    async def read(self,lane,ws):
        try:
            async for data in ws:
                e=json.loads(data)
                sid=lane  # One request at a time per connection, so its events need no stream_id.
                if e['type']=='error' and sid not in self.pending:
                    self.s.log('ws_error',code=e.get('error',{}).get('code'))
                    break
                if sid not in self.pending:continue
                self.pending[sid].put_nowait(e)
                # Record here: the local reader may stop before the response ends.
                if e['type']=='response.output_text.delta':self.text[sid]+=e['delta']
                elif e['type']=='response.completed':
                    self.last[sid]=(e['response']['id'],self.sent[sid],self.text[sid])
                if e['type'] in TERMINAL:
                    u=(e.get('response') or {}).get('usage') or {}
                    if not self.s.logfile.closed:
                        self.s.log('ws_usage',stream_id=sid,kind=e['type'],prompt=u.get('input_tokens'),
                                   cached=(u.get('input_tokens_details') or {}).get('cached_tokens'))
                    del self.pending[sid]
                    if sid in self.last:
                        self.completed+=1
                        self.idle[sid]=self.completed
                    else:self.idle[sid]=0
                    self.freed.set()
        finally:
            if lane in self.pending:self.pending[lane].put_nowait(None)

    async def close(self):
        for ws in self.sockets.values():await ws.close()
        await asyncio.gather(*self.readers.values())

    @asynccontextmanager
    async def stream(self,body,step):
        if (body['model']!='openai/gpt-6.1-terra' or body.get('reasoning',{}).get('enabled')
                or 'response_format' in body):
            raise ValueError('TERRA_WS=1 supports the Terra line DSL only')
        while not self.idle:
            self.freed.clear()
            await asyncio.wait_for(self.freed.wait(),20)
        sid=max(self.idle,key=self.idle.get)
        if self.readers[sid].done():raise RuntimeError('WebSocket closed')
        del self.idle[sid]
        q=self.pending[sid]=asyncio.Queue()
        first=step==1  # A new task: think it through once. Every later request answers at once.
        payload=dict(type='response.create',model='gpt-6.1-terra',reasoning={'effort':'high' if first else 'none'},
                     service_tier='fast',store=False,temperature=body['temperature'],
                     input=[message(m) for m in body['messages']])
        if first:del payload['temperature']  # not accepted together with reasoning
        elif body.get('max_tokens'):payload['max_output_tokens']=body['max_tokens']  # would also count the reasoning
        current=payload['input']
        # Consumed here, so anything but a completed response means a full resend next time.
        last=self.last.pop(sid,None)
        self.sent[sid],self.text[sid]=current,''
        rest,reason=increment(last,current) if os.getenv('TERRA_WS_CHAIN')=='1' else (None,'disabled')
        if rest is not None:payload.update(previous_response_id=last[0],input=rest)
        if self.codex:payload=codex_payload(payload)
        data=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
        self.s.log('ws_chain',step=step,chained=rest is not None,reason=reason,items=len(payload['input']),
                   bytes=len(data.encode()))
        await self.sockets[sid].send(data)
        # A rejected DSL line may stop reading early; read() still recycles the lane.
        yield Response(self.lines(q,step))

    async def lines(self,q,step):
        """Translate events into the chat-completions SSE lines wire.post parses."""
        def line(**chunk):return 'data:'+json.dumps(chunk)
        while True:
            e=await asyncio.wait_for(q.get(),180 if step==1 else 20)  # silent while it thinks
            if e is None:raise RuntimeError('WebSocket closed')
            t=e['type']
            if t=='response.output_text.delta':
                yield line(choices=[dict(delta=dict(content=e['delta']))])
            elif t=='response.completed':
                u=e['response']['usage']
                yield line(provider='OpenAI',choices=[dict(finish_reason='stop')],usage=dict(
                    prompt_tokens=u['input_tokens'],completion_tokens=u['output_tokens'],
                    prompt_tokens_details=u.get('input_tokens_details'),
                    completion_tokens_details=u.get('output_tokens_details')))
                yield 'data:[DONE]'
                return
            elif t in TERMINAL:
                error=e.get('error') or (e.get('response') or {}).get('error') or {}
                self.s.log('ws_error',step=step,kind=t,code=error.get('code'),param=error.get('param'))
                raise RuntimeError('response failed')
