"""Terra works on a web page through its screen, mouse and keyboard.

    status = await engine.run(page, goal, folder)

screen.py        captures and what changed between them
pace.py          how often to ask, from how much the screen moves by itself
conversation.py  what a request says and how it stays within its size
terra.py         the open connections to the model
requests.py      asks, and hands over each command while the reply still arrives
commands.py      the command lines the model may write
session.py       admits commands and carries them out in order
notes.py         memo and history commands, also over earlier sessions
summary.py       keeps what left the requests as a short text
ink.py           text and drawings over the screen, for the user
viewer.py        shows the task in a window of its own
"""
import asyncio

from .conversation import Conversation
from .requests import Requests
from .session import Session
from .summary import summarize
from .terra import Terra
from .viewer import follow, write_replay


async def hear(s, conversation, words):
    """What the user says while the task runs belongs to it. Once it has ended, the words are left for the next one."""
    while True:
        text = await words.get()
        if s.stop:
            return words.put_nowait(text)
        s.hear(text)
        conversation.save(dict(said=text, at_ms=s.said[-1]['at_ms']))


async def run(page, goal, out, viewer=None, words=None, named=None):
    """Work on the goal until the model says it is done. Everything that happened is written to the folder `out`.
    `words` is a queue of what the user adds meanwhile. `named` is called with each step of the plan it comes to.

    Returns 'done', or 'blocked' when the model gets nowhere. An error of the page or the service is raised after the inputs were released and the records written."""
    s = Session(page, goal, out)
    conversation, terra = Conversation(out, goal, named, ink=bool(getattr(page, 'ink', None))), Terra()
    page.on('download', s.download)
    page.on('filechooser', lambda chooser: chooser.set_files([]))  # no file of the user's ever reaches the page
    status, side = 'failed', []
    try:
        await terra.open(s.log)
        await page.mouse.move(*s.cursor)
        if viewer:
            side.append(asyncio.create_task(follow(s, viewer)))
        side.append(asyncio.create_task(summarize(s, conversation, terra)))
        if words:
            side.append(asyncio.create_task(hear(s, conversation, words)))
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
            await asyncio.gather(s.release(), terra.close())
            await page.screenshot(path=s.out/'end.jpg')
        finally:
            s.log('end', status=status)
            write_replay(s, conversation.turns)
            s.trace.close()
