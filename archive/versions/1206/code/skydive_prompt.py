"""Run with a Skydive system prompt kept outside the repository (SKYDIVE_PROMPT=/absolute/path.md).

The file is sent as it is, except for its session capabilities, which must say what this client can do. The commands it
describes are read by Commands. Desk holds its tasks, notes and history. observation() words our records the way it expects.
Not supported, and left out of the capabilities: ink on the screen, confirm, symbolic hotkeys, the fn key, speech.
"""
import json
import os
import re
from pathlib import Path

KEYS=dict(backspace='Backspace',cmd='Meta',ctrl='Control',delete='Delete',down='ArrowDown',end='End',enter='Enter',
          escape='Escape',home='Home',left='ArrowLeft',option='Alt',pagedown='PageDown',pageup='PageUp',right='ArrowRight',
          shift='Shift',space='Space',tab='Tab',up='ArrowUp',**{f'f{n}':f'F{n}' for n in range(1,13)})
CAPABILITIES=dict(capabilities=['pointer','keyboard','timing'],inspect=True,command_extensions=['hangup'],
                  keyboard=dict(keys=list(KEYS),symbolic_hotkeys=[]),drawing=dict(supported=[]),
                  timing=dict(sleep_mode='relative',move_speed=False,client_monotonic=True),
                  task_state_enabled=True,desktop_command_allowlist=None)
DESK=('request','title','activate','queue','stop','tasks','task','list','read','write','append','search','history','patch','hangup')
BEGIN,END='patch *** Begin Patch','*** End Patch'
MOST=8000      # characters of one result
FILE=65536     # characters of one note file
NUMBER=r'[0-9]+(?:\.[0-9]+)?'

def enabled():
    return bool(os.getenv('SKYDIVE_PROMPT'))

def system():
    text=Path(os.environ['SKYDIVE_PROMPT']).read_text(encoding='utf-8')
    text,found=re.subn(r'(Session capabilities \(data\):\s*```json\n).*?(\n```)',
                       lambda m:m[1]+json.dumps(CAPABILITIES,indent=2)+m[2],text,flags=re.S)
    if found!=1:raise ValueError('SKYDIVE_PROMPT needs exactly one "Session capabilities (data):" block')
    return text.strip()

def key(value):
    if value in KEYS:return KEYS[value]
    if len(value)==1 and '!'<=value<='~':return value
    raise ValueError('unsupported key: '+value[:40])

class Commands:
    """Reads a reply line by line, with the attributes of parallel_dsl.Lines that wire.post uses."""
    skydive=observed=desk=True
    hybrid=wait=False
    terminal=plan=prediction=None

    def __init__(self,session):
        self.s=session
        self.size=session.image_size
        self.pending=''
        self.source_line=''
        self.patch=None

    def feed(self,delta):
        self.pending+=delta
        while '\n' in self.pending:
            line,self.pending=self.pending.split('\n',1)
            line=line.rstrip('\r')
            if self.patch is not None:
                self.patch.append(line)
                if line.strip()==END:
                    lines,self.patch=self.patch,None
                    self.source_line='patch'
                    yield dict(action='desk',op='patch',value='\n'.join(lines))
                continue
            line=line.lstrip()
            if not line.strip():continue
            if line.strip()==BEGIN:
                self.patch=[]
                continue
            # Only text and file contents keep the spaces at their end.
            if not line.startswith(('text ','write ','append ')):line=line.strip()
            self.source_line=line
            yield from self.command(line)

    def finish(self):
        if self.pending.strip() or self.patch is not None:raise ValueError('incomplete last command')

    def command(self,line):
        op,_,value=line.partition(' ')
        if op=='text' and value:
            for start in range(0,len(value),500):yield dict(action='type',value=value[start:start+500])
        elif op in DESK:yield dict(action='desk',op=op,value=value)
        elif line in KEYS:yield dict(action='key',value=KEYS[line])
        elif op=='press':yield dict(action='key',value=key(value))
        elif op=='hold':yield dict(action='hold',value=key(value))
        elif op in ('click','drag') and value in ('','left','right','middle'):
            yield dict(action='click' if op=='click' else 'button_down',button=value or 'left')
        elif line in ('release','inspect'):yield dict(action=line)
        elif found:=re.fullmatch(r'move *([+-]?[0-9]{1,5}), *([+-]?[0-9]{1,5})',line):yield self.move(found.groups())
        elif found:=re.fullmatch(r'scroll *([+-]?[0-9]{1,5})(?:, *([+-]?[0-9]{1,5}))?',line):
            yield dict(action='scroll',dy=-int(found[1]),dx=int(found[2] or 0))  # positive DY scrolls up here
        elif (found:=re.fullmatch(rf'sleep *({NUMBER})?',line)) and float(found[1] or 32)<=10000:
            yield dict(action='sleep',ms=float(found[1] or 32))
        elif found:=re.fullmatch(rf'wait +({NUMBER})',line):yield dict(action='wait_until',deadline_ms=1000*float(found[1]))
        else:raise ValueError('not a command of this session: '+line[:80])

    def move(self,pair):
        s=self.s
        if not any(v[0] in '+-' for v in pair):
            x,y=map(int,pair)
            x,y=(min(v,n-1) for v,n in zip((x,y),self.size))  # a mouse stops at the edge of the screen
            return dict(action='move',x=x,y=y,image_size=list(self.size))
        # A signed axis counts in screen points from where the last move ends, which may still be queued.
        from mouse import xy
        at=s.cursor
        for row in reversed(s.history):
            if row['action']['action']=='move' and row['status'] in ('queued','in flight','ACK'):
                at=xy(row['action'],('x','y'),s.screen)
                break
        x,y=(max(0,min(points-1,round(now+int(v) if v[0] in '+-' else int(v)*points/pixels)))
             for v,now,points,pixels in zip(pair,at,s.screen,self.size))
        return dict(action='move',x=x,y=y,image_size=list(s.screen))

def cut(text):
    return text if len(text)<=MOST else text[:MOST]+f'\n[{len(text)-MOST} more characters]'

def options(words,**known):
    """Take leading `name N` pairs off a list of words."""
    while len(words)>1 and words[0] in known and re.fullmatch('-?[0-9]{1,9}',words[1]):
        known[words[0]]=int(words[1])
        words=words[2:]
    return known,words

class Desk:
    """Tasks, note files and history of one session. A path only names an entry here, never a file on disk."""
    def __init__(self,goal,out=None):
        self.tasks={'task1':dict(request=goal,state='active',title='')}
        self.files={}
        self.results=[]
        self.said={}  # turn: the text its observation was sent with
        self.over=None
        self.told=0  # executed commands that an observation has confirmed
        self.out=out

    def run(self,act,turns=()):
        """Returns the result the model reads in its next observation."""
        op,value=act['op'],act['value']
        do=dict(tasks=self.listed).get(op) or getattr(self,op)
        try:result=do(turns,value) if op=='history' else do(value)
        except (ValueError,KeyError) as exc:result='error: '+str(exc)
        self.results.append((op+' '+value.split('\n')[0][:80]).strip()+' -> '+cut(result))
        if self.out and op in ('write','append','patch'):
            (self.out/'desk-files.json').write_text(json.dumps(self.files,ensure_ascii=False,indent=1))
        return result

    def taken(self):
        results,self.results=self.results,[]
        return results
    # Tasks
    def parts(self,rows,reply):
        """The parts of the task list are tasks of their own. Their state here is only what the worker says, the check is a remark."""
        for n,row in enumerate(rows,2):
            task=self.tasks.setdefault(f'task{n}',dict(request='Part of task1: '+row['text'],state='queued',title=''))
            task['check']=f" (check after reply {reply}: {row['state']}, {row['remark']})" if row['remark'] else ''
    def find(self,name):
        if name not in self.tasks:raise ValueError(f'no task {name[:40]}')
        return self.tasks[name]
    def request(self,value):raise ValueError('no speech in this session')
    def title(self,value):
        name,_,title=value.partition(' ')
        self.find(name)['title']=title[:120]
        return 'ok'
    def activate(self,value):
        self.find(value.strip())['state']='active'
        return 'ok'
    def queue(self,value):
        self.find(value.strip())['state']='queued'
        return 'ok'
    def stop(self,value):
        name,_,how=value.strip().partition(' ')
        if how not in ('','success'):raise ValueError('expected stop TASK [success]')
        task=self.find(name)
        task.update(state='done',success=bool(how))
        if all(t['state']=='done' for t in self.tasks.values()):self.over='done' if how else 'stopped'
        return 'ok'
    def hangup(self,value):
        self.over='hangup'
        return 'ok'
    def shown(self):
        return [f"{name} [{t['state']}] {t['title']+': ' if t['title'] else ''}{t['request']}{t.get('check','')}" for name,t in self.tasks.items()]
    def listed(self,value):
        words=value.split()
        state=words.pop(0) if words and words[0] in ('active','queued','done') else None
        rows=[row for row,t in zip(self.shown(),self.tasks.values()) if state in (None,t['state'])]
        return '\n'.join(rows) or 'none'
    def task(self,value):
        name=value.split()[0] if value.split() else ''
        self.find(name)
        row=self.shown()[list(self.tasks).index(name)]
        return '\n'.join([row]+[f'{path}:\n{text}' for path,text in self.files.items() if path.startswith(name+'/')])

    # Note files
    def path(self,value):
        name=value.strip().strip('/')
        if not re.fullmatch(r'[\w./ -]{1,128}',name) or '..' in name:raise ValueError('bad path')
        return name
    def text(self,name):
        if name not in self.files:raise ValueError('no such file: '+name)
        return self.files[name]
    def save(self,name,text):
        if len(text)>FILE:raise ValueError('file too long')
        if name not in self.files and len(self.files)>=100:raise ValueError('too many files')
        self.files[name]=text
        return f'saved, {len(text)} characters'
    def under(self,folder):
        folder=folder.strip('/')
        return [n for n in sorted(self.files) if not folder or n==folder or n.startswith(folder+'/')]
    def list(self,value):
        words=value.split()
        deep=bool(words) and words[-1]=='recursive'
        folder=' '.join(words[:-1] if deep else words).strip('/')
        names=self.under(folder)
        if not deep:
            start=len(folder)+1 if folder else 0
            names=sorted({n[:start]+n[start:].split('/')[0]+('/' if '/' in n[start:] else '') for n in names})
        return '\n'.join(names) or 'empty'
    def read(self,value):
        found=re.fullmatch(r'(.+?)((?: +(?:offset|limit) +-?[0-9]{1,9})*) *',value)
        if not found:raise ValueError('expected read PATH')
        lines=self.text(self.path(found[1])).split('\n')
        at,_=options(found[2].split(),offset=0,limit=len(lines))
        start=at['offset'] if at['offset']>=0 else max(0,len(lines)+at['offset'])
        return '\n'.join(lines[start:start+max(0,at['limit'])])
    def write(self,value):
        name,_,text=value.partition(' ')
        return self.save(self.path(name),text)
    def append(self,value):
        name,_,text=value.partition(' ')
        name=self.path(name)
        return self.save(name,self.files[name]+'\n'+text if name in self.files else text)
    def search(self,value):
        folder,_,rest=value.partition(' ')
        at,words=options(rest.split(' '),limit=20,chars=200)
        text=' '.join(words[1:] if words[0]=='--' else words)
        if not text:raise ValueError('expected search DIR TEXT')
        hits=[f'{n}: {line[:max(1,at["chars"])]}' for n in self.under(folder) for line in [n]+self.files[n].split('\n') if text in line]
        return '\n'.join(hits[:max(1,at['limit'])]) or 'no match'
    def patch(self,value):
        files=dict(self.files)
        lines=value.split('\n')[:-1]
        i=0
        while i<len(lines):
            head=re.fullmatch(r'\*\*\* (Add|Update|Delete) File: (.+)',lines[i])
            if not head:raise ValueError('expected a file header: '+lines[i][:60])
            i+=1
            name=target=self.path(head[2])
            body=[]
            while i<len(lines) and not re.match(r'\*\*\* (Add|Update|Delete) File: ',lines[i]):
                body.append(lines[i])
                i+=1
            if head[1]!='Add' and name not in files:raise ValueError('no such file: '+name)
            if head[1]=='Delete':
                del files[name]
                continue
            if head[1]=='Add':text='\n'.join(l[1:] for l in body if l.startswith('+'))
            else:
                if body and body[0].startswith('*** Move to: '):target=self.path(body.pop(0)[13:])
                text=files.pop(name)
                hunks=[]
                for l in body:
                    if l.startswith('@@'):hunks.append([])
                    elif not hunks or l[:1] not in ('',' ','-','+'):raise ValueError('bad patch line: '+l[:60])
                    else:hunks[-1].append(l or ' ')
                for hunk in hunks:
                    old='\n'.join(l[1:] for l in hunk if l[0]!='+')
                    new='\n'.join(l[1:] for l in hunk if l[0]!='-')
                    if not old or ('\n'+text+'\n').count('\n'+old+'\n')!=1:raise ValueError('context must match one place in '+name)
                    text=('\n'+text+'\n').replace('\n'+old+'\n','\n'+new+'\n',1)[1:-1]
            if len(text)>FILE or target not in files and len(files)>=100:raise ValueError('too large')
            files[target]=text
        self.files=files
        return 'ok'

    # History
    def history(self,turns,value):
        verb,_,rest=value.strip().partition(' ')
        if verb=='windows':return f'session1/window0, {2*len(turns)} items'
        def item(n):
            turn=turns[(n-1)//2]
            if n%2==0:return 'assistant',turn['assistant']['content']
            return 'user',observation(json.loads(turn['user']['content'][0]['text']))
        if verb=='item':
            found=re.fullmatch(r'(?:session1/window0/)?item([0-9]{1,9})(?: text)?',rest.strip())
            if not found or not 1<=int(found[1])<=2*len(turns):raise ValueError('no such item')
            n=int(found[1])
            return item(n)[1]
        if verb!='items':raise ValueError('expected history windows, items or item')
        words=rest.split()
        role,down,most,lines=None,True,20,3
        while words:
            if words[0] in ('session1','window0','session1/window0') or words[0] in self.tasks:words.pop(0)
            elif words[0] in ('ascending','descending'):down=words.pop(0)=='descending'
            elif words[0] in ('role','type','limit','lines','cursor') and len(words)>1:
                name,arg=words.pop(0),words.pop(0)
                if name=='role':role=arg.split(',')
                if name=='limit':most=max(1,int(arg))
                if name=='lines':lines=max(0,int(arg))
            else:break
        text=' '.join(words)
        rows=[]
        for n in range(1,2*len(turns)+1)[::-1 if down else 1]:
            who,said=item(n)
            if role and who not in role or text not in said:continue
            rows.append('\n'.join([f'session1/window0/item{n:06} {who}'+(' [picture]' if who=='user' else '')]+said.split('\n')[:lines]))
            if len(rows)==most:break
        return '\n'.join(rows) or 'none'

def seconds(ms):
    return f'{ms/1000:.3f}'

def observation(meta,tasks=()):
    """One stored observation as the text the prompt describes. Times are seconds on the session clock."""
    out=['Tasks:',*tasks] if tasks else []
    if 'current_ms' in meta:out.append('Monotonic time: '+seconds(meta['current_ms']))
    if 'capture_ms' in meta:out.append('Frame time: '+seconds(meta['capture_ms']))
    latest=meta.get('latest',{})
    if latest.get('screen'):out.append('Picture: {}x{} pixels'.format(*latest['screen']))
    names={v:k for k,v in KEYS.items()}
    out.append('Held modifiers: '+(', '.join(names.get(k,k) for k in latest.get('held_modifiers',[])) or 'none'))
    for notice in meta.get('user_input',[]):
        out.append(re.sub(r'(since|latest)=([0-9]+)',lambda m:m[1]+'='+seconds(int(m[2])),notice))
    rows=meta.get('confirmed_commands',[])
    if rows:
        out.append('Confirmed commands:')
        out+=[seconds(r['start_ms'])+' '+r['command']+(' (no text field had focus)' if r.get('text_field_focused') is False else '')
              for r in rows]
    results=list(meta.get('task_result') or [])
    for r in meta.get('command_results',[]):
        what=r.get('command') or json.dumps(r.get('action'),ensure_ascii=False)
        results.append(f"{what} -> {r.get('status')}"+''.join(f', {r[k]}' for k in ('code','reason','nack','release_error') if r.get(k)))
    if meta.get('previous_format_error'):
        results.append('error: '+meta['previous_format_error']+'. That line and the lines after it did not run.')
    if results:out+=['Command results:',*results]
    return '\n'.join(out)

def on_wire(body,desk,notes=''):
    """The stored conversation keeps our records. Only the request is worded for the prompt.

    A screen stays where it was received. What was sent once is sent again unchanged, so the service can reuse it."""
    messages=[dict(role='system',content=body['messages'][0]['content'])]
    last=len(body['messages'])-1
    for i,m in enumerate(body['messages'][1:],1):
        if m['role']=='user':
            meta=json.loads(m['content'][0]['text'])
            turn=meta.get('observation_turn')
            if i==last:desk.said[turn]=observation(meta,desk.shown())
            text=desk.said.get(turn) or observation(meta)
            if i==last and notes:text+='\n\n'+notes
            m=dict(m,content=[dict(type='text',text=text)]+[p for p in m['content'] if p['type']=='image_url'])
        messages.append(m)
    return dict(body,messages=messages)
