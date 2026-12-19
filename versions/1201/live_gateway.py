"""Session-local screen ingress and streaming Qwen gateway over private Unix sockets."""
import asyncio as aio
import json,sys,tempfile,time,os
from pathlib import Path
from types import SimpleNamespace
import httpx
from conversation import encode,fingerprint,Conversation
from history_codec import pack
from integrated_stream import prepare
from temporal import Timeline
from operate import api_key

def line(data):
    return encode(data)+b'\n'

class Gateway:
    def __init__(self,folder,http):
        self.folder=folder
        self.http=http
        self.timeline=Timeline(folder)
        self.timeline.all_frames=True
        self.images={}
        self.users={}
        self.received=0
        self.changed=aio.Condition()
        self.busy=set()
        self.log=(folder/'events.jsonl').open('wb')
    def record(self,kind,**kw):
        self.log.write(line(dict(at=time.monotonic(),kind=kind,**kw)))
        self.log.flush()

    async def frames(self,r,w):
        jpg=None
        while raw:=await r.readline():
            rec=json.loads(raw)
            n=rec['n']
            if n!=self.received+1:raise ValueError('frame gap')
            if rec['size']:jpg=await r.readexactly(rec['size'])
            if jpg is None:raise ValueError('no base frame')
            item=await aio.to_thread(self.timeline.append,n,rec['ms'],jpg,rec['inputs'],rec['after'])
            self.timeline.publish(item)
            self.images[n]=jpg
            async with self.changed:
                self.received=n
                self.record('frame',n=n,size=rec['size'],busy=sorted(self.busy))
                self.changed.notify_all()
        w.write(line(dict(through=self.received)))
        await w.drain()

    def build(self,req):
        from frame_stream import packet
        state=req['state']
        n=state['latest_frame']
        step=req['step']
        after=req['after']
        # Immutable interval. Later captures must not alter an in-flight request.
        entries=[dict(user=self.users[i],assistant=dict(role='assistant',content=reply))
                 for i,reply in enumerate(req['replies'],1)]
        if len(entries)!=step-1:raise ValueError('history gap')
        folder=self.folder
        (folder/f'frame-{n}.jpg').write_bytes(self.images[n])
        state['interval'],state['changes']=packet(folder,list(self.timeline.events),after,n)
        chat=SimpleNamespace(path=folder/'conversation.json',current_only=False,
            data=dict(config=dict(system=req['system']),session_id=req['session'],turns=entries))
        user=Conversation.observation_message(chat,step,state,[])
        body=prepare(chat,user,state)
        body.update(stream=True,stream_options=dict(include_usage=True))
        body['messages']=pack(body['messages'],req['group'])
        if fingerprint(body)!=req['digest']:
            raise ValueError('rebuilt request differs')
        return body,user

    async def infer(self,req,w):
        n=req['state']['latest_frame']
        attempt=req['attempt']
        async with self.changed:
            await aio.wait_for(self.changed.wait_for(lambda:self.received>=n),10)
        after=req['after']
        if after>self.timeline.committed:
            self.timeline.commit(after)
            self.images={k:v for k,v in self.images.items() if k>after}
        body,user=await aio.to_thread(self.build,req)
        self.users[req['step']]=user
        self.record('bound',attempt=attempt,n=n,digest=req['digest'])
        async def trace(name,info):
            if name.endswith('send_request_body.complete'):
                self.busy.add(attempt)
                self.record('sent',attempt=attempt,n=n)
                w.write(line(dict(sent=True)))
                await w.drain()
        try:
            async with self.http.stream('POST','chat/completions',content=encode(body),
                    headers={'content-type':'application/json'},extensions={'trace':trace}) as resp:
                w.write(line(dict(status=resp.status_code)))
                await w.drain()
                async for chunk in resp.aiter_bytes():
                    w.write(chunk)
                    await w.drain()
        finally:
            self.busy.discard(attempt)
            self.record('closed',attempt=attempt)

    async def connect(self,r,w):
        jobs=[]
        try:
            header=json.loads(await r.readline())
            if header.get('feed'):
                await self.frames(r,w)
            else:
                req=json.loads(await r.readexactly(header['bytes']))
                job=aio.create_task(self.infer(req,w))
                gone=aio.create_task(r.read(1))
                jobs=[job,gone]
                await aio.wait(jobs,return_when=aio.FIRST_COMPLETED)
                if job.done():job.result()
                else:self.record('abort',attempt=req['attempt'])
        except Exception as e:
            self.record('error',error=type(e).__name__,reason=str(e)[:120])
        finally:
            for task in jobs:
                if not task.done():task.cancel()
            await aio.gather(*jobs,return_exceptions=True)
            w.close()

async def serve(path):
    async with httpx.AsyncClient(base_url='https://openrouter.ai/api/v1/',timeout=40,
            headers={'Authorization':'Bearer '+api_key()}) as http:
        g=Gateway(Path(path).parent,http)
        server=await aio.start_unix_server(g.connect,path)
        print('ready',flush=True)
        async with server:await server.serve_forever()

class Stream(httpx.AsyncByteStream):
    def __init__(self,r,w):self.r,self.w=r,w
    async def __aiter__(self):
        while chunk:=await self.r.read(65536):yield chunk
    async def aclose(self):self.w.close()

class Relay(httpx.AsyncBaseTransport):
    def __init__(self,session):
        self.session=session
        self.tmp=tempfile.TemporaryDirectory(dir='/private/tmp')
        self.path=Path(self.tmp.name)/'q.sock'
        self.queue=aio.Queue()
        self.process=None
        self.pump=None

    async def start(self):
        self.process=await aio.create_subprocess_exec(sys.executable,'-u',str(Path(__file__).resolve()),str(self.path),
                                                      stdout=aio.subprocess.PIPE)
        if await aio.wait_for(self.process.stdout.readline(),20)!=b'ready\n':raise RuntimeError('gateway startup')
        r,w=await aio.open_unix_connection(self.path)
        w.write(line(dict(feed=True)))
        self.pump=aio.create_task(self.send_frames(r,w))
        self.session.log('gateway_started',pid=self.process.pid,clock=time.monotonic())

    async def send_frames(self,r,w):
        last=None
        try:
            while item:=await self.queue.get():
                n,ms,jpg,inputs,after=item
                blob=b'' if jpg==last else jpg
                last=jpg
                w.write(line(dict(n=n,ms=ms,size=len(blob),inputs=inputs,after=after)))
                w.write(blob)
                await w.drain()
            w.write_eof()
            return json.loads(await r.readline())['through']
        finally:w.close()

    def push(self,*item):
        if self.pump.done():self.pump.result()
        self.queue.put_nowait(item)

    async def handle_async_request(self,request):
        r,w=await aio.open_unix_connection(self.path)
        try:
            raw=request.content
            w.write(line(dict(bytes=len(raw))))
            w.write(raw)
            await w.drain()
            while True:
                msg=await r.readline()
                if not msg:raise RuntimeError('gateway stream closed before response')
                data=json.loads(msg)
                if data.get('sent'):
                    await request.extensions['trace']('http11.send_request_body.complete',{})
                else:return httpx.Response(data['status'],stream=Stream(r,w))
        except BaseException:
            w.close()
            raise

    async def aclose(self):
        try:
            if self.pump:
                self.queue.put_nowait(None)
                through=await aio.wait_for(self.pump,15)
                if through!=self.session.frames[-1].n:raise RuntimeError('incomplete feed')
        finally:
            if self.process and self.process.returncode is None:
                self.process.terminate()
                await self.process.wait()
            log=self.path.parent/'events.jsonl'
            if log.exists():(self.session.out/'gateway.jsonl').write_bytes(log.read_bytes())
            self.tmp.cleanup()

if __name__=='__main__':aio.run(serve(sys.argv[1]))
