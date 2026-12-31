"""The commands a reply may contain, one per line. Nothing outside this file reaches the executor."""
import re

BUTTONS = ('left', 'right', 'middle')
MODIFIERS = ('Shift', 'Control', 'Alt', 'Meta')
KEYS = ('Enter', 'Tab', 'Escape', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Space', 'Backspace',
        'Delete', 'Home', 'End', 'PageUp', 'PageDown', 'ctrl+z', 'ctrl+a', 'ctrl+y', 'ctrl+shift+z', 'ctrl+shift+a')
HOLDS = MODIFIERS + tuple(k for k in KEYS if '+' not in k)

COLORS = dict(red='FF3B30', orange='FF9500', yellow='FFCC00', green='34C759', cyan='32ADE6', blue='007AFF', purple='AF52DE',
              pink='FF2D55', white='FFFFFF', black='000000', gray='8E8E93')
TEXT, PEN, ERASER = 28, 6, 40  # pixels, when the model names no size

FORMAT = ("Send commands first, one per line, or an empty response. No preamble or Markdown. "
          "For movement use move<column>,<row> "
          "with each placeholder including its brackets replaced by an unsigned pixel integer. "
          "Keep the comma. No labels or spaces.")


def one_of(names, value, error):
    for name in names:
        if name.lower() == value.lower():
            return name
    raise ValueError(error)


def playwright_key(name):
    """A Mac undoes and selects with Command."""
    return name.replace('ctrl+', 'ControlOrMeta+').replace('shift+', 'Shift+')


def request(op, value):
    """A memo or history line."""
    verb, _, arg = value.strip().partition(' ')
    arg = arg.strip()
    if op == 'memo' and verb in ('read', 'write', 'append', 'delete'):
        name, _, text = arg.partition(' ')
        if not re.fullmatch(r'[\w.-]{1,64}', name) or len(text) > 2048 or bool(text) != (verb in ('write', 'append')):
            raise ValueError('expected memo read/delete NAME or memo write/append NAME TEXT')
        return dict(action=op, verb=verb, name=name, text=text)
    if op == 'history' and verb in ('items', 'item'):  # each session has one window
        match = re.fullmatch(r'(?:session([0-9]{1,6}))?(?:(?:^|[ /])window0)?(?:(?:^|[ /])(?:item)?([0-9]{1,15}))?(?: text)?', arg)
        if match and bool(match[2]) == (verb == 'item'):
            return dict(action=op, verb=verb, text=match[2] or '', **(dict(session=int(match[1])) if match[1] else {}))
    if ((op, verb) in (('memo', 'list'), ('history', 'windows')) and not arg
            or verb == 'search' and 0 < len(arg) <= 256):
        return dict(action=op, verb=verb, text=arg)
    raise ValueError('invalid memo or history request')


def move(line, size):
    match = (re.fullmatch(r'moveX?\s*([0-9]{1,6}),\s*([0-9]{1,6})', line)
             or re.fullmatch(r'move +([0-9]{1,6}) +([0-9]{1,6})', line))
    if not match:
        raise ValueError('expected move followed by two pixel integers separated by one comma, no labels')
    # A mouse stops at the edge of the screen.
    return dict(action='move', x=min(int(match[1]), size[0]-1), y=min(int(match[2]), size[1]-1), size=tuple(size))


def color(name):
    """Red, green, blue and alpha from 0 to 1."""
    code = COLORS.get(name.lower()) or name[1:]
    if name.lower() not in COLORS and not re.fullmatch(r'#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})', name):
        raise ValueError('expected a color: '+', '.join(COLORS)+', #RRGGBB or #RRGGBBAA')
    return [int(code[k:k+2], 16)/255 for k in range(0, len(code), 2)]+[1]*(len(code) == 6)


def ink(line, size):
    """Text and drawings over the screen. None if the line is something else."""
    op, _, rest = line.partition(' ')
    if line == 'clear':
        item = dict(tool='clear')
    elif op == 'bg' and (match := re.fullmatch(r'on(?: +(\S+))?|off', rest)):
        item = dict(tool='bg', color=None if rest == 'off' else color(match[1] or '#FFFFFFEB'))
    elif op == 'text1':
        match = re.fullmatch(r'(?:([a-zA-Z]+|#\w+) +)?(?:([0-9]{1,3}) +)?([0-9]{1,6}), *([0-9]{1,6}) *: *(\S.*)', rest)
        if not match:
            raise ValueError('expected text1 [COLOR] [SIZE] X,Y:TEXT')
        item = dict(tool='text', color=color(match[1]) if match[1] else None, size=max(8, int(match[2] or TEXT)),
                    points=[(int(match[3]), int(match[4]))], text=match[5][:500])
    elif op in ('pen', 'eraser'):
        match = re.fullmatch(r'(?:([a-zA-Z]+|#\w+) +)?(?:([0-9]{1,3}) +)?((?:[0-9]{1,6},[0-9]{1,6}(?: +|$)){1,500})', rest)
        if not match or op == 'eraser' and match[1]:
            raise ValueError('expected pen [COLOR] [WIDTH] X,Y X,Y ... or eraser [WIDTH] X,Y X,Y ...')
        item = dict(tool=op, size=max(1, int(match[2] or (PEN if op == 'pen' else ERASER))),
                    points=[tuple(map(int, p.split(','))) for p in match[3].split()])
        if op == 'pen':
            item['color'] = color(match[1] or 'red')
    else:
        return None
    return dict(action='ink', value=line, ink=item, size=tuple(size))


def command(line, size):
    if drawn := ink(line, size):
        return drawn
    op, _, value = line.partition(' ')
    if op in ('press', 'hold') and len(value) == 1 and value.isprintable() and value != ' ':
        return dict(action='key' if op == 'press' else 'hold', value=value)
    if line.startswith('move'):
        return move(line, size)
    if op == 'click':
        if value:
            raise ValueError('use move then click on a separate line')
        return dict(action='click')
    if op == 'path' or op in ('inspect', 'think') and value:
        raise ValueError('use move for positions, inspect alone for detail and think alone for time to reason')
    if op in ('inspect', 'think'):
        return dict(action=op)
    if op == 'drag':
        if value and value not in BUTTONS:
            raise ValueError('expected drag [left|right|middle]')
        return dict(action='drag', button=value or 'left')
    if line == 'release':
        return dict(action='release')
    if op == 'hold':
        return dict(action='hold', value=one_of(HOLDS, value, 'unsupported hold'))
    if op == 'key':
        return dict(action='key', value=one_of(KEYS, value, 'unsupported key'))
    if op == 'text' and value:
        return dict(action='text', value=value[:500])
    if match := re.fullmatch(r'scroll *(-?[0-9]{1,9})(?:, *(-?[0-9]{1,9}))?', line):
        return dict(action='scroll', value=tuple(max(-800, min(800, int(v or 0))) for v in match.groups()))  # down, right
    if line.startswith('sleep'):
        delay = line[5:] or '32'
        if not re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]+)?', delay) or float(delay) > 10000:
            raise ValueError('expected sleep[MS] in 0..10000')
        return dict(action='sleep', value=float(delay))
    if op == 'wait':
        if not re.fullmatch(r'[0-9]{1,15}(?:\.[0-9]+)?', value):
            raise ValueError('expected wait ABSOLUTE_MS')
        return dict(action='wait', value=float(value))
    raise ValueError(FORMAT)


class Lines:
    """Turns streamed text into commands as soon as each line is complete.

    done, memo and history wait in `last` until the whole reply has arrived."""
    def __init__(self, size):
        self.size = size  # of the image the coordinates refer to
        self.pending = ''
        self.count = 0
        self.last = None
        self.notes = set()  # of plan and screen, one line each. They stay in the reply, which later requests contain
        self.over = False  # nothing may follow
        self.line = None

    def feed(self, text):
        self.pending += text
        while '\n' in self.pending:
            line, self.pending = self.pending.split('\n', 1)
            line = line.strip()
            if not line:
                continue
            if self.over:
                raise ValueError('unexpected extra line')
            self.line = line
            op, _, value = line.partition(' ')
            if op in ('memo', 'history'):
                if self.count or self.notes:
                    raise ValueError('task lookup or update must stand alone')
                self.last = request(op, value)
                self.over = True
            elif op == 'done' or line == 'wait':
                if self.count:
                    raise ValueError('status cannot follow actions')
                if line == 'wait' and self.notes:
                    raise ValueError('wait must stand alone')
                if line == 'done':
                    raise ValueError('expected wait or done EVIDENCE')
                if op == 'done':
                    self.last = dict(action='done', value=value)
                self.over = True
            elif op.rstrip(':') in ('plan', 'screen') and value:
                if op.rstrip(':') in self.notes:
                    raise ValueError('use only one plan line and one screen line')
                self.notes.add(op.rstrip(':'))
            elif self.count and self.notes:
                raise ValueError('unexpected extra line')
            else:
                act = command(line, self.size)
                self.count += 1
                yield act
