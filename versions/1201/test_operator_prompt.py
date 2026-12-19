import hashlib, json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from conversation import Conversation
from integrated_stream import compact_contract
from operator_prompt import compose, POLICY
from history_codec import pack

class PolicyTest(unittest.TestCase):
    def test_bound_to_session(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,INTEGRATED='1'):
            p=Path(root)
            base=compact_contract()
            system,version=compose(base)
            self.assertEqual(version,hashlib.sha256(system.encode()).hexdigest())
            c=Conversation(p,system,'goal',None)
            self.assertTrue(system.startswith(base))
            self.assertEqual(system.count(POLICY.read_text().strip()),1)
            self.assertEqual(pack(c.messages())[0],dict(role='system',content=system))
            self.assertEqual(json.loads(c.path.read_text())['config']['system'],system)
            edited=p/'other.md'
            edited.write_text('Different policy')
            with patch('operator_prompt.POLICY',edited):
                changed,new=compose(base)
                self.assertNotEqual(version,new)
                self.assertEqual(c.messages()[0]['content'],system)
                with self.assertRaises(RuntimeError):
                    Conversation(p,changed,'goal',None)
                edited.write_text('   ')
                with self.assertRaises(ValueError):compose(base)

    def test_capture_overlaps_input(self):
        from operator_prompt import situation
        start=dict(cursor=[100,250],left_down=False,running=None,finished=2,accepted=2)
        end=dict(start,left_down=True,running=3,accepted=3)
        now=dict(start,finished=3,accepted=4,cursor=[400,500])
        state=dict(latest=dict(start,after_capture=end),executor_now=now,
                   latest_frame=91,capture_ms=3170,history=[
                       dict(step=3,action=dict(action='drag'),status='ACK'),
                       dict(step=4,action=dict(action='click'),status='queued')])
        text=situation(state)
        self.assertIn('capture end (100,250) down, running #3',text)
        self.assertIn('planning (400,500) up',text)
        self.assertIn('#3 drag ACK, #4 click queued',text)
        self.assertNotIn('success',text)
