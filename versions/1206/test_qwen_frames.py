import unittest
from types import SimpleNamespace
from qwen_frames import QwenFrames


def frame(n, pixels=40):
    return SimpleNamespace(n=n, at=10+n/10, pic=str(n), finished=0, delta=dict(pixels=pixels))


class Context(unittest.TestCase):
    def test_one_previous_two_changes_and_current(self):
        window=QwenFrames()
        def attach(n,pending=False):
            user=dict(content=[dict(type='text',text='meta'),dict(type='image_url'),dict(type='text',text='instructions')])
            ids=window.attach(user,frame(n),10,pending)
            parts=user['content']
            self.assertEqual(parts[-1]['text'],'instructions')
            self.assertEqual([p['type'] for p in parts[1:-1]],['text','image_url']*len(ids))
            for part,i in zip(parts[1:-1:2],ids):
                self.assertTrue(part['text'].endswith(f'frame={i} capture_ms={100*i}'))
            return ids
        self.assertEqual(attach(1),[1])
        window.begin(10.2)
        window.observe(frame(2,0))
        for n in range(3,7):window.observe(frame(n))
        self.assertEqual(attach(6,True),[1,4,5,6])
        self.assertEqual(window.start,10.6)
        self.assertEqual(attach(7),[6,7])
        self.assertIsNone(window.start)
