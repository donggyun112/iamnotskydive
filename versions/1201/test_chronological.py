import json,tempfile,unittest
from pathlib import Path
from conversation import Conversation,fingerprint
from chronological import replay
from frame_stream import picture,pixels,cv,np

class ReplayTest(unittest.TestCase):
    def test_held_command_keeps_raw_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            c=Conversation(Path(tmp),'system','goal',None)
            for i,raw in enumerate(['{"observation":{},"decision":{"commands":[]}}','', '{"decision":{}}'],1):
                user=dict(role='user',content=str(i))
                body=dict(session_id=c.data['session_id'],messages=c.messages()+[user])
                result=dict(choices=[dict(message=dict(content=''))],stream_text=raw)
                accepted,_=c.finish(i,dict(latest_frame=i,history=[],full_history=True),body,result,i,i+1)
                self.assertEqual(accepted,'')
                self.assertEqual(fingerprint(c.messages()),c.data['turns'][-1]['next_prefix'])
                self.assertEqual(c.messages()[1:],list(replay(c.data['turns'])))
    def test_sheet_order(self):
        images=[picture(cv.imencode('.png',np.full((32,32,3),i,np.uint8))[1].tobytes(),'png') for i in range(6)]
        turn=dict(user=dict(role='user',content=images),assistant=dict(role='assistant',content='original'))
        user,reply=replay([turn],4)
        self.assertEqual(reply,turn['assistant'])
        sheets=[pixels(c) for c in user['content'] if c['type']=='image_url']
        self.assertEqual([int(i[y,x,0]) for i in sheets for y in range(0,len(i),32) for x in (0,32)],list(range(6)))
