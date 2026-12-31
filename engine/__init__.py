"""Terra works on a web page through its screen, mouse and keyboard.

    status = await engine.run(page, goal, folder)

screen.py        captures and what changed between them
pace.py          how often to ask, from how much the screen moves by itself
conversation.py  what a request says and how it stays within its size
terra.py         the open connections to the model
login.py         sign in with ChatGPT, for those
claude.py        the Claude API in its place
agents.py        Claude Code or Codex in its place
requests.py      asks, and hands over each command while the reply still arrives
commands.py      the command lines the model may write
session.py       admits commands and carries them out in order
notes.py         memo and history commands, also over earlier sessions
summary.py       keeps what left the requests as a short text
check.py         looks whether the goal is reached when the model says so
ink.py           text and drawings over the screen, for the user
settings.py      what the user chose, and the API keys
window.py        shows that
viewer.py        shows the task in a window of its own
"""
import asyncio
from functools import partial

from .agents import AGENTS, Turns
from .check import missing
from .claude import Claude
from .conversation import Conversation
from .requests import Requests
from .session import SPOKEN, Session, letters
from .summary import summarize
from .terra import Terra
from .viewer import follow, write_replay


class Heard(str):
    """Everything the microphone heard since it was switched on. Its last words may still change."""


class Words(asyncio.Queue):
    """What the user adds: lines of text, and Heard."""
    heard = done = ''  # the newest of it a task has seen, and that when the last task was finished

    def rest(self, heard):
        """What was said since the last task was finished. That one may have ended on a word that was still changing."""
        left, end = letters(self.done), 0
        for i, c in enumerate(heard):
            if c.isalnum():
                if not left or left[0] != c.casefold():
                    if i and heard[i-1].isalnum():  # in the middle of a word
                        end = heard.rfind(' ', 0, i)+1
                    break
                left.pop(0)
            end = i+1
        return heard[end:].lstrip(' .,?!')

    def news(self, heard):
        return letters(heard) != letters(self.heard) and bool(letters(self.rest(heard)))


async def hear(s, conversation, words):
    """What the user says while the task runs belongs to it. Once it has ended, the words are left for the next one."""
    while True:
        text = await words.get()
        if s.stop:
            return words.put_nowait(text)
        if isinstance(text, Heard):
            words.heard = text
            s.listen(words.rest(text), words.done)
            continue
        if not text:
            continue
        s.hear(text)
        conversation.save(dict(said=text, at_ms=s.said[-1]['at_ms']))


async def run(page, goal, out, viewer=None, words=None, named=None, agent=None, model=None, plan=False):
    """Work on the goal until the model says it is done. Everything that happened is written to the folder `out`.
    `words` is a queue of what the user adds meanwhile, Words when a microphone is among it. Without a goal, the goal is what
    that hears. `named` is called with each step of the plan it comes to. `agent` is 'claude' or 'codex' to let that do it,
    with `model` if given. `plan` uses the ChatGPT plan of the user who signed in instead of an API key,
    with `model` if given. Without both, `model` is a Claude model to use with an API key.

    Returns 'done', 'blocked' when the model gets nowhere, or 'quiet' when what was heard asked for nothing. An error of the page or the service is raised after the inputs were released and the records written."""
    spoken, goal = goal is None, goal or SPOKEN
    s = Session(page, goal, out, spoken)
    conversation = Conversation(out, goal, named, ink=bool(getattr(page, 'ink', None)))
    terra = AGENTS[agent](s.out, conversation.system['content'], model) if agent else Terra(plan, model) if plan or not model else Claude(model)
    page.on('download', s.download)
    page.on('filechooser', lambda chooser: chooser.set_files([]))  # no file of the user's ever reaches the page
    terra.plans = not spoken  # nobody would wait that long for the first word
    status, side = 'failed', []
    try:
        await terra.open(s.log)
        await page.mouse.move(*s.cursor)
        if viewer:
            side.append(asyncio.create_task(follow(s, viewer)))
        if not agent:  # those keep their own conversation
            side.append(asyncio.create_task(summarize(s, conversation, terra)))
        if words:
            side.append(asyncio.create_task(hear(s, conversation, words)))
        watching, working = asyncio.create_task(s.observe()), asyncio.create_task(s.execute())
        deciding = asyncio.create_task((Turns if agent else Requests)(s, conversation, terra, partial(missing, model=terra)).run())
        side += [watching, working, deciding]
        await asyncio.wait([watching, working, deciding], return_when=asyncio.FIRST_COMPLETED)
        for task in (watching, working):
            if task.done():
                task.result()
        status = deciding.result()
        await s.queue.join()
        if s.heard and (status != 'quiet' or s.history):  # or the next task would do again what was done for it
            words.done = words.heard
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
        if s.heard:
            conversation.save(dict(said=s.heard, at_ms=s.ms(s.word_at)))
        try:
            await asyncio.gather(s.release(), terra.close())
            await page.screenshot(path=s.out/'end.jpg')
        finally:
            s.log('end', status=status)
            write_replay(s, conversation.turns)
            s.trace.close()
