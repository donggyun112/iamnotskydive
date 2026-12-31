"""What the model writes and draws over the screen for the user. It lies above every app, clicks go through it, and no
document ever contains it. The model sees it in its screens like everything else. While the user's pointer is on something
of it, an X at its corner closes it."""
import math
import time

import Quartz
from AppKit import (NSAttributedString, NSButton, NSColor, NSEvent, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                    NSImage, NSImageSymbolConfiguration, NSPanel, NSPopUpMenuWindowLevel, NSScreen, NSWindow)
from Quartz import CATransaction

TITLE = 'ink'   # tells this window from the others of the engine, which the model does not see
CORNER = 60     # degrees. A pen that turns less than this at a point goes through it in a curve
CLOSE = 24      # size of the X
LINGER = .5     # seconds it stays when the pointer has left
MARGIN = 16     # pixels a line of text keeps from the right edge of the screen. A longer one goes on below


def flat(item):
    """A see-through stroke ends flat, as one of a marker does. A wide one is a background."""
    return item['tool'] == 'pen' and item['color'][3] < 1 and len(set(item['points'])) > 1  # one point is a dot


def outline(item):
    """The edge of a stroke or a text."""
    if item['tool'] == 'text':
        return Quartz.CGPathCreateWithRect((item['at'], item['box']), None)
    return Quartz.CGPathCreateCopyByStrokingPath(stroke(item['points']), None, item['size'], 0 if flat(item) else 1, 1, 10)


def touches(eraser, item):
    """Whether the eraser passes over any part of a text or a stroke."""
    return bool(Quartz.CGPathIntersectsPath(outline(eraser), outline(item), False))


def erased(eraser, items):
    """What the eraser leaves. A see-through stroke stays when something drawn on it goes."""
    hit = [touches(eraser, i) for i in items]
    return [i for k, i in enumerate(items) if not hit[k] or flat(i) and any(hit[k+1:])]


def cards(items):
    """The rounded cards behind the texts as (color, radius, left, top, right, bottom). Lines that start at the same
    place, one below the other, share one."""
    found = []
    for item in sorted((i for i in items if i.get('card')), key=lambda i: i['at'][1]):
        (x, y), (w, h), size = item['at'], item['box'], item['size']
        for card in found:
            if card['x'] == x and card['color'] == item['card'] and y-card['bottom'] <= 1.2*size:
                card.update(right=max(card['right'], x+w), bottom=max(card['bottom'], y+h))
                break
        else:
            found.append(dict(x=x, color=item['card'], size=size, top=y, right=x+w, bottom=y+h))
    return [(c['color'], .65*c['size'], c['x']-.6*c['size'], c['top']-.35*c['size'], c['right']+.6*c['size'],
             c['bottom']+.35*c['size']) for c in found]


def bounds(items):
    """Left, top, right and bottom of all of them, with their cards."""
    boxes = [card[2:] for card in cards(items)]
    for i in items:
        if flat(i):
            (left, top), (w, h) = Quartz.CGPathGetPathBoundingBox(outline(i))
            boxes.append((left, top, left+w, top+h))
        elif i['tool'] == 'pen':
            (xs, ys), half = zip(*i['points']), i['size']/2
            boxes.append((min(xs)-half, min(ys)-half, max(xs)+half, max(ys)+half))
        else:
            (x, y), (w, h) = i['at'], i['box']
            boxes.append((x, y, x+w, y+h))
    left, top, right, bottom = zip(*boxes)
    return min(left), min(top), max(right), max(bottom)


def together(items):
    """What the user sees as one thing: the lines on one card, and strokes that touch, such as the parts of an arrow."""
    def joined(a, b):
        if a['tool'] == b['tool'] == 'pen':
            (p, (l, t, r, u)), (q, (x, y, z, w)) = edges[id(a)], edges[id(b)]
            return l <= z and x <= r and t <= w and y <= u and Quartz.CGPathIntersectsPath(p, q, False)
        return bool(a.get('card') and b.get('card')) and len(cards([a, b])) == 1
    edges = {id(i): (outline(i), bounds([i])) for i in items if i['tool'] == 'pen'}
    groups = []
    for item in sorted(items, key=lambda i: i['points'][0][1]):  # from the top, as cards grow
        mine = [g for g in groups if any(joined(i, item) for i in g)]
        groups = [g for g in groups if not any(g is m for m in mine)]+[[i for g in mine for i in g]+[item]]
    return groups


def pointed(groups, x, y):
    """The smallest thing at this point, of what `together` found."""
    def size(box):
        return (box[2]-box[0])*(box[3]-box[1])
    here = [(size(b), k) for k, g in enumerate(groups) if (b := bounds(g))[0]-4 <= x <= b[2]+4 and b[1]-4 <= y <= b[3]+4]
    return groups[min(here)[1]] if here else None


def stroke(points):
    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(path, None, *points[0])
    if len(points) == 1:
        Quartz.CGPathAddLineToPoint(path, None, *points[0])
    closed = len(points) > 3 and points[0] == points[-1]

    def pull(k):
        """How the pen moves through point k, nothing at an end or a corner."""
        if 0 < k < len(points)-1:
            before, after = points[k-1], points[k+1]
        elif closed:
            before, after = points[-2], points[1]
        else:
            return 0, 0
        (x, y), last = points[k], math.atan2(points[k][1]-before[1], points[k][0]-before[0])
        turn = math.degrees(math.atan2(after[1]-y, after[0]-x)-last)
        if abs((turn+180) % 360-180) >= CORNER:
            return 0, 0
        return (after[0]-before[0])/6, (after[1]-before[1])/6
    for k in range(1, len(points)):
        (ax, ay), (bx, by), a, b = pull(k-1), pull(k), points[k-1], points[k]
        Quartz.CGPathAddCurveToPoint(path, None, a[0]+ax, a[1]+ay, b[0]-bx, b[1]-by, *b)
    return path


class Cross(NSButton):
    def acceptsFirstMouse_(self, event):
        return True  # one click is enough, whatever app is in front

    def close_(self, sender):
        self.closed()


class Ink:
    def __init__(self):
        screen = NSScreen.screens()[0]  # the one the model works on
        self.width, self.height = screen.frame().size
        self.scale = screen.backingScaleFactor()
        self.items, self.groups = [], None  # the groups are looked for when the pointer is
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (self.width, self.height)), 0, 2, False)
        self.window.setTitle_(TITLE)
        self.window.setAnimationBehavior_(2)  # gone at once, without fading
        self.window.setReleasedWhenClosed_(False)
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setIgnoresMouseEvents_(True)
        self.window.setLevel_(NSPopUpMenuWindowLevel+1)
        self.window.setCollectionBehavior_(1 | 16 | 256)  # on every space, in place, also over full-screen apps
        self.window.contentView().setWantsLayer_(True)
        self.root = Quartz.CALayer.layer()
        self.root.setGeometryFlipped_(True)  # counts from the top, as the model does. The view's own layer ignores this
        self.root.setFrame_(((0, 0), (self.width, self.height)))
        self.window.contentView().layer().addSublayer_(self.root)

        self.under, self.left = None, 0  # what the X would close, and when the pointer was last on it
        self.panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (CLOSE, CLOSE)), 128, 2, False)
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setLevel_(NSPopUpMenuWindowLevel+2)
        self.panel.setCollectionBehavior_(1 | 16 | 256)
        cross = Cross.alloc().initWithFrame_(((0, 0), (CLOSE, CLOSE)))
        look = NSImageSymbolConfiguration.configurationWithPointSize_weight_scale_(17, .3, 2).configurationByApplyingConfiguration_(
            NSImageSymbolConfiguration.configurationWithPaletteColors_([NSColor.whiteColor(), NSColor.colorWithWhite_alpha_(.35, 1)]))
        cross.setImage_(NSImage.imageWithSystemSymbolName_accessibilityDescription_('xmark.circle.fill', 'Close')
                        .imageWithSymbolConfiguration_(look))
        cross.setBordered_(False)
        cross.setToolTip_('Close')
        cross.closed = self.close
        cross.setTarget_(cross)
        cross.setAction_('close:')
        self.panel.setContentView_(cross)

    def watch(self):
        """Called again and again: shows the X while the user's pointer is on something."""
        at, now = NSEvent.mouseLocation(), time.monotonic()
        x, y = at.x, self.height-at.y
        if self.groups is None:
            self.groups = together(self.items)
        found = pointed(self.groups, x, y)
        if self.under:
            (left, bottom), (w, h) = self.panel.frame()
            if left <= at.x <= left+w and bottom <= at.y <= bottom+h:
                self.left = now
                return
        if found:
            self.left = now
            if found != self.under:
                self.under = found
                left, top, *_ = bounds(found)
                self.panel.setFrameOrigin_((max(0, left-CLOSE/2), min(self.height-CLOSE, self.height-top-CLOSE/2)))
                self.panel.orderFrontRegardless()
        elif self.under and now > self.left+LINGER:
            self.hide()

    def hide(self):
        self.under = None
        self.panel.orderOut_(None)

    def close(self):
        if self.under:
            self.items = [i for i in self.items if not any(i is u for u in self.under)]
        self.show()

    def draw(self, item):
        """One command of the model, in pixels of the screen."""
        if item['tool'] == 'clear':
            self.items = []
        elif item['tool'] == 'eraser':
            self.items = erased(item, self.items)
        elif item['tool'] == 'pen':
            self.items.append(item)
        else:
            self.items = [i for i in self.items if i['tool'] == 'pen' or i['at'] != item['at']]  # it takes the place of that one
            space = max(4*item['size'], self.width-item['at'][0]-MARGIN), self.height
            size = self.written(item).boundingRectWithSize_options_(space, 1).size  # 1: as many lines as it takes
            self.items.append(dict(item, box=(math.ceil(size.width)+1, math.ceil(size.height))))
        self.show()

    def written(self, item):
        r, g, b, a = item['color']
        return NSAttributedString.alloc().initWithString_attributes_(item['text'], {
            NSFontAttributeName: NSFont.systemFontOfSize_weight_(item['size'], .23),
            NSForegroundColorAttributeName: NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)})

    def show(self):
        self.hide()
        self.groups = None
        CATransaction.begin()
        CATransaction.setDisableActions_(True)
        layers = []
        for color, radius, left, top, right, bottom in cards(self.items):
            layer = Quartz.CALayer.layer()
            layer.setFrame_(((left, top), (right-left, bottom-top)))
            layer.setCornerRadius_(min(radius, (bottom-top)/2))
            layer.setBackgroundColor_(Quartz.CGColorCreateSRGB(*color))
            layers.append(layer)
        for item in self.items:
            if item['tool'] == 'pen':
                layer = Quartz.CAShapeLayer.layer()
                layer.setPath_(stroke(item['points']))
                layer.setStrokeColor_(Quartz.CGColorCreateSRGB(*item['color']))
                layer.setFillColor_(None)
                layer.setLineWidth_(item['size'])
                layer.setLineJoin_('round')
                layer.setLineCap_('butt' if flat(item) else 'round')
            else:
                layer = Quartz.CATextLayer.layer()
                layer.setString_(self.written(item))
                layer.setWrapped_(True)
                layer.setFrame_((item['at'], item['box']))
            layer.setContentsScale_(self.scale)
            layers.append(layer)
        self.root.setSublayers_(layers)
        if self.items:
            self.window.orderFrontRegardless()
        else:
            self.window.orderOut_(None)
        CATransaction.commit()
        CATransaction.flush()  # last, or the first drawing would show only with the second one
