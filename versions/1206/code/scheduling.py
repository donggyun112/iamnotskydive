import os
from mouse import input_value, xy

class Replan(ValueError):
    pass

class StaleContext(Replan):
    """A screen or revision check rejected this proposal before admission."""

class Duplicate(Replan):
    """The same input is already on its way. Drop this one and keep reading the reply."""

DUPLICATES = ('same pointer input outstanding at capture','same input outstanding at capture')

def last_position(s, end):
    """Index and target of the last command before end that places the cursor."""
    for i in range(end-1, -1, -1):
        row = s.history[i]
        if row['action']['action'] in ('move','click') and row['status'] in ('queued','in flight','ACK'):
            return i, xy(row['action'], ('x','y'), s.screen)
    return -1, None

def drops_one_line(s):
    return getattr(s,'skydive_input',False) and os.getenv('SKYDIVE_NO_WAIT')=='1'

def repeated_pointer(s, act):
    """A move to where the cursor is already going, or a drag already started from the same point."""
    index, where = last_position(s, len(s.history))
    if act['action'] == 'move':
        if s.boundary <= index < s.prior and where == xy(act, ('x','y'), s.screen):
            return s.history[index]['step'], DUPLICATES[0]
    elif act['action'] == 'button_down':
        for i in range(s.boundary, s.prior):
            row = s.history[i]
            if (row['action']['action'] == 'button_down' and row['status'] in ('queued','in flight','ACK')
                    and row['action']['button'] == act['button'] and last_position(s, i)[1] == where):
                return row['step'], DUPLICATES[0]

def pointer_key(a, screen):
    op = a['action']
    if op=='path':
        from pointer_path import waypoints
        return op,a['interpolation'],tuple(waypoints(a,screen))
    if op not in ('drag', 'click', 'move'):
        return None
    dest = xy(a, ('x','y'), screen)
    end = xy(a, ('toX','toY'), screen) if op == 'drag' else None
    return op, dest, end

def dependency(s, act):
    op = act['action']
    pending = [r for r in s.history[s.boundary:s.prior] if r['status']!='superseded']
    if op in ('done', 'blocked') and pending:
        return pending[-1]['step'], 'completion needs newer evidence'
    line_only = drops_one_line(s)
    if line_only and (found := repeated_pointer(s, act)):return found
    key = pointer_key(act, s.screen)
    if key and not (line_only and op == 'move'):
        for row in reversed(pending):
            if pointer_key(row['action'], s.screen) == key:
                return row['step'], 'same pointer input outstanding at capture'
    if pending and op in ('key','type','scroll'):
        for row in reversed(pending):
            if row['action']['action']!=op or row['status'] not in ('queued','in flight','ACK'):continue
            try:
                same=input_value(row['action'])==input_value(act)
            except (KeyError,TypeError,ValueError,OverflowError):
                continue
            if same:
                return row['step'], 'same input outstanding at capture'
    held = s.held
    for row in s.history[s.finished:]:
        if row['status'] in ('superseded','interrupted') or row.get('code')=='user_input':continue
        kind = row['action']['action']
        if kind in ('down','up','drag','path','click','button_down','release'):
            held = kind in ('down','button_down')
    if held and op=='click' and getattr(s,'skydive_input',False):
        return len(s.history), 'Button held. To end the drag, send release before moving to a new target or clicking.'
    if (op == 'up' and not held) or (op in ('down','click','drag','path') and held):
        return len(s.history), 'incompatible projected button state'
