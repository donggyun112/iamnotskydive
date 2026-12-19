import asyncio,unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,Mock
from mouse import send
from pointer_path import samples,waypoints
from integrated_stream import format_stream
from scheduling import dependency

class PathTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.a=dict(action='path',interpolation='smooth',points=[[20,30],[200,30],[200,200],[20,200],[20,30]])
        self.screen=(1000,1000)
    def test_interpolation(self):
        path=samples(self.a,self.screen)
        remaining=path.copy()
        for p in waypoints(self.a,self.screen):remaining=remaining[remaining.index(p)+1:]
        self.assertFalse(remaining)
        self.assertLess(min(y for x,y in path),30)
        self.assertEqual(min(y for x,y in samples(dict(self.a,interpolation='linear'),self.screen)),30)
        for points in ([[0,0],[1,1001]],[[0,0],[0,0]],[[True,0],[1,2]],[[0,0],[1]]):
            with self.assertRaises(ValueError):samples(dict(self.a,points=points),self.screen)
    def test_contract(self):
        node=format_stream(compact=True,visual=True,targets={})['json_schema']['schema']
        commands=node['properties']['decision']['anyOf'][2]['properties']['commands']['items']['anyOf']
        path=next(c for c in commands if 'path' in c['properties']['action']['enum'])
        self.assertIn('prediction',path['required'])
        s=NS(history=[dict(status='in flight',action=self.a,step=1)],boundary=0,prior=1,finished=0,held=True,screen=self.screen)
        self.assertTrue(dependency(s,self.a))
        self.assertIsNone(dependency(s,dict(action='click',x=10,y=10)))
    async def test_release(self):
        mouse=NS(move=AsyncMock(side_effect=[None,RuntimeError('test')]),down=AsyncMock(),up=AsyncMock())
        s=NS(p=NS(mouse=mouse),screen=self.screen,cursor=(20,30),held=False,log=Mock(),move_interval_ms=4)
        with self.assertRaises(RuntimeError):
            await send(s,self.a,dict(step=1),asyncio.get_running_loop().create_future())
        mouse.up.assert_awaited_once()
        self.assertFalse(s.held)
