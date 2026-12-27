"""Let the engine work on a goal on this Mac's whole main screen, with a pointer of its own.

Everything visible on that screen is sent to the model and kept in runs/. Close what must stay private first.
Ctrl+C stops it."""
import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

import engine
from engine.desktop import Desktop

ROOT = Path(__file__).resolve().parent


async def play(goal, out, seconds):
    async with Desktop() as screen:
        try:
            async with asyncio.timeout(seconds):
                return await engine.run(screen, goal, out)
        except TimeoutError:
            return 'stopped'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('goal', help='what to do')
    parser.add_argument('--seconds', type=float, help='stop after this time')
    args = parser.parse_args()
    if (ROOT/'.env').is_file():
        os.environ.setdefault('DOT_ENV', str(ROOT/'.env'))
    out = ROOT/'runs'/f'mac-{time.strftime("%Y%m%d-%H%M%S")}'
    out.mkdir(parents=True, mode=0o700)
    print(out, flush=True)
    status = asyncio.run(play(args.goal, out, args.seconds))
    print(status)
    return 0 if status == 'done' else 1


if __name__ == '__main__':
    sys.exit(main())
