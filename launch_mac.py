"""Let the engine work on a goal on this Mac's whole main screen, with a pointer of its own.

Everything visible on that screen is sent to the model and kept in runs/, or by the app next to its settings. Close what must stay private first.
Without a goal, a field on the screen asks for one. Without options, what is chosen in its settings counts. Ctrl+C stops it."""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import engine
from engine import agents, bar, claude, login, settings, terra
from engine.desktop import Desktop

ROOT = Path(__file__).resolve().parent
APP = getattr(sys, 'frozen', False)  # made by app.spec
RECORDS = (settings.FILE.parent if APP else ROOT)/'runs'
if APP:  # what a terminal would have set
    import certifi
    os.environ['PATH'] += ''.join(f':{x}' for x in ('/opt/homebrew/bin', '/usr/local/bin', Path.home()/'.local/bin'))  # Claude Code and Codex
    os.environ.setdefault('SSL_CERT_FILE', certifi.where())


async def follow(parent, work):
    """Nobody can stop the work once the field or terminal that started it is gone."""
    while os.getppid() == parent:
        await asyncio.sleep(.3)
    work.cancel()


async def listen(words, screen):
    """The field sends a line of JSON for each thing the user adds: typed text, all the microphone heard, or whether it is on.
    And whether it has the keyboard."""
    lines = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    async for line in lines:
        line = json.loads(line)
        if 'listening' in line:
            words.listening = line['listening']
            if words.listening:
                words.heard = words.done = ''
            words.put_nowait('')  # play may be waiting
        elif 'field' in line:
            screen.field(line['field'])
        else:
            words.put_nowait(engine.Heard(line['heard']) if 'heard' in line else line['said'])


def folder():
    out = RECORDS/f'mac-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True, mode=0o700)
    print(out, flush=True)
    return out


def name(step):
    """The field shows it."""
    print('task', step, flush=True)


def draw(item):
    """The field draws it, so that it stays when the work is done."""
    print('ink', json.dumps(item), flush=True)


async def request(words):
    """The next thing the user wants: a goal, None when it is being said, or '' when nothing more can come."""
    while words.listening or not words.empty():
        text = await words.get()
        if not isinstance(text, engine.Heard):
            if text:
                return text
        elif words.news(text):
            words.put_nowait(text)
            return None
    return ''


async def play(goal, seconds, listening, **who):
    """One session for each request. What comes just as one ends is the next request."""
    words, status = engine.Words(), 'quiet'
    words.listening = listening and not goal  # started by the microphone button
    watch = asyncio.create_task(follow(os.getppid(), asyncio.current_task()))  # kept, or it could be collected
    async with Desktop(draw if listening else None) as screen:
        ear = asyncio.create_task(listen(words, screen)) if listening else None
        try:
            async with asyncio.timeout(seconds):
                while True:
                    if not goal:
                        if words.listening:
                            print('idle', flush=True)
                        goal = await request(words)
                    if goal == '':
                        return status
                    if listening:
                        name('')  # it has no plan yet
                    status = await engine.run(screen, goal, folder(), words=words, named=name if listening else None, **who)
                    goal = None
        except TimeoutError:
            return 'stopped'
        finally:
            watch.cancel()
            if ear:
                ear.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('goal', nargs='?', help='what to do')
    parser.add_argument('--seconds', type=float, help='stop after this time')
    parser.add_argument('--agent', choices=engine.AGENTS, help='let Claude Code or Codex do it, on its own login')
    parser.add_argument('--model', help='the model that agent or your ChatGPT plan uses. Without either, a Claude model to use with ANTHROPIC_API_KEY')
    parser.add_argument('--chatgpt', action='store_true', help='use your ChatGPT plan instead of an API key. The first time, the browser asks you to sign in')
    parser.add_argument('--listen', action='store_true', help=argparse.SUPPRESS)  # the field adds to the request through stdin
    args = parser.parse_args()
    if (ROOT/'.env').is_file():
        os.environ.setdefault('DOT_ENV', str(ROOT/'.env'))
    terra.kept = settings.key
    chosen = args.agent or args.model or args.chatgpt  # or the settings count
    who = dict(agent=args.agent, model=args.model, plan=args.chatgpt) if chosen else settings.options()
    fixed = dict(mode='agent' if args.agent else 'plan' if args.chatgpt else 'api', model=args.model, plan_model=args.model or terra.MODEL, agent=args.agent,
                 agent_models={args.agent: args.model or ''}) if chosen else None  # as in the settings
    if args.chatgpt and args.agent:
        parser.error('--chatgpt is for the engine itself, --agent has its own login')
    if args.chatgpt and not args.listen:
        try:
            login.token()
        except login.SignedOut:
            login.main()
    if args.model and not args.listen:  # the field has checked it
        names = login.models() if args.chatgpt else asyncio.run(agents.models(args.agent) if args.agent else claude.models())
        if args.model not in names:
            parser.error(f'{args.agent or ("the ChatGPT plan" if args.chatgpt else "the Claude API")} has no model {args.model}. It has: '+', '.join(names))
    if not args.goal and not args.listen:
        limit = ['--seconds', str(args.seconds)] if args.seconds else []
        return bar.run([sys.executable, *([] if APP else [str(ROOT/'launch_mac.py')]), '--listen', *limit, *(['--agent', args.agent] if args.agent else []),
                        *(['--model', args.model] if args.model else []), *(['--chatgpt'] if args.chatgpt else [])],
                       RECORDS, (lambda: '') if chosen else settings.missing, first=not chosen and not settings.FILE.is_file(), fixed=fixed)
    try:
        status = asyncio.run(play(args.goal, args.seconds, args.listen, **who))
    except (KeyboardInterrupt, asyncio.CancelledError):
        status = 'stopped'
    print(status)
    return dict(done=0, blocked=2, quiet=3).get(status, 1)


if __name__ == '__main__':
    sys.exit(main())
