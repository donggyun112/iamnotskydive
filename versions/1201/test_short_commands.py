import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from short_commands import Commands
from wire import post


class ShortCommands(unittest.IsolatedAsyncioTestCase):
    def test_stream(self):
        parser=Commands('goal')
        self.assertEqual(list(parser.feed('click 123,4')),[])
        self.assertEqual(list(parser.feed('56\n')),[dict(action='click',x=123,y=456)])
        parser.finish()
        with self.assertRaises(ValueError):
            list(parser.feed('click 200,400\n'))

    def test_invalid(self):
        for line in ['click 1001,2','move -1,5','drag 1,2','key Invalid','done','click 1,2; click 3,4']:
            with self.subTest(line=line),self.assertRaises(ValueError):
                list(Commands('goal').feed(line+'\n'))

    async def test_stop_and_truncation(self):
        for reason in ['length','stop']:
            chunks=[dict(delta=dict(content='click 123,4')),dict(delta={},finish_reason=reason)]
            body=''.join('data: '+json.dumps(dict(choices=[c]))+'\n\n' for c in chunks)+'data: [DONE]\n\n'
            state=SimpleNamespace(goal='goal',log=Mock(),accept=Mock())
            transport=httpx.MockTransport(lambda req:httpx.Response(200,text=body))
            async with httpx.AsyncClient(transport=transport) as client:
                channel=SimpleNamespace(http=client,s=state,attempt=1,chat=SimpleNamespace(dsl=True))
                await post(channel,'https://example.invalid/test',dict(messages=[]),1)
            if reason=='length':state.accept.assert_not_called()
            else:state.accept.assert_called_once_with(1,dict(action='click',x=123,y=4))
