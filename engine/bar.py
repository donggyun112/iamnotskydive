"""A small field that floats over the screen. Enter starts the goal in a process of its own, the button stops it.
What is entered meanwhile goes to the work under way. Below the field turns a small flower until the work has a plan, then
the step it is at is named there. The microphone stays on until its button is pressed again."""
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import objc
import Quartz
from AppKit import (NSApplication, NSAttributedString, NSBezierPath, NSButton, NSColor, NSCursor, NSEvent, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSImage, NSMenu, NSMenuItem, NSPanel, NSRunningApplication, NSScreen, NSFloatingWindowLevel,
                    NSStatusBar, NSTextAlignmentCenter, NSTextField, NSTimer, NSTrackingArea, NSView, NSVisualEffectView, NSWorkspace)
from Foundation import NSBundle, NSDistributedNotificationCenter, NSObject, NSUserDefaults

from . import settings
from .ink import Ink
from .window import Window, forbidden

WIDTH, HEIGHT = 240, 36
WIDE, LINES = 430, 8  # the field with a long text, and how many lines of it are seen at once
FLOWER = 32          # size of what turns below the field
PETAL, REACH = 6.5, 7.6  # radius of its six petals, and how far out they are
NAME, GAP = 28, 6    # height of the name of the step, and its distance from the field
RING = 3             # the line around the field
DOWN, UP, DRAGGED = 1, 2, 6  # mouse events
SLACK = 3            # a hand moves this far in a click
TOP, SIDE = 10, 8    # distance from the menu bar, and from the left or right edge of the screen
PLACE = 'iamnotskydive.bar.place'  # where macOS keeps the place the user gave the field
HINT = 'Control computer'
LISTENER = Path(__file__).resolve().parent.parent/'native/target/release/listen'  # native/build.sh makes it
OPENED = 'iamnotskydive.bar.opened'


class Panel(NSPanel):
    yielding = False

    def canBecomeKeyWindow(self):
        return not self.yielding  # a window without a title bar takes no typing otherwise

    def sendEvent_(self, event):
        """Dragging moves the field, wherever it is taken hold of. With text in it, dragging over that selects."""
        if event.type() != DOWN or self.delegate() is None or self.delegate().selects_(event.locationInWindow()):
            return objc.super(Panel, self).sendEvent_(event)
        x, y = event.locationInWindow()
        while (later := self.nextEventMatchingMask_(1 << UP | 1 << DRAGGED)).type() == DRAGGED:
            if math.dist((x, y), later.locationInWindow()) > SLACK:
                return self.performWindowDragWithEvent_(event)
        button = self.contentView().hitTest_((x, y))
        if isinstance(button, NSButton):  # it takes no press that comes together with its release
            return button.performClick_(None)
        self.postEvent_atStart_(later, True)  # a click after all
        objc.super(Panel, self).sendEvent_(event)

    def _hasActiveAppearance(self):
        return True  # macOS draws the bright edge of glass only then. Without this private method just the edge is missing


class Flower(NSView):
    """Says that work is under way."""
    def grow(self):
        try:
            glass, fuse = (objc.lookUpClass(n) for n in ('NSGlassEffectView', 'NSGlassEffectContainerView'))
        except objc.nosuchclass_error:
            glass = fuse = None
        box = NSView.alloc().initWithFrame_(self.bounds())
        self.petals = []
        for radius in [PETAL]*6+[REACH+1]:  # the last one is the middle
            petal = (glass or NSView).alloc().initWithFrame_(((0, 0), (2*radius, 2*radius)))
            if glass:
                petal.setCornerRadius_(radius)
            else:
                petal.setWantsLayer_(True)
                petal.layer().setCornerRadius_(radius)
            box.addSubview_(petal)
            self.petals.append((petal, radius))
        if fuse:  # shapes that touch become one piece of glass
            whole = fuse.alloc().initWithFrame_(self.bounds())
            whole.setSpacing_(2)
            whole.setContentView_(box)
            box = whole
        self.addSubview_(box)
        self.angle = 0
        self.turn_(None)
        if not NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion():
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1/30, self, 'turn:', None, True)
        self.setToolTip_('Working')
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_('AXImage')
        self.setAccessibilityLabel_('Working')

    def paint_(self, color):
        for petal, _ in self.petals:
            if hasattr(petal, 'setTintColor_'):
                petal.setTintColor_(color.colorWithAlphaComponent_(.75))
            else:
                petal.layer().setBackgroundColor_(color.CGColor())

    def turn_(self, timer):
        if timer and self.isHidden():
            return
        self.angle += math.tau/8/30  # once in 8 seconds
        for i, (petal, radius) in enumerate(self.petals):
            angle, far = self.angle+math.tau*i/6, REACH if i < 6 else 0
            petal.setFrameOrigin_((FLOWER/2+far*math.sin(angle)-radius, FLOWER/2+far*math.cos(angle)-radius))


def background(width=WIDTH, height=HEIGHT):
    """Liquid Glass where macOS has it, the older blur before that."""
    frame = ((0, 0), (width, height))
    try:
        glass = objc.lookUpClass('NSGlassEffectView').alloc().initWithFrame_(frame)
        glass.setCornerRadius_(height/2)
        return glass
    except objc.nosuchclass_error:
        blur = NSVisualEffectView.alloc().initWithFrame_(frame)
        blur.setMaterial_(13)  # HUD window
        blur.setState_(1)      # also while another app is active
        blur.setWantsLayer_(True)
        blur.layer().setCornerRadius_(height/2)
        blur.layer().setMasksToBounds_(True)
        return blur


def put(back, content):
    back.setContentView_(content) if hasattr(back, 'setContentView_') else back.addSubview_(content)


def shimmer(label):
    """A darker band passes over the words while the work goes on."""
    label.setWantsLayer_(True)
    if NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion():
        return
    size, band = label.frame().size, Quartz.CAGradientLayer.layer()
    band.setFrame_(((-size.width, 0), (3*size.width, size.height)))
    band.setStartPoint_((0, .5))
    band.setEndPoint_((1, .5))
    band.setColors_([Quartz.CGColorCreateGenericGray(1, a) for a in (1, 1, .4, 1, 1)])
    band.setLocations_([0, .35, .5, .65, 1])
    sweep = Quartz.CABasicAnimation.animationWithKeyPath_('transform.translation.x')
    sweep.setFromValue_(-size.width)
    sweep.setToValue_(size.width)
    sweep.setDuration_(2)
    sweep.setRepeatCount_(math.inf)
    sweep.setRemovedOnCompletion_(False)
    band.addAnimation_forKey_(sweep, 'sweep')
    label.layer().setMask_(band)


def picture(draw, size=24):
    """An icon in the colour of its button."""
    def paint(rect):
        draw()
        return True
    image = NSImage.imageWithSize_flipped_drawingHandler_((size, size), False, paint)
    image.setTemplate_(True)
    return image


def microphone():
    line = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((9.25, 9.75), (5.5, 9)), 2.75, 2.75)
    line.moveToPoint_((6.9, 12.6))
    line.curveToPoint_controlPoint1_controlPoint2_((12, 7.6), (6.9, 9.4), (9.1, 7.6))
    line.curveToPoint_controlPoint1_controlPoint2_((17.1, 12.6), (14.9, 7.6), (17.1, 9.4))
    line.moveToPoint_((12, 7.6))
    line.lineToPoint_((12, 5.4))
    line.setLineWidth_(1.2)
    line.setLineCapStyle_(1)
    line.stroke()


def cross():
    line = NSBezierPath.bezierPath()
    for a, b in (((6.5, 6.5), (13.5, 13.5)), ((6.5, 13.5), (13.5, 6.5))):
        line.moveToPoint_(a)
        line.lineToPoint_(b)
    line.setLineWidth_(1.4)
    line.setLineCapStyle_(1)
    line.stroke()


def square():
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((7.5, 7.5), (9, 9)), 2, 2).fill()


def mark():
    """The symbol of the app, 20 by 20: the engine's pointer (see desktop.py) and the ring of a press."""
    x, y = 8.4, 11.6
    ring = NSBezierPath.bezierPath()
    ring.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_((x, y), 5.2, 0, 269)  # open where the pointer is
    ring.setLineWidth_(1.4)
    ring.stroke()
    tip = NSBezierPath.bezierPath()
    tip.moveToPoint_((x, y))
    for right, down in ((21, 8), (11, 12), (7.5, 22)):
        tip.lineToPoint_((x+.4*right, y-.4*down))
    tip.closePath()
    tip.setLineWidth_(1.2)
    tip.setLineJoinStyle_(1)
    tip.fill()
    tip.stroke()


def shape_pointer():
    """macOS lets only the app in front shape the pointer, and the field is mostly over another app. This private setting allows it."""
    library = {}
    objc.loadBundleFunctions(NSBundle.bundleWithPath_('/System/Library/PrivateFrameworks/SkyLight.framework'), library,
                             [('CGSMainConnectionID', b'i'), ('CGSSetConnectionProperty', b'iii@@')])
    if len(library) == 2:
        me = library['CGSMainConnectionID']()
        library['CGSSetConnectionProperty'](me, me, 'SetsCursorInBackground', True)


class Bar(NSObject):
    def mouseMoved_(self, event):
        """The text pointer over all of the field but its buttons."""
        at = self.mic.superview().convertPoint_fromView_(event.locationInWindow(), None)
        text = at.x < self.mic.frame().origin.x or at.y > HEIGHT
        text = text and (self.cross.isHidden() or not Quartz.CGRectContainsPoint(self.cross.frame(), event.locationInWindow()))
        (NSCursor.IBeamCursor() if text else NSCursor.arrowCursor()).set()

    def mouseEntered_(self, event):
        self.mouseMoved_(event)

    def mouseExited_(self, event):
        NSCursor.arrowCursor().set()

    def open(self):
        self.work = self.ear = None
        self.idle = False  # it only waits for the user to say something
        self.stopping = self.leaving = False
        self.placing = False
        self.place = NSUserDefaults.standardUserDefaults().arrayForKey_(PLACE)  # the left and upper edge
        self.moved = False  # by the user, who may still hold it
        if not self.place or not self.area():
            area = NSScreen.screens()[0].visibleFrame()  # the screen the engine works on
            self.place = area.origin.x+(area.size.width-WIDTH)/2-RING, area.origin.y+area.size.height
        self.place = self.nearest()
        self.panel = Panel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (WIDTH+2*RING, HEIGHT+2*RING)), 128, 2, False)  # takes typing without making this the active app
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setCollectionBehavior_(1 | 16 | 256)  # on every space, in place, also over full-screen apps
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(False)  # it would draw a hard dark line around the glass
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setAnimationBehavior_(3)  # grows a little as it comes and blurs as it goes, as windows of macOS do

        self.last = Panel.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (1, 1)), 128, 2, False)
        self.last.setAlphaValue_(0)
        self.last.setAnimationBehavior_(2)
        self.last.setHidesOnDeactivate_(False)

        self.field = NSTextField.alloc().initWithFrame_(((12, 9), (WIDTH-50, 18)))
        self.field.setBordered_(False)
        self.field.setDrawsBackground_(False)
        self.field.setFocusRingType_(1)
        self.font = NSFont.systemFontOfSize_weight_(13, .23)
        self.field.setFont_(self.font)
        self.field.cell().setWraps_(True)
        self.field.setDelegate_(self)
        self.shift = 0  # how much further left it begins while it is wide
        self.size = self.goal = None  # its width, height and the radius of its corners, now and when it has grown
        self.growing = None  # the timer meanwhile
        self.field.cell().setSendsActionOnEndEditing_(False)  # Enter only
        self.field.setTarget_(self)
        self.field.setAction_('start:')
        self.mic, self.halt = (NSButton.alloc().initWithFrame_(((0, 6), (24, 24))) for _ in range(2))
        for button, name, tip, action in ((self.mic, microphone, 'Speak', 'dictate:'), (self.halt, square, 'Stop', 'stop:')):
            button.setBordered_(False)
            button.setImage_(picture(name))
            button.setToolTip_(tip)
            button.setAccessibilityLabel_(tip)
            button.setTarget_(self)
            button.setAction_(action)
        self.halt.setFrameOrigin_((WIDTH-30, 6))
        for button in (self.mic, self.halt):
            button.setWantsLayer_(True)
            button.layer().setCornerRadius_(12)
        self.halt.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        self.halt.setContentTintColor_(NSColor.blackColor())

        self.cross = NSButton.alloc().initWithFrame_(((0, 0), (20, 20)))
        self.cross.setBordered_(False)
        self.cross.setImage_(picture(cross, 20))
        self.cross.setToolTip_('Close')
        self.cross.setAccessibilityLabel_('Close')
        self.cross.setTarget_(self)
        self.cross.setAction_('close:')
        self.cross.setWantsLayer_(True)
        self.cross.layer().setCornerRadius_(10)
        self.cross.layer().setBorderWidth_(1)
        self.cross.layer().setBorderColor_(NSColor.whiteColor().colorWithAlphaComponent_(.35).CGColor())
        self.cross.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(.25, .95).CGColor())
        self.cross.setContentTintColor_(NSColor.whiteColor())

        self.content = content = NSView.alloc().initWithFrame_(((0, 0), (WIDTH, HEIGHT)))
        content.setClipsToBounds_(True)  # the text has its full size before the field does
        for view in (self.field, self.mic, self.halt):
            content.addSubview_(view)
        shape_pointer()
        content.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            content.bounds(), 1 | 2 | 0x80 | 0x200, self, None))  # entered, left and moved, also while another app is in front
        self.back = background()
        put(self.back, content)
        self.name = NSTextField.labelWithString_('')
        self.name.setFont_(NSFont.systemFontOfSize_weight_(12, .3))
        self.name.setAlignment_(NSTextAlignmentCenter)
        self.name.cell().setLineBreakMode_(4)  # an ellipsis at the end
        self.named = background(WIDTH, NAME)
        self.words = NSView.alloc().initWithFrame_(((0, 0), (WIDTH, NAME)))
        self.words.addSubview_(self.name)
        self.using = ''
        put(self.named, self.words)
        self.flower = Flower.alloc().initWithFrame_(((RING+(WIDTH-FLOWER)/2, 0), (FLOWER, FLOWER)))
        self.flower.grow()
        self.ring = NSView.alloc().initWithFrame_(((0, 0), (WIDTH+2*RING, HEIGHT+2*RING)))
        self.ring.setWantsLayer_(True)
        self.ring.layer().setCornerRadius_(HEIGHT/2+RING)
        self.ring.layer().setBorderWidth_(RING)
        self.paint()
        root = NSView.alloc().initWithFrame_(((0, 0), (WIDTH, HEIGHT)))
        for view in (self.ring, self.back, self.named, self.flower, self.cross):
            root.addSubview_(view)
        self.panel.setContentView_(root)
        self.panel.setDelegate_(self)
        self.show_(HINT)
        self.panel.orderFrontRegardless()
        self.icon = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        self.icon.button().setImage_(picture(mark, 20))
        self.icon.button().setToolTip_('I Am Not Skydive')
        self.icon.button().setAccessibilityLabel_('I Am Not Skydive')
        self.choices = NSMenu.alloc().init()
        self.choices.setAutoenablesItems_(False)
        self.choices.setDelegate_(self)  # filled each time it opens
        self.icon.setMenu_(self.choices)
        self.icon.setAutosaveName_('iamnotskydive')  # macOS keeps the place the user drags it to

    @objc.python_method
    def paint(self):
        """In the colour the user chose, which the engine's pointer has too."""
        color = NSColor.colorWithSRGBRed_green_blue_alpha_(*settings.color(), 1)
        self.ring.layer().setBorderColor_(color.CGColor())
        self.flower.paint_(color)
        if hasattr(self.back, 'setTintColor_'):  # the older blur takes no colour
            self.back.setTintColor_(color.colorWithAlphaComponent_(.5))

    def show_(self, hint):
        """The field, and while it works the flower or the name of the step below it."""
        working, named = bool(self.work) and not self.idle, bool(self.name.stringValue())
        self.say(hint)
        tip = 'Stop listening' if self.ear else 'Speak'
        self.mic.setContentTintColor_(NSColor.systemRedColor() if self.ear else NSColor.labelColor())
        self.mic.layer().setBackgroundColor_((NSColor.whiteColor() if self.ear else NSColor.clearColor()).CGColor())  # red is hard to see on some colours
        self.mic.setToolTip_(tip)
        self.mic.setAccessibilityLabel_(tip)
        self.halt.setHidden_(not working)
        self.flower.setHidden_(named or not working)
        self.named.setHidden_(not named or not working)
        self.lay_out()
        shimmer(self.name)

    @objc.python_method
    def text(self):
        """Asked of the editor while there is one: the field itself would end a Hangul letter that is not complete yet."""
        editor = self.field.currentEditor()
        return str(editor.string() if editor else self.field.stringValue())

    @objc.python_method
    def lay_out(self):
        """One line, or wider and as high as the text needs when that does not fit."""
        working, text = bool(self.work) and not self.idle, self.text()
        room = WIDTH-(76 if working else 46)

        def size(width):
            return NSAttributedString.alloc().initWithString_attributes_(text, {NSFontAttributeName: self.font}).boundingRectWithSize_options_(
                (width, 1e6), 1 | 2).size  # by lines, with the space between them
        line = self.font.ascender()-self.font.descender()+self.font.leading()
        long = '\n' in text or size(1e6).width > room-6
        width, height, radius = WIDTH, HEIGHT, HEIGHT/2
        if long:
            width, radius = WIDE, 24
            shown = math.ceil(min(max(size(WIDE-36).height, line), LINES*math.ceil(line)))+2
            height = 11+shown+HEIGHT
        self.text_at = (15, 11+shown, WIDE-30, shown) if long else (12, 27, room, 18)  # from the upper edge, which stays
        self.cross.setHidden_(not long)
        if self.goal == (width, height, radius) and self.growing:
            return self.shape()
        if self.growing:
            self.growing.invalidate()
            self.growing = None
        self.goal = width, height, radius
        if not self.size or self.size == self.goal or not self.panel.isVisible() or NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion():
            self.size = self.goal
            return self.shape()
        self.begun = time.monotonic(), self.size
        self.lasts = self.panel.animationResizeTime_(((0, 0), (width+2*RING, self.panel.frame().size.height+height-self.size[1])))  # as macOS has it
        self.growing = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1/60, self, 'grow:', None, True)
        self.shape()

    def grow_(self, timer):
        start, size = self.begun
        part = min(1, (time.monotonic()-start)/self.lasts) if self.lasts else 1
        part = 1-(1-part)**3  # quick at first
        self.size = tuple(a+(b-a)*part for a, b in zip(size, self.goal))
        if part == 1:
            timer.invalidate()
            self.growing, self.size = None, self.goal
        self.shape()

    @objc.python_method
    def shape(self):
        """Everything where it belongs at the size the field has now."""
        working, (width, height, radius) = bool(self.work) and not self.idle, self.size
        x, down, wide, high = self.text_at
        self.field.setFrame_(((x, height-down), (wide, high)))
        self.mic.setFrameOrigin_((width-(60 if working else 30), 6))
        self.halt.setFrameOrigin_((width-30, 6))
        below = FLOWER+GAP-RING if working else 0
        self.content.setFrame_(((0, 0), (width, height)))
        self.back.setFrame_(((RING, below+RING), (width, height)))
        self.back.setCornerRadius_(radius) if hasattr(self.back, 'setCornerRadius_') else self.back.layer().setCornerRadius_(radius)
        self.ring.setFrame_(((0, below), (width+2*RING, height+2*RING)))
        self.ring.layer().setCornerRadius_(radius+RING)
        self.cross.setFrameOrigin_((0, below+2*RING+height-20))
        wide = min(WIDTH, self.name.intrinsicContentSize().width+28)
        self.named.setFrame_(((RING+(width-wide)/2, FLOWER-NAME), (wide, NAME)))
        self.words.setFrame_(((0, 0), (wide, NAME)))
        self.name.setFrame_(((12, 6), (wide-24, 16)))
        self.flower.setFrameOrigin_((RING+(width-FLOWER)/2, 0))
        whole, (x, top), area = height+2*RING+below, self.place, self.area()
        self.shift = (width-WIDTH)/2
        if area:  # from the middle to both sides, but not over the edge of the screen
            left, right = area.origin.x+SIDE-RING, area.origin.x+area.size.width-SIDE-RING-width
            self.shift = x-min(max(x-self.shift, min(left, x)), max(right, x+WIDTH-width))
        bottom = max(top-whole, area.origin.y) if area else top-whole  # what is below the field needs room as well
        self.placing = True
        self.panel.setFrame_display_(((x-self.shift, bottom), (width+2*RING, whole)), True)
        self.placing = False

    def controlTextDidChange_(self, note):
        self.lay_out()

    def close_(self, sender):
        """The field goes away with what is in it, until the icon in the Dock is pressed. The work goes on."""
        self.panel.orderOut_(None)
        self.step_back()

    @objc.python_method
    def say(self, hint):
        """In the empty field."""
        if self.ear:
            hint = 'Listening'
        self.field.setPlaceholderAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
            hint, {NSFontAttributeName: self.font, NSForegroundColorAttributeName: NSColor.labelColor().colorWithAlphaComponent_(.75)}))

    @objc.python_method
    def area(self):
        """What is free of the screen that the middle of the field is on, None when that is on none."""
        x, y = self.place[0]+WIDTH/2+RING, self.place[1]-HEIGHT/2-RING
        return next((s.visibleFrame() for s in NSScreen.screens() if Quartz.CGRectContainsPoint(s.frame(), (x, y))), None)

    @objc.python_method
    def nearest(self):
        """Below the menu bar at the left, in the middle or at the right, whichever is closest to where the field is."""
        area = self.area() or (self.panel.screen() or NSScreen.screens()[0]).visibleFrame()
        left, room = area.origin.x-RING, area.size.width-WIDTH
        return min((left+SIDE, left+room/2, left+room-SIDE), key=lambda x: abs(x-self.place[0])), area.origin.y+area.size.height-TOP+RING

    @objc.python_method
    def settle(self):
        """Once the user has let go of it."""
        self.moved, self.place = False, self.nearest()
        NSUserDefaults.standardUserDefaults().setObject_forKey_(self.place, PLACE)
        size = self.panel.frame().size
        self.placing = True
        self.panel.setFrame_display_animate_(((self.place[0]-self.shift, self.place[1]-size.height), size), True,
                                             not NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
        self.placing = False
        self.lay_out()  # near an edge it grows to the other side

    def selects_(self, point):
        """Whether a drag from there is over text in the field."""
        return bool(self.text()) and self.panel.contentView().hitTest_(point) in (self.field, self.field.currentEditor())

    def windowDidMove_(self, note):
        if not self.placing:  # the user did it
            frame = self.panel.frame()
            self.place, self.moved = (frame.origin.x+self.shift, frame.origin.y+frame.size.height), True

    def windowDidBecomeKey_(self, note):
        self.tell(field=True)  # the app in front stays in front, and its window takes no clicks meanwhile

    def windowDidResignKey_(self, note):
        self.tell(field=False)

    def start_(self, sender):
        words = '\n'.join(line.rstrip() for line in self.field.stringValue().strip().splitlines())
        if not words or self.stopping:
            return  # while it stops, the words stay in the field
        if not self.tell(said=words):
            if self.lacking():
                return  # they stay in the field
            self.begin('--', words)
        self.field.setStringValue_('')
        self.show_(HINT)
        self.give_back()  # the app in front takes no clicks of the engine while the field has its keyboard

    def menuNeedsUpdate_(self, choices):
        """What can do the work. A press changes to it."""
        choices.removeAllItems()

        def add(title, action=None):
            item = choices.addItemWithTitle_action_keyEquivalent_(title, action, '')
            item.setTarget_(self)
            item.setEnabled_(bool(action))
            return item
        if self.work and not self.idle:
            add('Working with '+self.using)
            choices.addItem_(NSMenuItem.separatorItem())
        add('Set by the options of this start' if self.fixed else 'Next request runs with' if self.work and not self.idle else 'Runs with')
        now = self.fixed or settings.load()
        for i, way in enumerate(settings.ways()):
            (who, model), lacks = settings.names(way), settings.missing(way) and settings.LACKS[way['mode']]
            same = way['mode'] == now['mode'] and (way['mode'] != 'agent' or way['agent'] == now['agent'])
            if same and self.fixed:
                model = settings.names(now)[1]
            item = add(who, None if self.fixed else 'use:')
            if item.respondsToSelector_('setSubtitle:'):
                item.setSubtitle_(lacks or model)
            else:  # before macOS 14.4
                item.setTitle_(f'{who} · {lacks or model}')
            item.setTag_(i)
            item.setState_(same)
        choices.addItem_(NSMenuItem.separatorItem())
        add('Settings…', 'settings:')
        add('Quit', 'quit:')

    def use_(self, sender):
        way = settings.ways()[sender.tag()]
        settings.save(mode=way['mode'], agent=way['agent'])
        self.window.fill('')
        self.lacking()

    def settings_(self, sender):
        self.window.open()

    def quit_(self, sender):
        self.leave()

    @objc.python_method
    def lacking(self):
        """Opens the settings when something is not set yet that the work needs."""
        why = self.missing()
        if why:
            self.window.open(why)
        elif forbidden():
            why = 'Not allowed'  # as it says there
            self.window.open(tab=1)
        return why

    @objc.python_method
    def begin(self, *goal):
        """Without a goal it waits for what the microphone hears."""
        self.window.close()  # the model does not see it, and it would be in the way of its clicks
        self.work = subprocess.Popen([*self.command, *goal], start_new_session=True,  # Ctrl+C reaches it through stop
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')
        os.set_blocking(self.work.stdout.fileno(), False)
        self.heard, self.idle = b'', not goal
        self.name.setStringValue_('')
        self.using = ' · '.join(settings.names(self.fixed or settings.load()))

    @objc.python_method
    def give_back(self):
        """The app in front gets the keyboard again when the window that has it goes away. So that the field stays, an
        invisible one takes it over and goes."""
        self.last.makeKeyAndOrderFront_(None)
        self.panel.yielding = True
        self.last.orderOut_(None)
        self.panel.yielding = False
        self.step_back()

    @objc.python_method
    def step_back(self):
        """A press on its icon in the Dock made this the active app. The one before comes to the front again."""
        app = NSApplication.sharedApplication()
        if app.isActive() and self.before:
            app.yieldActivationToApplication_(self.before)
            self.before.activateFromApplication_options_(NSRunningApplication.currentApplication(), 0)

    def front_(self, note):
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front and front.processIdentifier() != os.getpid():
            self.before = front

    @objc.python_method
    def tell(self, **words):
        """Whether the work under way took them."""
        if not self.work or self.work.poll() is not None:
            return False
        try:
            self.work.stdin.write(json.dumps(words)+'\n')
            self.work.stdin.flush()
            return True
        except BrokenPipeError:
            return False

    def dictate_(self, sender):
        if self.ear:
            self.deafen()
            self.tell(listening=False)  # what was said until now is still done
            return self.show_(HINT)
        if self.stopping:
            return
        if LISTENER.is_file():
            if not self.work and self.lacking():
                return
            self.sound = b''
            self.ear = subprocess.Popen([str(LISTENER)], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
            os.set_blocking(self.ear.stdout.fileno(), False)
            if not self.tell(listening=True):
                self.begin()
                self.tell(field=bool(self.panel.isKeyWindow()))
            return self.show_(HINT)
        self.panel.makeKeyWindow()  # what macOS has itself, into the field
        self.panel.makeFirstResponder_(self.field)
        NSApplication.sharedApplication().sendAction_to_from_('startDictation:', None, self)

    def stop_(self, sender):
        self.stop()

    def stop(self):
        self.deafen()
        if self.work and not self.stopping:
            self.stopping = True
            self.work.send_signal(signal.SIGINT)  # once, so that it can let go of the mouse

    @objc.python_method
    def deafen(self):
        if self.ear:
            self.ear.kill()  # it holds nothing that has to be put away
            self.ear.wait()
            self.ear.stdout.close()
            self.ear = None

    @objc.python_method
    def catch(self):
        """Many lines come at once, and each holds the ones before it."""
        try:
            while part := os.read(self.ear.stdout.fileno(), 65536):
                self.sound += part
        except BlockingIOError:
            pass
        *lines, self.sound = self.sound.split(b'\n')
        if lines:
            self.tell(heard=lines[-1].decode(errors='replace'))
        if self.ear.poll() is not None:  # why is in the terminal
            self.deafen()
            self.tell(listening=False)
            self.show_('Microphone is off')

    @objc.python_method
    def hear(self):
        """A line of the work beginning with 'task ' names the step it is at, or none yet, and one with 'ink ' is to be drawn
        over the screen. With 'idle' it waits for the user. The others go to the terminal."""
        try:
            while part := os.read(self.work.stdout.fileno(), 65536):
                self.heard += part
        except BlockingIOError:
            pass
        *lines, self.heard = self.heard.split(b'\n')
        for line in lines:
            line = line.decode(errors='replace')
            if line.startswith('task '):
                self.name.setStringValue_(line[5:])
                self.named.setToolTip_(line[5:])
                self.idle = False
                self.show_(HINT)
            elif line == 'idle':
                self.idle = True
                self.show_(self.field.placeholderAttributedString().string())
            elif line.startswith('ink '):
                self.ink = self.ink or Ink()
                self.ink.draw(json.loads(line[4:]))
            else:
                print(line, flush=True)

    def look_(self, timer):
        if self.moved and not NSEvent.pressedMouseButtons():
            self.settle()
        if self.ink:
            self.ink.watch()
        ended = self.work and self.work.poll() is not None  # before the last lines are read
        if self.work:
            self.hear()
        if self.ear:
            self.catch()
        if ended:
            self.deafen()  # nobody takes the words any more
            hint = 'Stopped' if self.stopping else {0: 'Done', 2: 'Blocked', 3: self.field.placeholderAttributedString().string()}.get(self.work.returncode, 'Not finished')
            self.work.stdout.close()
            self.work, self.stopping = None, False
            self.show_(hint)
        if self.leaving and not self.work:
            NSApplication.sharedApplication().terminate_(None)

    def leave(self):
        """Quit once the work has let go of the mouse. look_ waits for that: waiting here would hang at a second Ctrl+C."""
        self.leaving = True
        self.stop()

    def applicationShouldTerminate_(self, app):
        """The Dock and macOS quit it without `leave`."""
        if self.work:
            self.leave()
        return not self.work

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, some):
        """Its icon in the Dock was pressed: the field goes away, or comes back. The work goes on."""
        if self.panel.isVisible():
            self.close_(None)
        else:
            self.panel.makeKeyAndOrderFront_(None)
            self.panel.makeFirstResponder_(self.field)
        return False

    def another_(self, note):
        """Two fields would lie exactly on top of each other, so the newest one stays."""
        if note.object() != str(os.getpid()):
            self.leave()


def menu(bar):
    """Seen only while the settings are open, but it is what makes Command+V and the like work in the field."""
    whole, item, edit = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenu.alloc().init()
    edit.addItemWithTitle_action_keyEquivalent_('Settings…', 'settings:', ',').setTarget_(bar)
    for title, action, key in (('Cut', 'cut:', 'x'), ('Copy', 'copy:', 'c'), ('Paste', 'paste:', 'v'), ('Undo', 'undo:', 'z'),
                               ('Select All', 'selectAll:', 'a'), ('Close', 'performClose:', 'w')):
        edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
    edit.addItemWithTitle_action_keyEquivalent_('Quit', 'quit:', 'q').setTarget_(bar)
    item.setSubmenu_(edit)
    whole.addItem_(item)
    return whole


def run(command, records, missing, first=False, fixed=None):
    """Show the field until Ctrl+C. `command` is started with the goal as its last argument. `records` is the folder of the
    sessions. `missing` says what has to be set before that can start. `first` opens the settings at once. `fixed`
    is what the options of this start chose in place of the settings."""
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(0 if getattr(sys, 'frozen', False) else 1)  # in the Dock as an app only, else it would be Python's icon
    bar = Bar.alloc().init()
    app.setDelegate_(bar)
    bar.before = None  # the app the user was in
    bar.front_(None)
    NSWorkspace.sharedWorkspace().notificationCenter().addObserver_selector_name_object_(bar, 'front:', 'NSWorkspaceDidActivateApplicationNotification', None)
    app.setMainMenu_(menu(bar))
    bar.command = command
    bar.ink = None  # what the model wrote and drew over the screen
    bar.missing, bar.fixed, bar.window = missing, fixed, Window.alloc().init()
    bar.window.folder = records
    bar.window.build()
    bar.window.busy, bar.window.closed, bar.window.painted = lambda: bool(bar.work), bar.give_back, bar.paint
    bar.open()
    if first:
        bar.window.open('Choose what does the work.')
    # The timer also lets Python see Ctrl+C.
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(.05, bar, 'look:', None, True)

    signal.signal(signal.SIGINT, lambda *_: bar.leave())
    signal.signal(signal.SIGTERM, lambda *_: bar.leave())
    fields = NSDistributedNotificationCenter.defaultCenter()
    fields.addObserver_selector_name_object_suspensionBehavior_(bar, 'another:', OPENED, None, 4)  # 4: also while inactive
    fields.postNotificationName_object_userInfo_deliverImmediately_(OPENED, str(os.getpid()), None, True)
    app.run()
