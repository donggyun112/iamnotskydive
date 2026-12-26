"""Let the model keep work notes beside its commands (SKYDIVE_RESULT_NOTES=1).

Only while the screen is still. New observations are added to the notes, and the model may correct or drop an earlier one.
They are written in requests of their own, one reply at a time and in order. The code ties each note to the replies and
the commands it was made from, so a late one cannot describe another attempt.

The same requests keep a task list: what is done, in work and open. The code only stores and shows it. No command request
waits for a note or the list: each takes what has arrived.
"""
import asyncio
import base64
import json
import os
import re
import time
from pace import SETTLE
from saving import append

SPAN=6     # replies one update may cover, when earlier updates failed
KEEP=20    # more notes than this and the model is asked to merge them
ROOM=12    # how many it should leave
MOST=40    # shown at most, if it does not merge
TIMEOUT=20 # seconds
SYSTEM='''You keep the work notes of a worker who operates an app through its screen. They are what the worker remembers of earlier attempts and needs to carry on. They are not a log of every action. You get the goal, the notes so far, the commands that ran since and the screens around them.
Usually answer with a single line:
add TEXT: the commands made or changed something. What was made, with the settings in force, including the ones left unchanged. Then how it differs from the goal and by how much.
add TEXT: also when commands should have changed something and it stayed as it was, or came out otherwise than the commands intended. What was done, where, and what did not change. Look at the state that the commands act on as well as at their final result. The worker repeats a way that does not work unless a note says so. If a note says it already, replace that note with the number of tries instead.
none: the commands only prepared, selected, undid or removed something, and that worked. The worker sees the present screen, so never note that something is missing or was removed.
A note on an attempt stays true after its result is gone, so never overwrite it with a newer attempt. Only when needed, also use:
replace NUMBER TEXT: an earlier note that turned out wrong, or one that now sums up several attempts, with each setting tried, its result, the closest one, and what they left untried.
merge NUMBER,NUMBER TEXT: one note in place of several on the same part. Keep every setting and every way that failed and how, the closest result, and what still differs from the goal.
remove NUMBER: a detail that no later step needs.
Compare the newest result with the goal afresh, one visible property at a time: form, size, place, hue, brightness, thickness. Write only what the commands and screens show, and unknown for what you cannot tell. Judge colours by the screen, not by what was intended. Keep each note under 45 words, a merged one under 90.
After the note lines, keep the worker's task list. While there is none, write it, one line for each task, in the order to work in, at most 8 and under 20 words each:
todo TEXT
A task is one part of the result that the goal asks for, worded as what will be there when it is made. What can be made and checked by itself is a task of its own. Together they cover the whole goal. Do not add a task for checking or repairing everything. The wording stays. A flaw found later belongs in the state of its task, never in a new task. Never write a task again that is on the list. Add a todo line later only for a part of the goal that no task covers.
Once there is a list, look at the newest screen after every result and write one line for each task whose state changed:
state NUMBER done: TEXT when the screen shows that what the task says is there. Small differences do not keep it from being done, name them in TEXT.
state NUMBER doing: TEXT for the one task to work on now, with what is missing and the values worth using again.
state NUMBER stopped: TEXT when several different ways have failed. The reason and what is left. This is not a success, never call it done.
state NUMBER open: TEXT when it has to be made again because a later step damaged it.
Judge only by what the screens show, never by commands having run. When a task is done or stopped, make the next open one doing in the same reply. Keep each TEXT under 30 words.'''
FULL=('There are {} notes, which is too many. After the line for the newest result, merge or remove earlier notes until about {} are left. '
      'Do not drop a difference from the goal that is still visible in the newest screen.')
LABEL=('Your work notes. Each names the replies and commands it was made from. '
       'Later commands may have changed that result. Where a note and the latest screen disagree, trust the screen.')

TASKS=('Your task list as of reply {}. Work on the task that is doing. Leave a task that is done or stopped as it is. Where the list and the latest screen disagree, trust the screen. '
       'When no task is open or doing, compare the whole result with the goal once, repair only what stands out, and finish. If a task was stopped, say so when you finish, with the reason and what is left.')

def result_notes():
    if os.getenv('SKYDIVE_RESULT_NOTES')!='1':return False
    if os.getenv('TERRA_WS')!='1':raise ValueError('SKYDIVE_RESULT_NOTES=1 also needs TERRA_WS=1')
    return True

def text(t):return dict(type='text',text=t)

def picture(jpg):
    return dict(type='image_url',image_url=dict(url='data:image/jpeg;base64,'+base64.b64encode(jpg).decode()))

def question(goal,batches,notes,view,count=0,tasks='',screen=None):
    """batches: dict(step,commands,before,after) of the replies since the last update. after is None if nobody saw it."""
    content=[text('Goal: '+goal),text('Notes so far:\n'+(notes or 'none yet')),text('Task list so far:\n'+(tasks or 'none yet')),
             text(f'Places in the commands are pixels of a {view[0]}x{view[1]} view of the whole screen.')]
    if screen:content+=[text('Nothing has been done yet. Write the task list only. Screen now:'),picture(screen)]
    for k,b in enumerate(batches):
        if k==0 or b['before'] is not batches[k-1]['after']:
            content+=[text(f"Screen before reply {b['step']}:"),picture(b['before'])]
        content.append(text(f"Reply {b['step']} ran: "+', '.join(used(b['commands']))))
        content+=[text('Screen after it:'),picture(b['after'])] if b['after'] else [text('No screen shows its result.')]
    if count>KEEP:content.append(text(FULL.format(count,ROOM)))
    return [dict(role='system',content=SYSTEM),dict(role='user',content=content)]

def used(commands):
    """The settings as they were really entered: the place of each click, keys and text."""
    out=[]
    place=''
    for c in commands:
        if c.startswith('move'):place=c[4:].lstrip('X ')
        elif c.startswith('release') and out and out[-1].startswith('drag'):out[-1]+=' to '+place
        else:out.append(f'{c} {place}' if c.startswith(('click','drag')) else c)
    return out

def change(notes,reply,replies,commands):
    """Apply the model's lines. A line that names no existing note, or no action, changes nothing."""
    for line in reply.splitlines():
        found=re.match(r'(add|replace|merge|remove)\b:?\s*(.*)',line.strip())
        if not found:continue
        op,rest=found.groups()
        if op=='add':
            if rest:notes.append(dict(id=max((n['id'] for n in notes),default=0)+1,replies=replies,commands=commands,text=rest))
            continue
        if op=='merge':
            found=re.match(r'(#?\d+(?:\s*(?:,|and)\s*#?\d+)*)[\s:.]+(\S.*)',rest)
            if not found:continue
            ids=set(map(int,re.findall(r'\d+',found[1])))
            old=[n for n in notes if n['id'] in ids]
            if len(old)<2:continue
            old[0].update(text=found[2],replies=sorted({r for n in old for r in n['replies']}),commands=[c for n in old for c in n['commands']])
            for n in old[1:]:notes.remove(n)
            continue
        number,_,rest=rest.partition(' ')
        old=next((n for n in notes if str(n['id'])==number.strip('#:.')),None)
        if old is None:continue
        if op=='remove':notes.remove(old)
        elif rest.strip():old.update(text=rest.strip(' :'),replies=old['replies']+replies,commands=old['commands']+commands)

def plan(tasks,reply):
    """Apply the task lines of a reply. A task keeps its words, only its state and the remark on it change. True if one did."""
    changed=False
    for line in reply.splitlines():
        if found:=re.match(r'todo\b:?\s*(\S.*)',line.strip()):
            if len(tasks)<12 and all(t['text']!=found[1] for t in tasks):tasks.append(dict(text=found[1],state='open',remark=''));changed=True
        elif found:=re.match(r'state\s+#?(\d+)[\s:.]+(done|doing|stopped|open)\b[\s:]*(.*)',line.strip()):
            n=int(found[1])
            if not 1<=n<=len(tasks):continue
            if found[2]=='doing':
                for t in tasks:
                    if t['state']=='doing':t['state']='open'
            tasks[n-1].update(state=found[2],remark=found[3]);changed=True
    if tasks and not any(t['state']=='doing' for t in tasks):
        if first:=next((t for t in tasks if t['state']=='open'),None):first['state']='doing'
    return changed

def listed(notes):
    def name(r):return f'reply {r[0]}' if len(r)==1 else 'replies '+','.join(map(str,r[-8:]))
    return '\n'.join(f"{n['id']}. [{name(n['replies'])}; ran: {', '.join(n['commands'][-12:])}] {n['text']}" for n in notes[-MOST:])

def with_notes(body,shown):
    """Only for the wire, like the result pictures."""
    user=body['messages'][-1]
    return dict(body,messages=body['messages'][:-1]+[dict(user,content=user['content']+[text(shown)])])

async def ask(socket,messages):
    reply=''
    body=dict(model='openai/gpt-6.1-terra',temperature=0.3,max_tokens=1500,messages=messages)
    async with asyncio.timeout(TIMEOUT),socket.stream(body,'note') as response:
        async for line in response.aiter_lines():
            if line=='data:[DONE]':break
            for choice in json.loads(line[5:]).get('choices',[]):
                reply+=choice.get('delta',{}).get('content') or ''
    return reply.strip()

class Notes:
    def __init__(self,ask):
        self.ask=ask
        self.queue=[]     # replies whose result is not in the notes yet, in order
        self.span=[]      # tried and failed, part of the next update
        self.notes=[]     # dict(id,replies,commands,text)
        self.tasks=[]     # dict(text,state,remark)
        self.planned=0    # the reply the list was written after
        self.begun=False
        self.task=None

    def add(self,s,step,frame):
        """The commands this reply had accepted. Found by the reply's own number, not by time."""
        rows=[s.history[p['input_step']-1] for p in s.proposals.rows if p['turn']==step and 'input_step' in p]
        if all(r['action']['action'] in ('move','sleep','wait','wait_until') for r in rows):return
        self.queue.append(dict(step=step,rows=rows,source=frame,frame=None,settled=False))
        self.queue.sort(key=lambda b:b['step'])

    def update(self,s):
        """Runs for every new screen, because old screens are dropped after a few seconds."""
        for b in self.queue:
            if b['settled']:continue
            last=b['rows'][-1]['step']
            later=next((r['start_ms'] for r in s.history[last:] if 'start_ms' in r and r['status']!='superseded'),None)
            done=max((r['receipt_ms'] for r in b['rows'] if 'receipt_ms' in r),default=0)
            for frame in s.frames:
                if frame.finished>=last and (later is None or frame.at<s.started+later/1000):b['frame']=frame
            b['settled']=s.finished>=last and (later is not None or
                         b['frame'] is not None and b['frame'].at>=s.started+done/1000+SETTLE)
        if not self.begun and self.task is None and s.frames:
            self.begun=True
            self.task=asyncio.create_task(self.begin(s,s.frames[-1]))
        if self.task is None and self.queue and self.queue[0]['settled']:
            self.task=asyncio.create_task(self.write(s,self.queue[0]))

    async def begin(self,s,frame):
        """The first task list. The worker starts without waiting for it."""
        from watch import view_size
        try:
            start=time.monotonic()
            reply=await self.ask(question(s.goal,[],'',view_size(s.screen),screen=await asyncio.to_thread(full,frame)))
            plan(self.tasks,reply)
            s.log('tasks',replies=[0],ms=round(1000*(time.monotonic()-start)),tasks=self.todo())
        except (RuntimeError,TimeoutError) as e:s.log('note_failed',replies=[0],error=type(e).__name__)
        finally:self.task=None

    async def write(self,s,b):
        try:
            commands=[str(r.get('command') or r['action']['action']) for r in b['rows'] if r['status']=='ACK']
            if not commands:return
            start=time.monotonic()
            before,after=await asyncio.to_thread(lambda:[f and full(f) for f in (b['source'],b['frame'])])
            if self.span and b['source'] is self.span[-1]['shown']:before=self.span[-1]['after']
            self.span=(self.span+[dict(step=b['step'],commands=commands,before=before,after=after,shown=b['frame'])])[-SPAN:]
            replies=[x['step'] for x in self.span]
            if after is None:
                # The next command came before any screen. Tell the next update that nobody saw this result.
                s.log('note_missed',replies=[b['step']])
                return
            from watch import view_size
            commands=[c for x in self.span for c in used(x['commands'])]
            try:reply=await self.ask(question(s.goal,self.span,listed(self.notes),view_size(s.screen),len(self.notes),self.todo()))
            except (RuntimeError,TimeoutError) as e:
                s.log('note_failed',replies=replies,error=type(e).__name__)
                return
            s.log('note',replies=replies,frame=b['frame'].n,ms=round(1000*(time.monotonic()-start)),text=reply)
            change(self.notes,reply,replies,commands)
            if plan(self.tasks,reply):
                self.planned=b['step']
                s.log('tasks',replies=replies,tasks=self.todo())
            # What only prepared a result stays for the next note: its settings belong to that result.
            if any(l.strip().startswith(('add','replace')) for l in reply.splitlines()):self.span=[]
            append(s.out/'notes.jsonl',json.dumps(dict(replies=replies,frame=b['frame'].n,text=reply),ensure_ascii=False).encode())
        finally:
            self.queue.remove(b)
            self.task=None

    def todo(self):
        return '\n'.join(f"{n}. {t['state']}: {t['text']}"+(f" ({t['remark']})" if t['remark'] else '') for n,t in enumerate(self.tasks,1))

    def shown(self,tasks=True):
        parts=[(LABEL,listed(self.notes))]+([(TASKS.format(self.planned),self.todo())] if tasks else [])
        return '\n\n'.join(a+'\n'+b for a,b in parts if b)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)

def full(frame):
    """The whole screen in its own size: small differences are lost in the smaller copy the command requests get."""
    return base64.b64decode(frame.pic)
