import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from watch import Session,SYS
from steering import Channel
from test_interrupt import frame,OBS

class Chronology(unittest.IsolatedAsyncioTestCase):
    async def test_observation_without_command_survives_next_request(self):
        seen=[]
        async def handler(req):
            seen.append(json.loads(req.content))
            await req.extensions['trace']('http11.send_request_body.complete',{})
            raw=OBS
            if len(seen)==2:raw+='{"action":"move","x":30,"y":400}'
            data=json.dumps(dict(choices=[dict(delta=dict(content=raw))]))
            return httpx.Response(200,text='data: '+data+'\n\ndata: [DONE]\n\n')
        with tempfile.TemporaryDirectory() as folder:
            s=Session(None,Path(folder),'generic',None)
            self.addCleanup(s.logfile.close)
            s.stop=None
            with patch('steering.api_key',return_value='fake'):c=Channel(s,SYS)
            await c.close()
            c.http=httpx.AsyncClient(base_url='https://example.invalid/',transport=httpx.MockTransport(handler))
            self.addAsyncCleanup(c.close)
            for i in (1,2,3):
                f=frame(i%2+1)
                f.n=i
                s.frames.append(f)
                s.count=0
                state=dict(goal='generic',asset=None,latest_frame=i,latest=f.obs,history=[row.copy() for row in s.history])
                s.snapshot(i,state,f)
                await c.turn(i,state)
            self.assertEqual(len({b['session_id'] for b in seen}),1)
            m=seen[-1]['messages']
            self.assertEqual([json.loads(v['content'][0]['text'])['latest_frame'] for v in m if v['role']=='user'],[1,2,3])
            replies=[json.loads(l)['action'] for v in m if v['role']=='assistant' for l in v['content'].splitlines()]
            self.assertEqual(replies,['observe','observe','move'])
            self.assertEqual(s.queue.qsize(),1)
            self.assertEqual(s.timeline.committed,3)
            f=frame(2)
            f.n=4
            state=dict(goal='generic',asset=None,latest_frame=4,latest=f.obs,history=[row.copy() for row in s.history])
            s.snapshot(4,state,f)
            with patch.dict('os.environ',TIMELINE_VIEW='1'):
                fresh=c.chat.prepare(4,state)
            self.assertEqual(fresh['session_id'],seen[0]['session_id'])
            self.assertEqual([v['role'] for v in fresh['messages']],['system','user'])
            parts=fresh['messages'][-1]['content']
            self.assertNotIn('past_goal_observations',json.dumps(parts))
            self.assertTrue(any(p['type']=='image_url' for p in parts))
            self.assertEqual(json.loads(parts[-2]['text'])['executions'][0]['action'],s.history[0]['action'])
            self.assertEqual(len(c.chat.data['turns']),3)

    async def test_direct_input_and_terminal_evidence(self):
        seen=[]
        replies=[dict(action='click',x=50,y=70),dict(action='done'),
                 dict(action='done',visible='result',criteria=[dict(name='outcome',state='met',evidence='result')])]
        async def handler(req):
            seen.append(json.loads(req.content))
            await req.extensions['trace']('http11.send_request_body.complete',{})
            data=json.dumps(dict(choices=[dict(delta=dict(content=json.dumps(replies.pop(0))))]))
            return httpx.Response(200,text='data: '+data+'\n\ndata: [DONE]\n\n')
        with tempfile.TemporaryDirectory() as folder,patch.dict('os.environ',DIRECT_COMMANDS='1'):
            s=Session(None,Path(folder),'generic',None)
            self.addCleanup(s.logfile.close)
            s.stop=None
            with patch('steering.api_key',return_value='fake'):c=Channel(s,SYS)
            await c.close()
            c.http=httpx.AsyncClient(base_url='https://example.invalid/',transport=httpx.MockTransport(handler))
            self.addAsyncCleanup(c.close)
            for i in (1,2,3):
                f=frame(1)
                f.n=i
                f.finished=s.finished
                s.frames.append(f)
                s.count=0
                state=dict(goal='generic',asset=None,latest_frame=i,latest=f.obs,history=[row.copy() for row in s.history])
                s.snapshot(i,state,f)
                await c.turn(i,state)
                if i==1:
                    self.assertEqual(s.queue.qsize(),1)
                    s.finished=1
                    s.history[0]['status']='ACK'
                self.assertEqual(s.stop,'done' if i==3 else None)
            self.assertTrue(all(b['reasoning']=={'enabled':False} for b in seen))
            self.assertEqual(len({b['session_id'] for b in seen}),1)
