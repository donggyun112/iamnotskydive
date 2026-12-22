from mouse import input_value, xy

class Replan(ValueError):
    pass

class StaleContext(Replan):
    """A screen or revision check rejected this proposal before admission."""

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
    key = pointer_key(act, s.screen)
    if key:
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
