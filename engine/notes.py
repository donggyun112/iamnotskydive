"""What memo and history commands read and write. No command can name a file."""
import json
import re
import sqlite3
from contextlib import closing


def look_up(folder, turns, goal, ask):
    """The answer the next request shows as task_result. A screen from the history comes back under 'image'."""
    if ask['action'] == 'history':
        if ask['verb'] == 'windows':
            return dict(sessions=windows(folder))
        if 'session' in ask:
            return earlier(folder, ask)
        return history(turns, goal, ask['verb'], ask['text'])
    return memo(folder/'notes.sqlite3', ask)


def sessions(folder):
    """The finished and broken off sessions before this one, by number. session1 is the oldest."""
    kind = re.fullmatch(r'(.+)-[0-9]{8}-[0-9]{6}', folder.name)
    if not kind:
        return {}
    alike = re.compile(re.escape(kind[1])+'-[0-9]{8}-[0-9]{6}')
    found = sorted(f for f in folder.parent.iterdir() if alike.fullmatch(f.name) and f.name < folder.name)
    return dict(enumerate(found, 1))


def windows(folder):
    """What the last 20 sessions were for and how they ended."""
    rows = []
    for number, past in sorted(sessions(folder).items(), reverse=True)[:20]:
        try:
            with (past/'conversation.jsonl').open() as f:
                goal = json.loads(f.readline())['goal']
            with (past/'trace.jsonl').open('rb') as f:
                f.seek(max(0, f.seek(0, 2)-8192))
                ending = [json.loads(line) for line in f.read().decode(errors='replace').splitlines()
                          if '"event": "done"' in line or '"event": "end"' in line]
        except (OSError, ValueError, KeyError):
            continue  # it broke off before its first request
        day, clock = past.name.split('-')[-2:]
        row = dict(session=f'session{number}', started=f'{day[:4]}-{day[4:6]}-{day[6:]} {clock[:2]}:{clock[2:4]}', goal=goal[:256],
                   status=next((e['status'] for e in ending if e['event'] == 'end'), 'broken off'))
        if evidence := next((e.get('evidence') for e in ending if e['event'] == 'done'), None):
            row['result'] = evidence[:256]
        rows.append(row)
    return rows


def earlier(folder, ask):
    past = sessions(folder).get(ask['session'])
    if not past or not (past/'conversation.jsonl').is_file():
        return dict(error='no such session')
    with (past/'conversation.jsonl').open() as f:
        first, rows = json.loads(f.readline()), []
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                break  # it broke off here
    result = history([r for r in rows if 'number' in r], first['goal'], ask['verb'], ask['text'])
    for item in result['items']:
        item['id'] = f"session{ask['session']}/window0/item{item['id']:06}"
    if ask['verb'] == 'items':
        result['user_messages'] = [r['said'][:256] for r in rows if 'said' in r]
        result['summary'] = next((r['summary'] for r in reversed(rows) if 'summary' in r), None)
    return {k: v for k, v in result.items() if v not in (None, [])} or dict(items=[])


def history(turns, goal, verb, query):
    found = sorted(turns, key=lambda t: -t['number'])
    if verb == 'items':  # what it did, without the looking up
        found = [t for t in found if t['reply'].strip() and not t['reply'].startswith(('history', 'task', 'memo', 'inspect'))]
    if verb == 'item':
        found = [t for t in found if t['number'] == int(query)]
    if verb == 'search':
        found = [t for t in found if query.casefold() in (goal+' '+t['reply']).casefold()]
    limit = 4096 if verb == 'item' else 256
    result = dict(items=[dict(id=t['number'], goal=goal[:256], output=t['reply'][:limit], truncated=len(t['reply']) > limit)
                         for t in found[:20]])
    if verb == 'item' and found:
        result['image'] = [p for p in found[0]['request'] if p['type'] == 'input_image'][-1]
    return result


def memo(path, ask):
    verb = ask['verb']
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS notes (name TEXT PRIMARY KEY, body TEXT)')
        if verb in ('list', 'search'):
            rows = db.execute('SELECT name, body FROM notes ORDER BY name')
            return dict(names=[name for name, body in rows if ask['text'].casefold() in (name+' '+body).casefold()][:32])
        row = db.execute('SELECT body FROM notes WHERE name=?', (ask['name'],)).fetchone()
        if verb == 'read':
            return dict(name=ask['name'], body=row[0] if row else None)
        body = row[0]+'\n'+ask['text'] if row and verb == 'append' else ask['text']
        if len(body) > 4096:
            return dict(error='note exceeds 4096 characters')
        db.execute('INSERT OR REPLACE INTO notes VALUES (?,?)', (ask['name'], body))
        return dict(saved=ask['name'], length=len(body))
