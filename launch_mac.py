"""Let the engine work on a goal on this Mac's whole main screen, with a pointer of its own.

Everything visible on that screen is sent to the model and kept in runs/. Close what must stay private first.
Without a goal, a field on the screen asks for one. Ctrl+C stops it."""
import argparse
import asyncio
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


async def play(goal, out, seconds):
    watch = asyncio.create_task(follow(os.getppid(), asyncio.current_task()))  # kept, or it could be collected
    async with Desktop() as screen:
        try:
            async with asyncio.timeout(seconds):
                return await engine.run(screen, goal, out)
        except TimeoutError:
            return 'stopped'
        finally:
            watch.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('goal', nargs='?', help='what to do')
    parser.add_argument('--seconds', type=float, help='stop after this time')
    args = parser.parse_args()
    if not args.goal:
        limit = ['--seconds', str(args.seconds)] if args.seconds else []
        return bar.run([sys.executable, str(ROOT/'launch_mac.py'), *limit])
    if (ROOT/'.env').is_file():
        os.environ.setdefault('DOT_ENV', str(ROOT/'.env'))
    out = ROOT/'runs'/f'mac-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True, mode=0o700)
    print(out, flush=True)
    try:
        status = asyncio.run(play(args.goal, out, args.seconds))
    except (KeyboardInterrupt, asyncio.CancelledError):
        status = 'stopped'
    print(status)
    return dict(done=0, blocked=2).get(status, 1)


if __name__ == '__main__':
    sys.exit(main())
