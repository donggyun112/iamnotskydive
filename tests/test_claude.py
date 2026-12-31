import json
import unittest
from unittest import mock

import anthropic
import httpx2

from engine import claude

SYSTEM = dict(role='system', content='rules')
SCREEN = dict(role='user', content=[dict(type='input_text', text='{}'), dict(type='input_image', image_url='data:image/jpeg;base64,QUJD')])


def events(*rows):
    return ''.join(f'event: {r["type"]}\ndata: {json.dumps(r)}\n\n' for r in rows)


def answer(*texts, stop='end_turn'):
    use = dict(input_tokens=5, cache_read_input_tokens=90, cache_creation_input_tokens=5, output_tokens=1)
    return events(
        dict(type='message_start', message=dict(id='m', type='message', role='assistant', model='x', content=[],
                                                stop_reason=None, stop_sequence=None, usage=use)),
        dict(type='content_block_start', index=0, content_block=dict(type='text', text='')),
        *(dict(type='content_block_delta', index=0, delta=dict(type='text_delta', text=t)) for t in texts),
        dict(type='content_block_stop', index=0),
        dict(type='message_delta', delta=dict(stop_reason=stop, stop_sequence=None), usage=dict(output_tokens=3)),
        dict(type='message_stop'))


class ClaudeTest(unittest.IsolatedAsyncioTestCase):
    def test_payload(self):
        blank, plan = dict(role='assistant', content='\n'), dict(role='assistant', content='plan 1. a')
        body = claude.payload([SYSTEM, plan, blank, SCREEN], 'claude-haiku-5-5', False)
        self.assertEqual([m['role'] for m in body['messages']], ['user', 'assistant', 'user'])  # it has to begin with the user
        self.assertEqual(body['messages'][-1]['content'][1]['source'], dict(type='base64', media_type='image/jpeg', data='QUJD'))
        self.assertNotIn('thinking', body)
        self.assertEqual(body['output_config'], dict(effort='low'))

    def test_key(self):
        for key in ('', 'sk-proj-x'):  # an OpenAI key is never sent to Anthropic
            with mock.patch.dict('os.environ', dict(ANTHROPIC_API_KEY=key), clear=True), self.assertRaises(RuntimeError):
                claude.api_key()

    async def ask(self, status, text):
        found, self.rows = claude.Claude('claude-opus-5-6'), []
        found.log = lambda event, **row: self.rows.append((event, row))
        kind = 'text/event-stream' if status == 200 else 'application/json'
        transport = httpx2.MockTransport(lambda request: httpx2.Response(status, text=text, headers={'content-type': kind}))
        found.client = anthropic.AsyncAnthropic(api_key='x', max_retries=0, http_client=httpx2.AsyncClient(transport=transport))
        try:
            return [t async for t in found.reply([SYSTEM, SCREEN], 2)]
        finally:
            await found.close()

    async def test_reply(self):
        self.assertEqual(await self.ask(200, answer('move1,', '2\n')), ['move1,', '2\n'])
        use = dict(self.rows)['usage']
        self.assertEqual((use['input'], use['cached']), (100, 90))

    async def test_lost(self):
        busy = json.dumps(dict(type='error', error=dict(type='overloaded_error', message='x')))
        for status, text in ((529, busy), (429, busy), (200, answer('a', stop='refusal')), (200, answer('a', stop='max_tokens'))):
            with self.subTest(status), self.assertRaises(TimeoutError):  # the engine asks again with a new screen
                await self.ask(status, text)
        with self.assertRaises(anthropic.AuthenticationError):  # that would not help here
            await self.ask(401, busy)


if __name__ == '__main__':
    unittest.main()
