"""Operator-selected task storage. No command can supply a filesystem path."""
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path


def parse_request(op, value):
    verb, _, arg = value.strip().partition(' ')
    arg = arg.strip()
    if op == 'memo' and verb in ('read', 'write', 'append'):
        name, _, text = arg.partition(' ')
        if (not re.fullmatch(r'[\w.-]{1,64}', name) or len(text)>2048
                or bool(text) != (verb != 'read')):
            raise ValueError('expected memo read NAME or memo write/append NAME TEXT')
        return dict(action=op, verb=verb, name=name, text=text)
    if ((op,verb) in (('memo','list'),('history','items')) and not arg
            or verb=='search' and 0<len(arg)<=256
            or op=='history' and verb=='item' and re.fullmatch('[0-9]{1,15}',arg)):
        return dict(action=op, verb=verb, text=arg)
    raise ValueError('invalid memo or history request')


def database(out):
    path = os.getenv('SKYDIVE_TASK_DB')
    if path and not Path(path).is_absolute():
        raise ValueError('SKYDIVE_TASK_DB must be an absolute path')
    return Path(path) if path else out/'notes.sqlite3'


def archive(path, goal, reply):
    # Only explicitly shared tasks need a cross-run index.
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS replies (id INTEGER PRIMARY KEY, goal TEXT, output TEXT)')
        db.execute('INSERT INTO replies(goal,output) VALUES (?,?)',(goal,reply))


def lookup(out, chat, act):
    op, verb, query = act['action'], act['verb'], act['text']
    if op=='history':
        if os.getenv('SKYDIVE_TASK_DB'):
            with closing(sqlite3.connect(database(out))) as db:
                db.execute('CREATE TABLE IF NOT EXISTS replies (id INTEGER PRIMARY KEY, goal TEXT, output TEXT)')
                rows = db.execute('SELECT id,goal,output FROM replies WHERE id=?' if verb=='item'
                                  else 'SELECT id,goal,output FROM replies ORDER BY id DESC',
                                  (int(query),) if verb=='item' else ())
                return matches(rows,verb,query)
        turns=chat.data['turns']
        number=[t.get('metrics',{}).get('step',i) for i,t in enumerate(turns,1)]
        rows=((number[i],chat.data['config']['goal'],turns[i]['assistant']['content'])
              for i in reversed(range(len(turns))))
        found=matches(rows,verb,query)
        if verb=='item' and found['items']:
            screens=[p for p in turns[number.index(int(query))].get('user',{}).get('content',()) if p['type']=='image_url']
            if screens:found['image']=screens[-1]  # the newest screen of that turn
        return found
    with closing(sqlite3.connect(database(out))) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS notes (name TEXT PRIMARY KEY, body TEXT)')
        if verb in ('append','write'):db.execute('BEGIN IMMEDIATE')
        if verb in ('list','search'):
            hits=[]
            for name,body in db.execute('SELECT name,body FROM notes ORDER BY name'):
                if query.casefold() in (name+' '+body).casefold():
                    hits.append(name)
                    if len(hits)==32:break
            return dict(names=hits)
        name=act['name']
        row=db.execute('SELECT body FROM notes WHERE name=?',(name,)).fetchone()
        if verb=='read':return dict(name=name,body=row[0] if row else None)
        body=row[0]+'\n'+query if row and verb=='append' else query
        if len(body)>4096:return dict(error='note exceeds 4096 characters')
        db.execute('INSERT OR REPLACE INTO notes VALUES (?,?)',(name,body))
        return dict(saved=name,length=len(body))


def matches(rows,verb,query):
    hits=[]
    for i,goal,output in rows:
        if verb=='item' and i!=int(query):continue
        if verb=='search' and query.casefold() not in (goal+' '+output).casefold():continue
        limit=4096 if verb=='item' else 256
        hits.append(dict(id=i,goal=goal[:256],output=output[:limit],truncated=len(output)>limit))
        if len(hits)==8 or verb=='item':break
    return dict(items=hits)
