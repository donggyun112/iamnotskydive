"""One look at the screen: the capture, what changed since the one before, and the picture the model gets."""
import base64
import math
from dataclasses import dataclass, field

import cv2 as cv
import numpy as np

VIEW = (1024/1376, 660/890)  # the share of the browser window's size that is sent, except after inspect
VISIBLE = 36   # a pixel changed when its brightness moved more than this
MAJOR = 300    # changed pixels in one place that count as a change of the scene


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


def difference(one, other):
    """Changed pixels between two pictures the model got."""
    one, other = decode(one), decode(other)
    if one.shape != other.shape:
        return one.size
    return cv.countNonZero(cv.threshold(cv.cvtColor(cv.absdiff(one, other), cv.COLOR_BGR2GRAY), VISIBLE, 255, cv.THRESH_BINARY)[1])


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

    def compare(self, jpg, start, end):
        """Changed pixels, and whether the scene changed."""
        now = decode(jpg)
        old, self.previous = self.previous, now
        before, self.inputs = self.inputs, start
        if old is None or old.shape != now.shape:
            return 0, False
        mask = cv.threshold(cv.cvtColor(cv.absdiff(old, now), cv.COLOR_BGR2GRAY), VISIBLE, 255, cv.THRESH_BINARY)[1]
        pixels = cv.countNonZero(mask)
        major = pixels >= MAJOR and not only_pointer(mask, before, start, end) and densest(mask) >= MAJOR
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
