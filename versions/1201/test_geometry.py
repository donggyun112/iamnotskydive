import unittest
import numpy as np
from visual_geometry import diagonal_anchors, regions
from integrated_stream import execution_facts

class GeometryTest(unittest.TestCase):
    def test_diagonal_anchors_require_visible_stroke(self):
        image=np.full((500,1000,3),255,dtype=np.uint8)
        drag=dict(action='drag',x=100,y=200,toX=500,toY=600)
        history=[dict(action=drag,status='ACK')]
        self.assertEqual(diagonal_anchors(image,history),[])
        for x in range(100,501):image[50+x//2,x]=0
        points,=diagonal_anchors(image,history)
        self.assertEqual(points[4],[300,400])
        history[0]['status']='superseded'
        self.assertEqual(diagonal_anchors(image,history),[])

    def test_normalized_measurement_on_wide_screen(self):
        image=np.zeros((500,1200,3),dtype=np.uint8)
        image[110:315,240:1020]=(220,120,15)
        image[150:220,400:700]=(0,0,0)
        surfaces=regions(image)
        box=next(r['ltrb'] for r in surfaces if r['rgb']=='#0f78dc')
        self.assertTrue(all(abs(a-b)<=4 for a,b in zip(box,[200,220,850,630])))

    def test_empty_and_irregular(self):
        image=np.zeros((200,200,3),dtype=np.uint8)
        image[20:180,20:60]=255
        image[140:180,20:180]=255
        self.assertFalse(any(r['rgb']=='#ffffff' for r in regions(image)))

    def test_measurement_survives_projection_without_prior_opinion(self):
        r=dict(action=dict(action='drag',intent='success',expected_effect='other'),status='ACK',
               visual_result=dict(frame=43,changed_pixels=0,bounds=None))
        item=execution_facts([r])[0]
        self.assertEqual(item['visual_result'],r['visual_result'])
        self.assertEqual(item['action'],dict(action='drag'))
        self.assertEqual(r['action']['intent'],'success')

    def test_axis_measurements_do_not_invent_connections(self):
        from visual_geometry import nearby_edges
        image=np.zeros((400,500,3),dtype=np.uint8)
        image[50:71,40:61]=255
        image[80,40]=255
        image[87,60]=255
        rows=[dict(step=2,visual_result=dict(bounds=[40,50,61,71]))]
        self.assertEqual(nearby_edges(image,rows),[dict(step=2,below=[200,218])])
        image[87,60]=0
        self.assertEqual(nearby_edges(image,rows),[])
