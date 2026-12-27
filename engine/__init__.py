"""Terra works on a web page through its screen, mouse and keyboard.

    status = await engine.run(page, goal, folder)

screen.py        captures and what changed between them
pace.py          how often to ask, from how much the screen moves by itself
conversation.py  what a request says and how it stays within its size
terra.py         the open connections to the model
requests.py      asks, and hands over each command while the reply still arrives
commands.py      the command lines the model may write
session.py       admits commands and carries them out in order
notes.py         memo and history commands
viewer.py        shows the task in a window of its own
"""
import asyncio

from .conversation import Conversation
from .requests import Requests
from .session import Session
from .terra import Terra
from .viewer import follow, write_replay


async def run(page, goal, out, viewer=None):
    """Work on the goal until the model says it is done. Everything that happened is written to the folder `out`.

    Returns 'done', or 'blocked' when the model gets nowhere. An error of the page or the service is raised after the inputs were released and the records written."""
    s = Session(page, goal, out)
    conversation, terra = Conversation(out, goal), Terra()
    page.on('download', s.download)
    page.on('filechooser', lambda chooser: chooser.set_files([]))  # no file of the user's ever reaches the page
    status, side = 'failed', []
    try:
        await terra.open(s.log)
        await page.mouse.move(*s.cursor)
        if viewer:
            side.append(asyncio.create_task(follow(s, viewer)))
        watching, working = asyncio.create_task(s.observe()), asyncio.create_task(s.execute())
        deciding = asyncio.create_task(Requests(s, conversation, terra).run())
        side += [watching, working, deciding]
        await asyncio.wait([watching, working, deciding], return_when=asyncio.FIRST_COMPLETED)
        for task in (watching, working):
            if task.done():
                task.result()
        status = deciding.result()
        await s.queue.join()
        return status
    except asyncio.CancelledError:
        status = 'stopped'
        raise
    except Exception as error:
        s.log('failed', error=type(error).__name__)
        raise
    finally:
        for task in side:
            task.cancel()
        await asyncio.gather(*side, return_exceptions=True)
        try:
            await terra.close()
            await s.release()
            await page.screenshot(path=s.out/'end.jpg')
        finally:
            s.log('end', status=status)
            write_replay(s, conversation.turns)
            s.trace.close()
