"""One look at the screen: the capture, what changed since the one before, and the picture the model gets."""
import base64
import math
from collections import deque
from dataclasses import dataclass, field
from statistics import median

import cv2 as cv
import numpy as np

VIEW = (1024/1376, 660/890)  # the share of the browser window's size that is sent, except after inspect
VISIBLE = 36   # a pixel changed when its brightness moved more than this
SCENE = .1     # share of the screen that, changed at once, makes it another one: a window, a page, a dialog
DIMMED = .3    # the same for changes too faint for VISIBLE. In recorded games a dialog dimmed .33 to .43 of the screen behind
               # it, numbers in cells changed up to .15 and filling a background .26
MAJOR = 300    # changed pixels in one place that count as a change of the scene
LINE = 16      # pixels above and below a click that are compared with what the model saw, over the whole width: in a list
               # with the same button in every line only the text at its start tells the lines apart
OTHER = 120    # changed pixels in it that make it something else. A blinking text cursor is about 45

SHADE = 10     # a color changed when it moved more than this. A cell that is selected may only become a little darker
TOUCHED = .3   # share of what is around a click that has to change color. In a sudoku it was .62 or more, and 0 without a click


@dataclass
class Frame:
    n: int
    at: float        # when the capture was requested
    jpg: bytes
    size: tuple
    cursor: tuple
    finished: int    # inputs that had ended before the capture
    modifiers: list
    rtt_ms: float
    pixels: int      # changed since the frame before
    full: bytes = field(default=None, repr=False)  # the better picture inspect asked for

    @property
    def view(self):
        """Size of the picture the model gets. Its coordinates are pixels of that picture."""
        return self.size if self.full else tuple(round(s*v) for s, v in zip(self.size, VIEW))

    def picture(self):
        """What the model gets: the capture in the size of `view`, with the cursor drawn on it."""
        image = decode(self.full or self.jpg)
        quality = 95
        if image.shape[1::-1] != self.view:
            image = cv.resize(image, self.view, interpolation=cv.INTER_AREA)
            quality = 60  # Less to upload, same tokens. Text stays readable, inspect sends 95.
        tip = np.array([min(v-1, round(c*v/s)) for c, v, s in zip(self.cursor, self.view, self.size)], np.int32)
        arrow = tip+np.array([(0, 0), (0, 16), (4, 12), (8, 19), (11, 17), (7, 10), (13, 10)], np.int32)
        cv.polylines(image, [arrow], True, (255, 255, 255), 3, cv.LINE_AA)
        cv.fillPoly(image, [arrow], (0, 0, 0), cv.LINE_AA)
        return cv.imencode('.jpg', image, [cv.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def decode(jpg):
    return cv.imdecode(np.frombuffer(jpg, np.uint8), cv.IMREAD_COLOR)


def data_url(jpg):
    return 'data:image/jpeg;base64,'+base64.b64encode(jpg).decode()


def difference(one, other, bounds=None):
    """Changed pixels between two pictures the model got."""
    one, other = decode(one), decode(other)
    if one.shape != other.shape:
        return one.size
    if bounds:
        x, y, right, bottom = bounds
        one, other = one[y:bottom, x:right], other[y:bottom, x:right]
        if not one.size:
            return OTHER+1
    return cv.countNonZero(cv.threshold(cv.cvtColor(cv.absdiff(one, other), cv.COLOR_BGR2GRAY), VISIBLE, 255, cv.THRESH_BINARY)[1])


def touched(before, after, spot):
    """Whether what is around the place of a click looks different, if only in its shade."""
    x, y = (round(v) for v in spot)
    one, other = (decode(f.jpg)[max(0, y-LINE):y+LINE, max(0, x-LINE):x+LINE] for f in (before, after))
    return one.shape != other.shape or bool((cv.absdiff(one, other).max(axis=2) > SHADE).mean() > TOUCHED)


def altered(before, after, bounds=None):
    """Whether anything in these bounds looks different, if only in its shade, and is more than a blinking text cursor.
    Nothing does in a window that is on another monitor."""
    left, top, right, bottom = bounds or (0, 0, None, None)
    one, other = (decode(f.jpg)[top:bottom, left:right] for f in (before, after))
    if not one.size or not other.size:
        return False
    return one.shape != other.shape or bool((cv.absdiff(one, other).max(axis=2) > SHADE).sum() > OTHER)


def jumped(before, seen, after, y, span=slice(None)):
    """Whether something in the line at this height became something else at once after the model saw it: a list that moved up,
    a dialog. What moves by itself changes little by little, and the model may have aimed at where it is going.
    `before` are three captures from before that. What changed each time changes always and says nothing. Twice is not enough:
    a click that removes a line and a new line that comes in are two changes."""
    def line(frame):
        return cv.imdecode(np.frombuffer(frame.jpg, np.uint8), cv.IMREAD_GRAYSCALE)[max(0, y-LINE):y+LINE, span]

    def mask(one, other):
        return cv.threshold(cv.absdiff(one, other), VISIBLE, 255, cv.THRESH_BINARY)[1]
    start = line(seen)
    calm = np.full_like(start, 255)
    if len(before) == 3:
        a, b, c = map(line, before)
        always = cv.bitwise_and(cv.bitwise_and(mask(a, b), mask(b, c)), mask(c, start))
        calm = cv.bitwise_not(cv.dilate(always, np.ones((LINE, LINE), np.uint8)))

    def changed(one, other):
        return cv.countNonZero(cv.bitwise_and(mask(one, other), calm))
    total = changed(start, line(after[-1])) if after else 0
    if total <= OTHER:
        return False
    old, new = -1, len(after)-1  # the captures between which it became something else
    while new-old > 1:
        middle = (old+new)//2
        if changed(start, line(after[middle])) > OTHER:
            new = middle
        else:
            old = middle
    return changed(start if old < 0 else line(after[old]), line(after[new])) >= total/2


def only_pointer(mask, before, start, end):
    """A small change around the places of a pointer that moved with no button down."""
    if not before or not (start['running'] or end['running']) or start['finished'] != end['finished']:
        return False
    if any(p['pressed'] for p in (before, start, end)):
        return False
    points = np.array([p['cursor'] for p in (before, start, end)])
    if np.max(np.ptp(points, axis=0)) < 2:
        return False
    y, x = mask.nonzero()
    if not len(x) or len(x) > 2*32**2:
        return False
    near = (np.abs(x[:, None]-points[:, 0]) <= 32) & (np.abs(y[:, None]-points[:, 1]) <= 32)
    return bool(near.any(axis=1).all() and near[:, 0].any() and near[:, 1:].any())


def densest(mask):
    """Most changed pixels in one place. Neighbouring changes count together."""
    height, width = mask.shape
    blobs, _ = cv.findContours(cv.dilate(mask, np.ones((9, 9), np.uint8)), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    x, y, w, h = cv.boundingRect(max(blobs, key=cv.contourArea))
    nearby = [b for b in blobs if cv.contourArea(b) > 120
              and abs(cv.boundingRect(b)[0]-x) < 180 and abs(cv.boundingRect(b)[1]-y) < 260]
    if len(blobs) > 1 and nearby:
        x, y, w, h = cv.boundingRect(np.vstack(nearby))
    if cv.countNonZero(mask) > height*width*.20:
        x, y, w, h = cv.boundingRect(mask)
    return cv.countNonZero(mask[max(0, y-34):y+h+34, max(0, x-38):x+w+38])


class Changes:
    """Compares each capture with the one before. The inputs at its start and end tell our own pointer apart."""
    def __init__(self):
        self.previous = None
        self.inputs = None
        self.tiles = deque(maxlen=3)  # small copies of the last captures: a dialog may fade in over several
        self.usual = deque(maxlen=8)  # shares that changed lately. A film or a game that scrolls changes everything all the time
        self.replaced = False         # whether the last capture shows another screen than those

    def compare(self, jpg, start, end):
        """Changed pixels, and whether the scene changed."""
        now = decode(jpg)
        old, self.previous = self.previous, now
        before, self.inputs = self.inputs, start
        self.replaced = False
        if old is None or old.shape != now.shape:
            self.tiles.clear()
            self.usual.clear()
            return 0, False
        small = cv.resize(cv.cvtColor(now, cv.COLOR_BGR2GRAY), None, fx=1/16, fy=1/16, interpolation=cv.INTER_AREA)
        faint = max((float((cv.absdiff(small, t) > 5).mean()) for t in self.tiles), default=0)
        self.tiles.append(small)
        mask = cv.threshold(cv.cvtColor(cv.absdiff(old, now), cv.COLOR_BGR2GRAY), VISIBLE, 255, cv.THRESH_BINARY)[1]
        pixels = cv.countNonZero(mask)
        major = pixels >= MAJOR and not only_pointer(mask, before, start, end) and densest(mask) >= MAJOR
        share = pixels/mask.size
        strong, weak = (median(u) for u in zip(*self.usual)) if self.usual else (0, 0)
        self.replaced = major and share >= max(SCENE, 2*strong) or faint >= max(DIMMED, 2*weak)
        self.usual.append((share, faint))
        return pixels, major


def speeds(frames):
    """Screens per second of each distinct thing seen moving between two recent captures.
    What is too fast to be found again .12 s later is looked for in the captures right after each other."""
    return moved(frames, .12, .004) or moved(frames, .03, .01)


def moved(frames, apart, least):
    latest = frames[-1]
    earlier = next((f for f in reversed(frames) if latest.at-f.at >= apart), None)
    if earlier is None or latest.at-earlier.at > .25:
        return []
    before, now = (cv.cvtColor(decode(f.jpg), cv.COLOR_BGR2GRAY) for f in (earlier, latest))
    if before.shape != now.shape:
        return []
    mask = cv.threshold(cv.absdiff(before, now), VISIBLE, 255, cv.THRESH_BINARY)[1]
    points = cv.goodFeaturesToTrack(now, 16, .05, 36, mask=mask)
    if points is None:
        return []
    old, found, error = cv.calcOpticalFlowPyrLK(now, before, points, None)
    back, valid, _ = cv.calcOpticalFlowPyrLK(before, now, old, None)
    result = []
    for i, p in enumerate(points[:, 0]):
        if not found[i, 0] or not valid[i, 0] or error[i, 0] > 16 or math.dist(p, back[i, 0]) > 2:
            continue
        distance = math.hypot(*((p-old[i, 0])/now.shape[::-1]))
        if distance >= least:
            result.append(distance/(latest.at-earlier.at))
    return result
