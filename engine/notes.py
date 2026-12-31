"""What memo and history commands read and write. No command can name a file."""
import json
import re
import sqlite3
from contextlib import closing

from .session import SPOKEN

PAST = 20  # sessions that are listed and searched
MAIN = 'memory'  # the note every task is shown at its start
SESSION = r'(.+)-[0-9]{8}-[0-9]{6}'


def look_up(folder, turns, goal, ask):
    """The answer the next request shows as task_result. A screen from the history comes back under 'image'."""
    if ask['action'] == 'history':
        if ask['verb'] == 'windows':
            return dict(sessions=windows(folder))
        if 'session' in ask:
            return earlier(folder, ask)
        found = history(turns, goal, ask['verb'], ask['text'])
        return search(folder, ask['text'], found) if ask['verb'] == 'search' else found
    return memo(notebook(folder), ask)


def notebook(folder):
    """The file with the notes. All sessions of a kind have one together."""
    kind = re.fullmatch(SESSION, folder.name)
    return folder.with_name(f'memory-{kind[1]}.sqlite3') if kind else folder/'notes.sqlite3'


def remembered(folder):
    """What a task is told of the notes at its start, None without any."""
    if not notebook(folder).exists():
        return None
    body = memo(notebook(folder), dict(verb='read', name=MAIN))['body']
    others = [name for name in memo(notebook(folder), dict(verb='list', text=''))['names'] if name != MAIN]
    return {k: v for k, v in dict(text=body, other_notes=others).items() if v} or None


def lines(path):
    """Every line of every note with the name of its note, the one all tasks are shown first."""
    if not path.exists():
        return []
    with closing(sqlite3.connect(path, timeout=2)) as db:
        rows = db.execute('SELECT name, body FROM notes ORDER BY name!=?, name', (MAIN,)).fetchall()
    return [(name, line) for name, body in rows for line in body.splitlines() if line.strip()]


def forget(path, gone):
    """Removes these lines, and a note with its last one. What a task added meanwhile stays."""
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for name, line in gone:
            row = db.execute('SELECT body FROM notes WHERE name=?', (name,)).fetchone()
            left = row[0].splitlines() if row else []
            if line in left:
                left.remove(line)
            if any(x.strip() for x in left):
                db.execute('UPDATE notes SET body=? WHERE name=?', ('\n'.join(left), name))
            else:
                db.execute('DELETE FROM notes WHERE name=?', (name,))


def sessions(folder):
    """The finished and broken off sessions before this one, by number. session1 is the oldest."""
    kind = re.fullmatch(SESSION, folder.name)
    if not kind:
        return {}
    alike = re.compile(re.escape(kind[1])+'-[0-9]{8}-[0-9]{6}')
    found = sorted(f for f in folder.parent.iterdir() if alike.fullmatch(f.name) and f.name < folder.name)
    return dict(enumerate(found, 1))


def goal_of(past):
    """What was asked for in that session: the goal, or what the user said."""
    with (past/'conversation.jsonl').open('rb') as f:
        goal = json.loads(f.readline())['goal']
        if goal != SPOKEN:
            return goal[:256]
        f.seek(max(f.tell(), f.seek(0, 2)-16384))
        said = [json.loads(line)['said'] for line in f.read().splitlines() if line.startswith(b'{"said":')]
        return said[-1][-256:] if said else goal


def search(folder, query, found):
    """Adds what the sessions before this one have of it, the newest first."""
    query = query.casefold()
    for number, past in sorted(sessions(folder).items(), reverse=True)[:PAST]:
        if len(found['items']) >= 20:
            break
        try:
            goal = goal_of(past)
            with (past/'conversation.jsonl').open() as f:
                rows = [(re.match(r'{"number":([0-9]+),', line), line.rpartition(',"reply":')[2]) for line in f]  # without the pictures
            for number_of, reply in reversed(rows):
                if number_of and query in (reply := json.loads(reply[:reply.rindex('}')])).casefold() and not reply.startswith('history'):
                    start = max(0, min(reply.casefold().index(query)-100, len(reply)-256))  # so that the words are in it
                    found['items'].append(dict(id=f'session{number}/window0/item{int(number_of[1]):06}', goal=goal, output=reply[start:start+256],
                                               truncated=len(reply) > 256))
        except (OSError, ValueError, KeyError):
            continue  # it broke off
    found['items'] = found['items'][:20]
    if asked := [row for row in windows(folder) if query in (row['goal']+' '+row.get('result', '')).casefold()]:
        found['sessions'] = asked
    return found


def windows(folder):
    """What the last sessions were for and how they ended."""
    rows = []
    for number, past in sorted(sessions(folder).items(), reverse=True)[:PAST]:
        try:
            goal = goal_of(past)
            with (past/'trace.jsonl').open('rb') as f:
                f.seek(max(0, f.seek(0, 2)-8192))
                ending = [json.loads(line) for line in f.read().decode(errors='replace').splitlines()
                          if '"event": "done"' in line or '"event": "end"' in line]
        except (OSError, ValueError, KeyError):
            continue  # it broke off before its first request
        day, clock = past.name.split('-')[-2:]
        row = dict(session=f'session{number}', started=f'{day[:4]}-{day[4:6]}-{day[6:]} {clock[:2]}:{clock[2:4]}', goal=goal,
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
        f.readline()
        rows = []
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                break  # it broke off here
    result = history([r for r in rows if 'number' in r], goal_of(past), ask['verb'], ask['text'])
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
    path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS notes (name TEXT PRIMARY KEY, body TEXT)')
        if verb in ('list', 'search'):
            rows = db.execute('SELECT name, body FROM notes ORDER BY name')
            return dict(names=[name for name, body in rows if ask['text'].casefold() in (name+' '+body).casefold()][:32])
        row = db.execute('SELECT body FROM notes WHERE name=?', (ask['name'],)).fetchone()
        if verb == 'read':
            return dict(name=ask['name'], body=row[0] if row else None)
        if verb == 'delete':
            db.execute('DELETE FROM notes WHERE name=?', (ask['name'],))
            return dict(deleted=ask['name'])
        if row and verb == 'append' and ask['text'] in row[0].splitlines():  # replies that overlap may say the same
            return dict(saved=ask['name'], length=len(row[0]))
        body = row[0]+'\n'+ask['text'] if row and verb == 'append' else ask['text']
        if len(body) > 4096:
            return dict(error='note exceeds 4096 characters')
        db.execute('INSERT OR REPLACE INTO notes VALUES (?,?)', (ask['name'], body))
        return dict(saved=ask['name'], length=len(body))
