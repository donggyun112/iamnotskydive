"""Responses WebSocket transport. Offline: no network, no real key."""
import asyncio, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'code'))
import terra_ws
from wire import post


class FakeServer:
    """Records what every connection sends. Completes each request at once unless manual."""
    def __init__(self, auto=None):
        self.sent, self.connections, self.via, self.auto = [], [], [], auto

    async def connect(self, *args, **kwargs):
        self.connections.append(FakeWS(self))
        return self.connections[-1]

    def lane(self, n):
        return f'lane-{self.connections.index(self.via[n - 1])}'

    async def answer(self, n, output, kind='response.completed'):
        if output:
            await self.via[n - 1].inbox.put(json.dumps({'type': 'response.output_text.delta', 'delta': output}))
        response = {'id': f'resp_{n}', 'usage': {'input_tokens': 5, 'output_tokens': 2}}
        await self.via[n - 1].inbox.put(json.dumps({'type': kind, 'response': response}))


class FakeWS:
    def __init__(self, server):
        self.server, self.inbox, self.closed = server, asyncio.Queue(), False

    async def send(self, data):
        self.server.sent.append(json.loads(data))
        self.server.via.append(self)
        if self.server.auto is not None:
            await self.server.answer(len(self.server.sent), self.server.auto)

    async def __aiter__(self):
        while (data := await self.inbox.get()) is not None:
            yield data

    async def close(self):
        self.closed = True
        await self.inbox.put(None)


def user(text):
    return {'role': 'user', 'content': [{'type': 'text', 'text': text}]}


def reply(text):
    return {'role': 'assistant', 'content': text}


def body(messages, **extra):
    return dict(model='openai/gpt-6.1-terra', temperature=0, reasoning={'enabled': False},
                max_tokens=768, messages=list(messages), **extra)


def texts(payload):
    return [m['content'][0]['text'] if isinstance(m['content'], list) else m['content'] for m in payload['input']]


class Transport(unittest.IsolatedAsyncioTestCase):
    async def open(self, chain='1', auto=None):
        env = patch.dict(os.environ, TERRA_WS_CHAIN=chain, OPENAI_API_KEY='test-key')
        env.start()
        self.addCleanup(env.stop)
        ws = FakeServer(auto)
        sock = terra_ws.Socket()
        with patch('terra_ws.connect', ws.connect):
            await sock.open(SimpleNamespace(log=Mock(), logfile=SimpleNamespace(closed=False)))
        self.addAsyncCleanup(sock.close)
        return sock, ws

    async def start(self, sock, ws, messages):
        context = sock.stream(body(messages), len(ws.sent) + 1)
        await context.__aenter__()
        return context, len(ws.sent)

    async def finish(self, sock, ws, turn, output, kind='response.completed'):
        context, n = turn
        await ws.answer(n, output, kind)
        while ws.lane(n) in sock.pending:
            await asyncio.sleep(0)
        await context.__aexit__(None, None, None)

    async def one(self, sock, ws, messages, output, kind='response.completed'):
        turn = await self.start(sock, ws, messages)
        await self.finish(sock, ws, turn, output, kind)
        return ws.sent[turn[1] - 1]

    async def test_sends_only_new_items_and_falls_back(self):
        sock, ws = await self.open()
        history = [user('a')]
        sent = [await self.one(sock, ws, history, 'move1,1')]
        history += [reply('move1,1'), user('b')]
        sent.append(await self.one(sock, ws, history, ''))       # chain
        history += [user('c')]
        sent.append(await self.one(sock, ws, history, 'click'))  # empty reply omitted locally: chain
        history += [reply('clic'), user('d')]
        sent.append(await self.one(sock, ws, history, 'x'))      # local reply differs: full
        history += [reply('x'), user('e')]
        sent.append(await self.one(sock, ws, history, 'y', 'response.incomplete'))
        history += [user('f')]
        sent.append(await self.one(sock, ws, history, 'z'))      # previous not completed: full
        sent.append(await self.one(sock, ws, [user('new'), reply('z'), user('g')], 'w'))
        ids = [p.get('previous_response_id') for p in sent]
        self.assertEqual(ids, [None, 'resp_1', 'resp_2', None, 'resp_4', None, None])
        self.assertEqual([texts(sent[i]) for i in (1, 2, 4)], [['b'], ['c'], ['e']])
        self.assertEqual(len(texts(sent[5])), 9)
        self.assertEqual(sent[1]['max_output_tokens'], 768)
        self.assertFalse(sent[0]['store'])
        self.assertNotIn('stream_id', sent[0])

    async def test_overlapping_requests_keep_one_chain_per_lane(self):
        sock, ws = await self.open()
        history = [user('u1')]
        await self.one(sock, ws, history, 'o1')
        history += [reply('o1'), user('u2')]
        two = await self.start(sock, ws, history)
        history += [user('u3')]
        three = await self.start(sock, ws, history)
        self.assertNotEqual(ws.lane(2), ws.lane(3))
        self.assertEqual(ws.sent[1]['previous_response_id'], 'resp_1')
        self.assertNotIn('previous_response_id', ws.sent[2])
        await self.finish(sock, ws, two, 'o2')
        await self.finish(sock, ws, three, 'o3')
        history += [reply('o2'), reply('o3'), user('u4')]
        four = await self.start(sock, ws, history)
        history += [user('u5')]
        five = await self.start(sock, ws, history)
        self.assertEqual((ws.sent[3]['previous_response_id'], texts(ws.sent[3])), ('resp_3', ['o2', 'u4']))
        self.assertEqual((ws.sent[4]['previous_response_id'], texts(ws.sent[4])), ('resp_2', ['u3', 'o3', 'u4', 'u5']))
        await self.finish(sock, ws, four, 'o4')
        await self.finish(sock, ws, five, 'o5')

    async def test_requests_in_flight_use_their_own_connections(self):
        sock, ws = await self.open()
        turns = [await self.start(sock, ws, [user(str(i))]) for i in range(4)]
        self.assertEqual(len(ws.connections), 4)
        self.assertCountEqual(ws.via, ws.connections)
        await ws.connections[ws.connections.index(ws.via[0])].close()   # one lane drops
        with self.assertRaisesRegex(RuntimeError, 'WebSocket closed'):
            async for _ in sock.lines(sock.pending[ws.lane(1)], 1):
                pass
        for turn in turns[1:]:                                          # the others still finish
            await self.finish(sock, ws, turn, 'ok')
        self.assertEqual(len(sock.last), 3)

    async def test_failed_connection_closes_the_others(self):
        server = FakeServer()

        async def connect(*args, **kwargs):
            if len(server.connections) == 3:
                raise OSError('refused')
            return await server.connect()

        with patch('terra_ws.connect', connect), patch('terra_ws.openai_key', return_value='fake'):
            with self.assertRaises(OSError):
                await terra_ws.Socket().open(SimpleNamespace(log=Mock()))
        self.assertEqual([c.closed for c in server.connections], [True] * 3)

    async def test_chaining_is_off_by_default(self):
        sock, ws = await self.open(chain='0')
        await self.one(sock, ws, [user('a')], 'm')
        second = await self.one(sock, ws, [user('a'), reply('m'), user('b')], 'n')
        self.assertNotIn('previous_response_id', second)
        self.assertEqual(texts(second), ['a', 'm', 'b'])

    async def test_only_the_first_request_of_a_task_thinks(self):
        sock, ws = await self.open(chain='0', auto='move1,1\n')
        for step in (1, 2, 'note'):
            async with sock.stream(body([user('goal')]), step) as response:
                async for _ in response.aiter_lines():
                    pass
        first, *later = ws.sent
        self.assertEqual(first['reasoning'], {'effort': 'high'})
        self.assertFalse({'temperature', 'max_output_tokens'} & set(first))
        for sent in later:
            self.assertEqual((sent['reasoning'], sent['temperature'], sent['max_output_tokens']), ({'effort': 'none'}, 0, 768))

    async def test_unsupported_bodies_are_refused(self):
        sock, ws = await self.open()
        for bad in (body([user('a')], response_format={'type': 'json_schema'}),
                    dict(body([user('a')]), model='qwen/qwen4-35b-a3b')):
            with self.assertRaises(ValueError):
                async with sock.stream(bad, 1):
                    pass
        self.assertEqual(ws.sent, [])

    async def test_post_streams_commands_over_the_socket(self):
        sock, ws = await self.open(auto='move1,2\nclick\n')
        s = SimpleNamespace(compact_progress=True, parallel_dsl=True, log=Mock(), accept=Mock(),
                            observe_goal=Mock(), goal='test', decision=None)
        channel = SimpleNamespace(s=s, socket=sock, attempt=1, chat=SimpleNamespace(integrated=True), before_input=None)
        with patch.dict(os.environ, PARALLEL_DSL='1', INPUT_CONTRACT='skydive'):
            obj, sent, received = await post(channel, 'chat/completions', body([user('a')]), 1)
        self.assertEqual(obj['stream_text'], 'move1,2\nclick\n')
        self.assertEqual([c.args[1]['action'] for c in s.accept.call_args_list], ['move', 'click'])
        self.assertEqual(obj['usage']['prompt_tokens'], 5)
        self.assertLessEqual(sent, received)

    async def test_a_move_already_in_effect_is_not_a_format_error(self):
        from scheduling import Duplicate
        for skip, expected in ((Duplicate('same target'), None), (ValueError('bad move'), 'bad move')):
            sock, ws = await self.open(auto='move1,2\n')
            s = SimpleNamespace(compact_progress=True, parallel_dsl=True, log=Mock(), accept=Mock(side_effect=skip),
                                observe_goal=Mock(), goal='test', decision=None, protocol_error=None)
            channel = SimpleNamespace(s=s, socket=sock, attempt=1, chat=SimpleNamespace(integrated=True), before_input=None)
            with patch.dict(os.environ, PARALLEL_DSL='1', INPUT_CONTRACT='skydive'):
                await post(channel, 'chat/completions', body([user('a')]), 1)
            self.assertEqual(s.protocol_error, expected)
            self.assertEqual(any(c.args[0] == 'format_error' for c in s.log.call_args_list), expected is not None)


FAKE_SESSION = """export const connect = () => ({
  async *stream(body) {
    if (body.input.at(-1).content === 'fail') throw Object.assign(new Error('limit'), { code: 'usage_limit_reached' });
    yield { type: 'response.created' };
    yield { type: 'response.output_text.delta', delta: JSON.stringify(body) };
    yield { type: 'response.output_item.done', item: { type: 'message', id: 'm' + body.input.length } };
    yield { type: 'response.done', response: { id: 'r', usage: { input_tokens: 5, output_tokens: 2 } } };
  },
  close() {},
});
"""


class Codex(unittest.IsolatedAsyncioTestCase):
    async def test_requests_go_through_the_codex_direct_session(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'src').mkdir()
            (Path(folder) / 'src/session.ts').write_text(FAKE_SESSION)
            (Path(folder) / 'package.json').write_text('{"type":"module"}')
            sock = terra_ws.Socket()
            s = SimpleNamespace(log=Mock(), logfile=SimpleNamespace(closed=False))
            # No API key is read on this path.
            with patch.dict(os.environ, TERRA_CODEX=folder, TERRA_WS_CHAIN='0',
                            TERRA_CODEX_MODEL='gpt-6-luna'), \
                    patch.object(terra_ws, 'openai_key', side_effect=AssertionError):
                await sock.open(s)

                async def ask(text, step, history=()):
                    request = dict(model='openai/gpt-6.1-terra', temperature=.3, max_tokens=50, messages=[
                        dict(role='system', content='rules'), *history, dict(role='user', content=text)])
                    async with sock.stream(request, step) as response:
                        return [json.loads(l[5:]) async for l in response.aiter_lines() if l != 'data:[DONE]']
                try:
                    replies = await asyncio.gather(*(ask(f'q{i}', i) for i in range(4)))
                    for i, reply in enumerate(replies):
                        sent = json.loads(reply[0]['choices'][0]['delta']['content'])
                        self.assertEqual(sent['model'], 'gpt-6-luna')
                        self.assertEqual(sent['instructions'], 'rules')
                        self.assertEqual(sent['input'], [dict(role='user', content=f'q{i}')])
                        self.assertEqual(sent['service_tier'], 'priority')
                        self.assertFalse({'temperature', 'max_output_tokens'} & sent.keys())
                        self.assertEqual(reply[-1]['usage']['prompt_tokens'], 5)
                    # The service's own item goes back in place of its text, so the session can send only what is new.
                    said = (await ask('one', 7))[0]['choices'][0]['delta']['content']
                    history = [dict(role='user', content='one'), dict(role='assistant', content=said + '\n')]
                    sent = json.loads((await ask('two', 8, history))[0]['choices'][0]['delta']['content'])
                    self.assertEqual(sent['input'], [history[0], dict(type='message', id='m1'), dict(role='user', content='two')])
                    unknown = [dict(role='assistant', content='from another lane')]
                    sent = json.loads((await ask('three', 9, unknown))[0]['choices'][0]['delta']['content'])
                    self.assertEqual(sent['input'][0], unknown[0])
                    with self.assertRaises(RuntimeError):
                        await ask('fail', 5)
                    self.assertEqual(s.log.call_args_list[-1].kwargs['code'], 'usage_limit_reached')
                    self.assertTrue(await ask('after', 6))
                finally:
                    await sock.close()


class Key(unittest.TestCase):
    def test_openrouter_key_is_never_sent_to_openai(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / '.env'
            env.write_text('LLM_API_KEY=sk-or-fake\n')
            with patch.dict(os.environ, DOT_ENV=str(env), OPENAI_API_KEY=''):
                with self.assertRaises(RuntimeError):
                    terra_ws.openai_key()
                env.write_text('LLM_API_KEY=fake-direct\n')
                self.assertEqual(terra_ws.openai_key(), 'fake-direct')
                env.write_text('LLM_API_KEY=sk-or-fake\nOPENAI_API_KEY="fake-openai"\n')
                self.assertEqual(terra_ws.openai_key(), 'fake-openai')


if __name__ == '__main__':
    unittest.main()
