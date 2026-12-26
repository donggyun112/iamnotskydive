import base64
import copy
import os
import unittest
from unittest.mock import patch

import cv2 as cv
import numpy as np
from freefall_input import visual_history
from temporal import decode


def observation(a):
    url='data:image/png;base64,'+base64.b64encode(cv.imencode('.png',a)[1]).decode()
    return dict(role='user',content=[dict(type='text',text='capture_ms=50'),
                                     dict(type='image_url',image_url=dict(url=url))])


class DeltaHistory(unittest.TestCase):
    @patch.dict(os.environ,SKYDIVE_ACCUMULATE_IMAGES='paired',SKYDIVE_DELTA_HISTORY='1')
    def test_replay(self):
        a=np.random.default_rng(1).integers(0,256,(100,100,3),dtype=np.uint8)
        b=a.copy()
        b[4:18,8:28,0]^=1
        users=list(map(observation,[a,a,b,255-b,b[:40]]))
        turns=[dict(user=u,assistant=dict(role='assistant',content='move1,1')) for u in users]
        original=copy.deepcopy(turns)
        current=observation(b)
        history=visual_history(turns,current)
        self.assertEqual(history[0],users[0])
        self.assertEqual(history[1::2],[t['assistant'] for t in turns])
        self.assertTrue(all(p['type']=='text' for p in history[2]['content']))
        self.assertIn('(8, 4, 20, 14)',history[4]['content'][1]['text'])
        url=history[4]['content'][-1]['image_url']['url']
        restored=a.copy()
        restored[4:18,8:28]=decode(base64.b64decode(url.split(',')[1]))
        np.testing.assert_array_equal(restored,b)
        self.assertEqual(history[6::2],users[3:])
        self.assertEqual(current,observation(b))
        self.assertEqual(turns,original)
        with patch.dict(os.environ,SKYDIVE_DELTA_HISTORY='0'):
            self.assertEqual(visual_history(turns)[::2],users)
