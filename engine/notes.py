"""What memo and history commands read and write. No command can name a file."""
import sqlite3
from contextlib import closing


def look_up(folder, turns, goal, ask):
    """The answer the next request shows as task_result. A screen from the history comes back under 'image'."""
    if ask['action'] == 'history':
        return history(turns, goal, ask['verb'], ask['text'])
    return memo(folder/'notes.sqlite3', ask)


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
