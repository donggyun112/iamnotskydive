import unittest,tempfile,base64,json
from pathlib import Path
import cv2 as cv
import numpy as np
from temporal import Timeline,decode
from frame_stream import unpack,parts,picture
from conversation import encode

class Frames(unittest.TestCase):
    def test_exact_interval_and_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            timeline=Timeline(root)
            timeline.all_frames=True
            original=[]
            for i in range(1,133):
                a=np.zeros((80,100,3),np.uint8)
                if i==2:a[0,0,2]=1
                if i==4:a[-1,-1]=255;a[1,1]=255
                if i>80:a=np.full((40,60,3),5,np.uint8)
                if i==15:a[10:30,10:20]=70
                blob=cv.imencode('.png',a)[1].tobytes()
                original.append(a)
                timeline.publish(timeline.append(i,33*i,blob))
            for end in (4,73,132):
                interval,rows=timeline.window(end)
                self.assertEqual((interval,rows),timeline.window(end))
                content=[dict(type='text',text=encode(dict(interval=interval,changes=rows)).decode()),
                         *parts(root,interval,rows),picture(cv.imencode('.png',original[end-1])[1].tobytes(),'png')]
                for row,current in unpack(content):
                    np.testing.assert_array_equal(current,original[row['frame']-1])
                timeline.commit(end)
            self.assertFalse(timeline.events)
