"""Pictures of what the latest commands did (SKYDIVE_SHOW_RESULTS=1)."""
import asyncio,base64,json,os,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2,numpy as np
import pace,results,rolling
import test_input_contract as contract
from test_pace import ON

def shot(value,size=(1376,890)):
    ok,data=cv2.imencode('.png',np.full((size[1],size[0],3),value,np.uint8))
    return base64.b64encode(data.tobytes()).decode()

def row(step,command,start,status='ACK',**act):
    act=dict(dict(action=command.split(' ')[0]),**act)
    return dict(step=step,action=act,command=command,status=status,start_ms=start,receipt_ms=start+10)

def move(step,start,x,y):return row(step,'move',start,x=x,y=y,image_size=[1024,660])

class Pictures(unittest.TestCase):
    def play(self,history,frames):
        s=SimpleNamespace(started=0,history=history,finished=0,frames=[])
        r=results.Results()
        for n,(at,finished,value) in enumerate(frames,1):
            s.finished=finished
            s.frames.append(SimpleNamespace(n=n,at=at/1000,finished=finished,pic=shot(value)))
            r.update(s)
        return r,s

    def shades(self,r):
        return [int(r.tile(i)[60,120,0]) for i in r.items]

    def test_each_command_gets_the_last_screen_before_the_next_one(self):
        history=[move(1,100,500,400),row(2,'click',110,x=9,y=9,at_cursor=True),row(3,'text 48',600)]
        r,s=self.play(history,[(50,0,10),(130,2,20),(300,2,30),(590,2,40),(650,3,50)])
        self.assertEqual(self.shades(r),[40,50])                # the move has no picture of its own
        self.assertEqual([i['point'][:2] for i in r.items],[(500,400)]*2)
        s.frames.append(SimpleNamespace(n=6,at=.9,finished=3,pic=shot(60)))
        r.update(s)
        self.assertEqual(self.shades(r),[40,60])                # the last command keeps following the screen

    def test_a_quick_next_command_leaves_the_first_later_screen(self):
        history=[move(1,100,5,5),row(2,'click',110),row(3,'text a',125)]
        r,_=self.play(history,[(50,0,10),(140,3,20),(200,3,30)])
        self.assertEqual(self.shades(r),[20,30])

    def test_only_commands_that_ran_and_only_the_latest(self):
        history=[move(1,0,5,5),row(2,'click',10,'superseded')]+[row(k,'click',10*k) for k in range(3,40)]
        r,_=self.play(history,[(1000,39,20)])
        self.assertEqual([i['row']['step'] for i in r.items],list(range(40-results.LAST,40)))
        sheet=cv2.imdecode(np.frombuffer(r.jpeg(),np.uint8),1)
        self.assertEqual(sheet.shape[:2],(6*114,4*252))
        self.assertIsNone(results.Results().jpeg())

    def test_caption(self):
        self.assertEqual(results.caption(row(1,'text 48',0),(5,6)),'10ms text 48 at 5,6')
        self.assertIn('text (2 characters)',results.caption(row(1,'text 코드',0),(5,6)))   # the font has no Korean

class Requests(contract.Contract):
    async def test_only_the_request_carries_it_and_only_while_still(self):
        for state,env,images in (('work',dict(SKYDIVE_SHOW_RESULTS='1'),2),
                                        ('track',dict(SKYDIVE_SHOW_RESULTS='1'),1),
                                        ('work',{},1)):
            with self.subTest(state=state,env=env),patch.dict(os.environ,dict(ON,**env)),patch.object(pace.Pace,'update'),\
                    patch.object(pace.Pace,'switch'),patch.object(results.Results,'jpeg',return_value=b'jpeg'):
                s=self.s
                s.stop=s.pace=None
                seen=[]
                class Channel:
                    async def post(self,path,body,step):
                        self.s.request_attempt=step
                        seen.append(body)
                        s.stop='done'
                        return dict(choices=[dict(message=dict(content=''))],stream_text=''),0,1
                s.channel=Channel()
                s.channel.chat=contract.Conversation(self.tmp.name,contract.compact_contract(),'test',None)
                first=pace.Pace.__init__
                def start(p):
                    first(p)
                    p.state=state
                with patch.object(pace.Pace,'__init__',start):
                    frame=self.capture()
                    frame.delta=dict(pixels=0)
                    s.frames.append(frame)
                    (Path(self.tmp.name)/f'frame-{frame.n}.jpg').write_bytes(b'fake')
                    await asyncio.wait_for(rolling.run(s),5)
                user=seen[0]['messages'][-1]['content']
                self.assertEqual(sum(p['type']=='image_url' for p in user),images)
                stored=s.channel.chat.data['turns'][-1]['user']['content']
                self.assertEqual(sum(p['type']=='image_url' for p in stored),1)
                self.assertNotIn(results.LABEL,json.dumps(stored))
                s.channel.chat.path.unlink()       # the next case starts a new conversation

for name in dir(contract.Contract):  # the inherited tests already run in their own module
    if name.startswith('test_'):setattr(Requests,name,None)

if __name__=='__main__':unittest.main()
