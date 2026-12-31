"""Claude over its API, with an API key, in place of Terra. The requests are the same, only their form differs."""
import asyncio
from contextlib import suppress

import anthropic

from .terra import SILENCE, THINKING, setting

LONGEST = 64_000  # tokens of one reply, the reasoning included
CACHE = {'type': 'ephemeral'}


def api_key():
    key = setting('ANTHROPIC_API_KEY')
    if not key or not key.startswith('sk-ant-'):  # no other service's key is ever sent there
        raise RuntimeError('a Claude API key is needed in ANTHROPIC_API_KEY, or in the file DOT_ENV names')
    return key


async def models():
    async with anthropic.AsyncAnthropic(api_key=api_key()) as client:
        return [m.id async for m in client.models.list()]


def part(p):
    if p['type'] == 'input_text':
        return dict(type='text', text=p['text'])
    kind, data = p['image_url'].removeprefix('data:').split(';base64,', 1)
    return dict(type='image', source=dict(type='base64', media_type=kind, data=data))


def payload(messages, model, think):
    system, *rest = messages
    said = [dict(role=m['role'], content=m['content'] if isinstance(m['content'], str) else [part(p) for p in m['content']])
            for m in rest if not isinstance(m['content'], str) or m['content'].strip()]  # it accepts no blank text
    if said[0]['role'] == 'assistant':  # the plan stays when the screens before it have left
        said.insert(0, dict(role='user', content='Earlier screens are no longer shown.'))
    # Reasoning is never switched off: Haiku then began 23 of 41 replies with a sentence about the screen, 2 of 42 with low effort.
    return dict(model=model, max_tokens=LONGEST, output_config=dict(effort='high' if think else 'low'),
                system=[dict(type='text', text=system['content'], cache_control=CACHE)], messages=said, cache_control=CACHE)


class Claude:
    plans = True  # the first request of a task reasons

    def __init__(self, model):
        self.model = model

    async def open(self, log):
        self.log = log
        # A lost request is not sent again: by then there is a newer screen to ask about.
        self.client = anthropic.AsyncAnthropic(api_key=api_key(), max_retries=0)

    async def reply(self, messages, number, side=False, think=False):
        """Yields the text as it arrives. Ends only when the reply is complete."""
        think = think or self.plans and number == 1
        wait = THINKING if think else SILENCE
        self.log('sent', reply=number, messages=len(messages))
        try:
            async with self.client.messages.stream(**payload(messages, self.model, think), timeout=wait) as stream:
                events = aiter(stream)
                while event := await asyncio.wait_for(anext(events, None), wait):
                    if event.type == 'text':
                        yield event.text
                message = await stream.get_final_message()
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as error:
            status = getattr(error, 'status_code', None)
            self.log('service_error', reply=number, kind=type(error).__name__, code=status)
            if status and 400 <= status < 500 and status not in (408, 409, 429):
                raise  # asking again would not help
            raise TimeoutError('the service did not complete the reply') from error
        use = message.usage
        cached, written = use.cache_read_input_tokens or 0, use.cache_creation_input_tokens or 0
        self.log('usage', reply=number, kind=message.stop_reason, input=use.input_tokens+cached+written, cached=cached,
                 output=use.output_tokens)
        if message.stop_reason != 'end_turn':
            self.log('service_error', reply=number, kind=message.stop_reason, code=None)
            raise TimeoutError('the service did not complete the reply')

    async def close(self):
        with suppress(AttributeError):  # it was never opened
            await self.client.close()
