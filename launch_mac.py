"""Let the engine work on a goal on this Mac's whole main screen, with a pointer of its own.

Everything visible on that screen is sent to the model and kept in runs/. Close what must stay private first.
Without a goal, a field on the screen asks for one. Ctrl+C stops it."""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import engine
from engine import bar
from engine.desktop import Desktop

ROOT = Path(__file__).resolve().parent


async def follow(parent, work):
    """Nobody can stop the work once the field or terminal that started it is gone."""
    while os.getppid() == parent:
        await asyncio.sleep(.3)
    work.cancel()


async def listen(words):
    """The field sends one line for each thing the user adds."""
    lines = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    async for line in lines:
        if text := line.decode(errors='replace').strip():
            words.put_nowait(text)


def folder():
    out = ROOT/'runs'/f'mac-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True, mode=0o700)
    print(out, flush=True)
    return out


def name(step):
    """The field shows it."""
    print('task', step, flush=True)


def draw(item):
    """The field draws it, so that it stays when the work is done."""
    print('ink', json.dumps(item), flush=True)


async def play(goal, seconds, listening):
    """One session for each request. What comes just as one ends is the next request."""
    words = asyncio.Queue()
    ear = asyncio.create_task(listen(words)) if listening else None
    watch = asyncio.create_task(follow(os.getppid(), asyncio.current_task()))  # kept, or it could be collected
    async with Desktop(draw if listening else None) as screen:
        try:
            async with asyncio.timeout(seconds):
                while True:
                    status = await engine.run(screen, goal, folder(), words=words, named=name if listening else None)
                    if words.empty():
                        return status
                    goal = words.get_nowait()
                    if listening:
                        name('')  # it has no plan yet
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
    parser.add_argument('--listen', action='store_true', help=argparse.SUPPRESS)  # the field adds to the request through stdin
    args = parser.parse_args()
    if not args.goal:
        limit = ['--seconds', str(args.seconds)] if args.seconds else []
        return bar.run([sys.executable, str(ROOT/'launch_mac.py'), '--listen', *limit])
    if (ROOT/'.env').is_file():
        os.environ.setdefault('DOT_ENV', str(ROOT/'.env'))
    try:
        status = asyncio.run(play(args.goal, args.seconds, args.listen))
    except (KeyboardInterrupt, asyncio.CancelledError):
        status = 'stopped'
    print(status)
    return dict(done=0, blocked=2).get(status, 1)


if __name__ == '__main__':
    sys.exit(main())
