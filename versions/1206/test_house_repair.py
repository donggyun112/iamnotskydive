import unittest
from unittest.mock import AsyncMock
from house_repair import deletion_hold

class HouseRepairTest(unittest.IsolatedAsyncioTestCase):
    async def test_blocks_full_canvas_but_not_local_delete(self):
        page=AsyncMock()
        page.evaluate.return_value=True
        self.assertIn('withheld',await deletion_hold(page,{'action':'key','value':'Backspace'}))
        self.assertIn('withheld',await deletion_hold(page,{'action':'hold','value':'Backspace'}))
        page.evaluate.return_value=False
        self.assertIsNone(await deletion_hold(page,{'action':'key','value':'Backspace'}))

    async def test_normal_inputs_do_not_probe_the_page(self):
        page=AsyncMock()
        for action in ({'action':'key','value':'Escape'},{'action':'key','value':'ctrl+z'},
                       {'action':'move'},{'action':'type','value':'Backspace'}):
            self.assertIsNone(await deletion_hold(page,action))
        page.evaluate.assert_not_awaited()
