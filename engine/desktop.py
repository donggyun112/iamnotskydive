"""The Mac's whole main screen, as in a screen share, with a pointer of the engine's own.

Offers what the engine uses of a Playwright page, so the engine works on either:

    async with Desktop() as page:
        status = await engine.run(page, goal, folder)

An input goes to the window that is visible at that point. The user's pointer, keyboard and front app stay theirs.
Everything on the screen is captured, and the engine sends it to the model.

The input is Cua's (github.com/trycua/cua, MIT), through the small library in native/.
Browsers ask macOS whether the real mouse button is down while it moves. So a button held inside one borrows the
user's pointer, and gives it and the front window back at the release. A click does not. The desktop, the Dock, the menu
bar and open menus take the real pointer only, so there a click borrows it too, and so do figures in a clear window."""
import asyncio
import ctypes
import itertools
import os
import threading
import time
from pathlib import Path

import cv2 as cv
import numpy as np
import objc
import CoreMedia
import Quartz
import ScreenCaptureKit as Kit
from AppKit import NSApplication, NSColor, NSEvent, NSObject, NSRunningApplication, NSScreenSaverWindowLevel, NSWindow
from Quartz import CATransaction
from playwright.async_api import Error

from .ink import TITLE, Ink
from .settings import color

LIBRARY = Path(__file__).resolve().parent.parent/'native/target/release/libcuabridge.dylib'
OURS = os.getpid(), os.getppid()
PANELS = 'com.apple.appkit.xpc.openAndSavePanelService'
BITS = dict(Shift=1, Control=2, Alt=4, Meta=8, ControlOrMeta=8)
BUTTONS = ('left', 'right', 'middle')
NAMES = dict(Enter='return', Delete='forward_delete', ArrowLeft='left', ArrowRight='right', ArrowUp='up', ArrowDown='down')
MOVE, PRESS, RELEASE, BROWSER_MOVE = range(4)
INK_S = .1  # until something drawn over the screen is in its pictures
GLIDE_S = .22  # the arrow takes this long to a new place, and a press waits for it
LETTER_S, TEXT_S = .02, .6  # between two letters, and at most for a whole text
START_S = 6  # an app the engine opened may come forward this long afterwards
CLICK_S = .03  # a button still down after this is held, not clicked
SAME_PLACE = 4  # pixels between the two presses of a double click, at most
REAL = (  # by button: what the real mouse sends for a move, a press and a release while it is held
    (Quartz.kCGEventLeftMouseDragged, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp),
    (Quartz.kCGEventRightMouseDragged, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp),
    (Quartz.kCGEventOtherMouseDragged, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp))
FLAGS = {1: Quartz.kCGEventFlagMaskShift, 2: Quartz.kCGEventFlagMaskControl, 4: Quartz.kCGEventFlagMaskAlternate, 8: Quartz.kCGEventFlagMaskCommand}


def bridge():
    if not LIBRARY.is_file():
        raise Error('Run native/build.sh once first.')
    library = ctypes.CDLL(str(LIBRARY))
    pointer, whole, bits, real, text = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_double, ctypes.c_char_p
    for name, arguments, result in (
            ('cua_open', [whole, bits], pointer), ('cua_close', [pointer], None),
            ('cua_select', [whole, bits], ctypes.c_bool), ('cua_again', [whole, bits], ctypes.c_bool),
            ('cua_front', [whole, bits], ctypes.c_bool), ('cua_front_app', [], whole), ('cua_keyboard', [whole, bits], ctypes.c_bool),
            ('cua_raise', [whole, bits], ctypes.c_bool), ('cua_wake', [whole, bits, real, real, real, real], ctypes.c_bool),
            ('cua_pointer', [pointer, whole, whole, bits, real, real], whole), ('cua_scroll', [pointer, real, real, real, real], whole),
            ('cua_clicks', [whole], None), ('cua_key', [pointer, text, ctypes.c_bool, bits], whole), ('cua_text', [pointer, text], whole)):
        function = getattr(library, name)
        function.argtypes, function.restype = arguments, result
    return library


class Output(NSObject, protocols=[objc.protocolNamed('SCStreamOutput')]):
    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
        with self.busy:
            if self.over:
                return
            try:  # an exception here would end the process
                image = CoreMedia.CMSampleBufferGetImageBuffer(sample)
                if image is None:
                    return
                Quartz.CVPixelBufferLockBaseAddress(image, 1)
                try:
                    height, row = Quartz.CVPixelBufferGetHeight(image), Quartz.CVPixelBufferGetBytesPerRow(image)
                    data = np.frombuffer(Quartz.CVPixelBufferGetBaseAddress(image).as_buffer(row*height), np.uint8)
                    self.picture = data.reshape(height, -1, 4)[:, :Quartz.CVPixelBufferGetWidth(image), :3].copy()
                finally:
                    Quartz.CVPixelBufferUnlockBaseAddress(image, 1)
                self.came.set()
            except Exception as error:
                self.error = error


def answer(call):
    done, values = threading.Event(), []

    def answered(*given):
        values.extend(given)
        done.set()
    call(answered)
    if not done.wait(8):
        raise Error('macOS did not answer. Is Screen Recording allowed?')
    return values


class Arrow:
    """Shows the user where the engine's pointer is. Clicks go through it and the model's pictures leave it out.

    An input takes a moment, too short to see. So the arrow glides after it, a line stays behind for a while and a
    press sends out a ring. macOS draws all of it by itself. Only a press waits, until the arrow is there."""
    def __init__(self, width, height):
        self.height = height  # AppKit counts from the bottom of the screen
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (width, height)), 0, 2, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setIgnoresMouseEvents_(True)
        self.window.setLevel_(NSScreenSaverWindowLevel)
        self.window.setCollectionBehavior_(1 | 16 | 256)  # on every space, in place, also over full-screen apps
        self.root = Quartz.CALayer.layer()
        self.window.contentView().setLayer_(self.root)
        self.window.contentView().setWantsLayer_(True)

        self.color = Quartz.CGColorCreateSRGB(*color(), 1)  # unlike any pointer of macOS
        self.lines = itertools.cycle([self.shape(5) for _ in range(64)])
        circle = Quartz.CGPathCreateWithEllipseInRect(((-26, -26), (52, 52)), None)
        self.rings = itertools.cycle([self.shape(4, circle) for _ in range(12)])
        tip = Quartz.CGPathCreateMutable()
        Quartz.CGPathAddLines(tip, None, ((0, 0), (21, -8), (11, -12), (7.5, -22)), 4)
        Quartz.CGPathCloseSubpath(tip)
        self.arrow = Quartz.CALayer.layer()
        self.root.addSublayer_(self.arrow)
        for fill, width in ((Quartz.CGColorCreateSRGB(1, 1, 1, 1), 8), (self.color, 3)):
            layer = self.shape(width, tip, self.arrow)
            layer.setStrokeColor_(fill)
            layer.setFillColor_(fill)
            layer.setOpacity_(1)
        self.arrow.setShadowOpacity_(.5)
        self.arrow.setShadowRadius_(4)
        self.at = None
        self.there = 0  # when it arrives
        self.window.orderFrontRegardless()

    def shape(self, width, path=None, parent=None):
        layer = Quartz.CAShapeLayer.layer()
        layer.setContentsScale_(self.window.backingScaleFactor())
        layer.setPath_(path)
        layer.setStrokeColor_(self.color)
        layer.setFillColor_(None)
        layer.setLineWidth_(width)
        layer.setLineJoin_('round')
        layer.setLineCap_('round' if parent else 'butt')  # overlapping round ends would show as dots
        layer.setOpacity_(0)
        (parent or self.root).addSublayer_(layer)
        return layer

    def animate(self, layer, key, start, end, seconds):
        change = Quartz.CABasicAnimation.animationWithKeyPath_(key)
        change.setFromValue_(start)
        change.setToValue_(end)
        change.setDuration_(seconds)
        layer.addAnimation_forKey_(change, key)

    def show(self, x, y, held=False):
        to = (x, self.height-y)
        if to == self.at:
            return
        CATransaction.begin()
        CATransaction.setDisableActions_(True)
        if self.at:
            line = next(self.lines)
            path = Quartz.CGPathCreateMutable()
            Quartz.CGPathAddLines(path, None, (self.at, to), 2)
            line.setPath_(path)
            self.animate(line, 'opacity', .75, 0, .8)
        CATransaction.commit()
        CATransaction.begin()
        seconds = 0 if not self.at else .05 if held else GLIDE_S
        CATransaction.setAnimationDuration_(seconds)
        self.arrow.setPosition_(to)  # glides there from wherever it is seen now
        CATransaction.commit()
        CATransaction.flush()
        self.at, self.there = to, time.monotonic()+seconds

    def press(self):
        ring = next(self.rings)
        CATransaction.begin()
        CATransaction.setDisableActions_(True)
        ring.setPosition_(self.at or (0, 0))
        self.animate(ring, 'opacity', 1, 0, .6)
        self.animate(ring, 'transform.scale', .2, 1, .6)
        CATransaction.commit()
        CATransaction.flush()


def is_browser(process, known={}):
    """Safari, or anything built on Chromium: Chrome, Electron apps and the like."""
    if process not in known:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(process)
        bundle = Path(app.bundleURL().path()) if app and app.bundleURL() else None
        known[process] = bool(bundle) and (app.bundleIdentifier() == 'com.apple.Safari' or any(
            any((bundle/'Contents/Frameworks').glob(place+'*Helper (Renderer).app')) for place in ('', '*.framework/Versions/*/Helpers/')))
    return known[process]


def visible(wanted):
    """The frontmost visible window that is wanted."""
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0):
        if wanted(w):
            return w['kCGWindowOwnerPID'], w['kCGWindowNumber']


def window_of(process):
    return visible(lambda w: w['kCGWindowOwnerPID'] == process and w['kCGWindowLayer'] == 0)


def front_window():
    return visible(lambda w: w['kCGWindowLayer'] == 0)


def covered(window):
    """Whether a window of another app lies over a part of it."""
    above = []
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0):
        box = w['kCGWindowBounds']
        left, top, right, bottom = box['X'], box['Y'], box['X']+box['Width'], box['Y']+box['Height']
        if w['kCGWindowNumber'] == window[1]:
            return w['kCGWindowLayer'] == 0 and any(left < r and l < right and top < b and t < bottom for l, t, r, b in above)
        if w['kCGWindowLayer'] == 0 and w['kCGWindowOwnerPID'] != window[0] and w.get('kCGWindowAlpha', 1):
            above.append((left, top, right, bottom))
    return False


def spotlight():
    return visible(lambda w: w['kCGWindowOwnerName'] in ('Spotlight', 'Siri') and w['kCGWindowBounds']['Width'] > 300)


def program(process):
    path = ctypes.create_string_buffer(4096)
    ctypes.CDLL(None).proc_pidpath(process, path, len(path))
    return Path(os.fsdecode(path.value)).name


def inside(window):
    """macOS draws its save and open panels in a process of its own and shows them in a window of the app. What is sent to
    the app only selects that window. The buttons are in a hidden window of the same size that belongs to the process."""
    every = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, 0)
    box = next((w['kCGWindowBounds'] for w in every if w['kCGWindowNumber'] == window[1]), None)
    for w in every:
        if (w['kCGWindowBounds'] == box and w['kCGWindowOwnerPID'] != window[0] and not w.get('kCGWindowIsOnscreen')
                and program(w['kCGWindowOwnerPID']) == PANELS):
            return w['kCGWindowOwnerPID'], w['kCGWindowNumber']
    return window


def is_system(window):
    """The desktop, the Dock, the menu bar and open menus lie below or above the windows of the apps. Above the menus are apps
    again, with fields that float over everything."""
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, window[1]):
        dock, menu = (Quartz.CGWindowLevelForKey(k) for k in (Quartz.kCGDockWindowLevelKey, Quartz.kCGPopUpMenuWindowLevelKey))
        return w['kCGWindowLayer'] < 0 or dock <= w['kCGWindowLayer'] <= menu
    return False


def shows(window, x, y):
    """Whether the window has drawn something at this point of the screen."""
    content, _ = answer(Kit.SCShareableContent.getShareableContentWithCompletionHandler_)
    found = next((w for w in content.windows() if w.windowID() == window[1]), None) if content else None
    if not found:
        return False
    settings, frame = Kit.SCStreamConfiguration.alloc().init(), found.frame()
    settings.setSourceRect_(((x-frame.origin.x, y-frame.origin.y), (1, 1)))
    settings.setWidth_(1)
    settings.setHeight_(1)
    settings.setShowsCursor_(False)
    only = Kit.SCContentFilter.alloc().initWithDesktopIndependentWindow_(found)
    image, _ = answer(lambda done: Kit.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(only, settings, done))
    if not image:
        return False
    pixel = Quartz.CGBitmapContextCreate(None, 1, 1, 8, 4, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextDrawImage(pixel, ((0, 0), (1, 1)), image)
    drawn = Quartz.CGImageGetDataProvider(Quartz.CGBitmapContextCreateImage(pixel))
    return bytes(Quartz.CGDataProviderCopyData(drawn))[3] > 25  # of 255, a shadow is less


class Desktop:
    def __init__(self, draw=None):
        """`draw` gets what the model draws over the screen, one item a call. Without it, it is gone when this process ends."""
        self.draw = draw
        display = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())  # its top left is (0, 0)
        self.viewport_size = dict(width=round(display.size.width), height=round(display.size.height))
        self.mouse = self.keyboard = self.context = self
        self.at = (0, 0)
        self.modifiers = 0
        self.held = None      # the window a button went down in gets the whole drag
        self.typing = None    # the window that was pressed last gets the keys
        self.switched = False  # another app came forward since, which may have taken the selection from that window
        self.unheard = False   # the same for keys, which need less than a press to get it back
        self.away = False      # the user chose another window of the same app since, and that one gets the app's keys
        self.taken = None      # the app in front whose window lost the keyboard to the field in bar.py
        self.begun = False     # something was pressed or typed in this task
        self.lifting = False   # a window is on its way to the top, which brings its app forward for that moment
        self.soon = None      # a button that went down in a browser and may still be a click, and the target it went down on
        self.borrowed = None  # the button the user's pointer holds, where it was and which window was in front
        self.pressed = None, (0, 0), 0, 1  # the last press: button, place, time and which in a row it was
        self.turn = asyncio.Lock()
        self.acted = -START_S  # when the engine last did something that can bring an app forward
        self.posted = 0        # when the engine last used the real mouse or keyboard
        self.home = None       # the app the user works in
        self.closed = threading.Event()
        self.sessions = {}    # (process, window): Cua's connection to it
        self.inner = {}       # (process, window): the one that takes its input

    async def __aenter__(self):
        NSApplication.sharedApplication().setActivationPolicy_(1)  # connects this process to the screen, without a Dock icon
        self.arrow = Arrow(**self.viewport_size)
        self.cua = bridge()
        await asyncio.to_thread(self.start)
        self.guard = threading.Thread(target=self.keep, daemon=True)
        self.guard.start()
        return self

    async def __aexit__(self, *_):
        async with self.turn:
            self.soon = None
            if self.borrowed:
                self.give_back()  # never leave the user's button down
        self.closed.set()
        await asyncio.to_thread(self.guard.join)
        self.arrow.window.close()
        CATransaction.flush()
        await asyncio.to_thread(answer, self.stream.stopCaptureWithCompletionHandler_)
        self.stream.removeStreamOutput_type_error_(self.output, 0, None)
        with self.output.busy:
            self.output.over = True  # Python may end now, no picture is being copied
        # The app keeps what `select` told it. iPhone Mirroring would take no scrolls in the next task until something is pressed in it.
        for session in self.sessions.values():
            self.cua.cua_close(session)

    def start(self):
        content, error = answer(Kit.SCShareableContent.getShareableContentWithCompletionHandler_)
        if error:
            raise Error(str(error))
        display = next(d for d in content.displays() if d.displayID() == Quartz.CGMainDisplayID())
        settings = Kit.SCStreamConfiguration.alloc().init()
        settings.setWidth_(self.viewport_size['width'])
        settings.setHeight_(self.viewport_size['height'])
        settings.setPixelFormat_(0x42475241)  # BGRA
        settings.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 30))
        settings.setShowsCursor_(False)  # it is the user's, not the engine's
        self.output = Output.alloc().init()
        self.output.picture, self.output.error, self.output.came = None, None, threading.Event()
        self.output.busy, self.output.over = threading.Lock(), False
        # The arrow, and the field in bar.py that started this process. Not what the model drew.
        ours = [w for w in content.windows() if w.owningApplication() and w.owningApplication().processID() in OURS
                and w.title() != TITLE]
        every = Kit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, ours)
        self.stream = Kit.SCStream.alloc().initWithFilter_configuration_delegate_(every, settings, None)
        added, error = self.stream.addStreamOutput_type_sampleHandlerQueue_error_(self.output, 0, None, None)
        error = error if not added else answer(self.stream.startCaptureWithCompletionHandler_)[0]
        if error:
            raise Error(str(error))
        if not self.output.came.wait(5):
            raise Error('no picture of the screen came')

    # The page

    def on(self, event, handler):
        """Downloads and file choosers exist in a browser only."""

    async def evaluate(self, script):
        raise Error('a screen has no page to ask')

    async def ink(self, item):
        self.draw = self.draw or Ink().draw
        self.draw(item)
        await asyncio.sleep(INK_S)

    async def closer_look(self):
        return await self.screenshot(quality=95)

    async def screenshot(self, path=None, quality=78, **_):
        """macOS sends a picture whenever the screen changes, so the last one is the current one."""
        if self.output.error:
            raise Error(str(self.output.error))
        data = await asyncio.to_thread(lambda: cv.imencode('.jpg', self.output.picture, [cv.IMWRITE_JPEG_QUALITY, quality])[1].tobytes())
        if path:
            Path(path).write_bytes(data)
        return data

    # Mouse and keyboard

    def input_window(self, point=None):
        """Only scope comparisons to a known, visible application window."""
        if not self.typing:
            return None
        if point is not None:
            try:
                if self.held or self.target(at=point)[0] != self.typing:
                    return None
            except Error:
                return None
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, self.typing[1]) or ():
            if (w.get('kCGWindowIsOnscreen') and w['kCGWindowLayer'] == 0
                    and (w['kCGWindowOwnerPID'], w['kCGWindowNumber']) == self.typing):
                b = w['kCGWindowBounds']
                x, y = b['X'], b['Y']
                return self.typing, tuple(max(0, int(v)) for v in (x, y, x+b['Width'], y+b['Height']))  # it may be on another monitor

    def target(self, below=0, at=None):
        """The window that gets the input, and where in it, as fractions."""
        x, y = at or self.at
        # Asked of macOS, since some apps cover the whole screen with a clear window that lets the mouse through.
        number = self.held[1] if self.held else NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_(
            (x+.5, self.viewport_size['height']-y-.5), below)
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, number) if number else ():
            if w['kCGWindowOwnerPID'] in OURS:
                return self.target(number, at)  # the model does not see it, so it means what is behind
            box = w['kCGWindowBounds']
            return ((w['kCGWindowOwnerPID'], number), min(1, max(0, (x-box['X'])/box['Width'])),
                    min(1, max(0, (y-box['Y'])/box['Height'])))
        raise Error('the window is gone' if self.held else 'there is no window at this point')

    def unnoticed(self, target):
        """A window of a browser that shows something here, a desktop pet for instance, and still lets the mouse through to the
        target. Such a clear window takes it only once its page has seen the real pointer there."""
        x, y = self.at
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0):
            box, window = w['kCGWindowBounds'], (w['kCGWindowOwnerPID'], w['kCGWindowNumber'])
            if window == target or w['kCGWindowLayer'] == 0:
                return None  # what floats comes first
            if (0 <= x-box['X'] < box['Width'] and 0 <= y-box['Y'] < box['Height'] and window[0] not in OURS and is_browser(window[0])
                    and shows(window, x, y)):
                return window

    def session(self, window):
        window = self.inner.get(window, window)
        if window not in self.sessions:
            session = self.cua.cua_open(*window)
            if not session:
                raise Error('this window takes no input in the background')
            self.sessions[window] = session
        return self.sessions[window]

    def did(self, code):
        if code:
            raise Error('the window did not take the input')

    def count(self, button):
        """Apps read from the event whether a press is the second of a double click. macOS counts only the real mouse."""
        last, (x, y), when, clicks = self.pressed
        now = time.monotonic()
        again = (last == button and now-when < NSEvent.doubleClickInterval()
                 and max(abs(self.at[0]-x), abs(self.at[1]-y)) <= SAME_PLACE)
        self.pressed = button, self.at, now, clicks+1 if again else 1
        self.away = False  # whichever way it is pressed, its window is the chosen one again

    def field(self, has):
        """The field in bar.py got the keyboard or gave it back. The app in front stays in front, so it cannot be seen from here."""
        self.taken = self.cua.cua_front_app() if has else None

    def choose(self, window):
        """For a press or a key, which has to follow: an app that was told to let go may take no scrolls until something is pressed in it."""
        if window[0] != self.taken:
            return self.cua.cua_select(*window)
        self.taken = None  # before, as it may happen again meanwhile
        return self.cua.cua_again(*window)

    def select(self, window):
        """Otherwise the first press would only select the window. An ordinary window needs an empty click besides, which
        would close a list or a menu that floats."""
        self.typing = None  # until it worked, so that no key goes to the window before
        done = self.choose(window)
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, window[1]):
            if done and w['kCGWindowLayer'] == 0 and self.inner[window] == window:
                (x, y), box = self.at, w['kCGWindowBounds']
                done = self.cua.cua_wake(*window, x, y, x-box['X'], y-box['Y'])
        if not done:
            raise Error('the window could not be selected, so it was not pressed')

    def point(self, phase, button=0, target=None):
        try:
            window, x, y = target or self.target()
        except Error:
            if phase == MOVE and not self.held:
                return  # nothing there to notice it
            raise
        if phase == MOVE and is_system(window):
            return  # only the real pointer is noticed there
        if phase == MOVE and not self.held and is_browser(window[0]):
            phase = BROWSER_MOVE
        if phase == RELEASE and not self.held:
            return  # the press did not get there
        if phase == PRESS:
            self.acted = time.monotonic()
            self.inner[window] = inside(window)
            if window != self.typing or self.switched or self.away or window[0] == self.taken:
                self.switched = self.unheard = False  # before, as it may happen again meanwhile
                self.select(window)
            self.typing = self.held = window
            self.count(button)
            self.cua.cua_clicks(self.pressed[-1])
        self.did(self.cua.cua_pointer(self.session(window), phase, button, self.modifiers, x, y))
        if phase == RELEASE:
            self.held = None

    def hand_back(self, window):
        """In front alone is not enough: until its window is the key one again, Hangul typed there falls apart into letters."""
        self.cua.cua_keyboard(*window)
        self.cua.cua_select(*window)

    def keep(self):
        """An app that opens takes the keyboard. This gives it back to the app the user works in, and leaves the new one
        on top, where the user and the model see it. The user's own click or Command key may switch apps. The field in bar.py
        does not get it back: each line drawn in a browser brings that forward, and the two would take turns."""
        self.home, user = self.cua.cua_front_app(), -1
        last = self.home
        fresh = None  # the app that came forward, until its window is on top
        while not self.closed.wait(.01):
            now = time.monotonic()
            clicked = now-min(Quartz.CGEventSourceSecondsSinceLastEventType(1, kind)
                              for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventRightMouseDown))
            if clicked > self.posted+.1:
                user = max(user, clicked)
            if now > self.posted+.1 and Quartz.CGEventSourceFlagsState(1) & Quartz.kCGEventFlagMaskCommand:
                user = now
            front = self.cua.cua_front_app()
            if front and front != last:
                last, self.switched, self.unheard = front, True, True
            typing = self.typing  # once, a press changes it meanwhile
            if user > now-1 and typing and front == typing[0] and user > self.pressed[2]:
                # ponytail: the one on top stands for the chosen one, Accessibility could tell for sure. Only after the user did
                # something, since a window that the engine's own keys opened is meant to get the next ones.
                self.away = typing != visible(lambda w: w['kCGWindowOwnerPID'] == front and (
                    w['kCGWindowLayer'] == 0 or w['kCGWindowNumber'] == typing[1]))
            if not front or self.borrowed or self.lifting or self.soon is not None:
                continue
            if user > now-1 or now > self.acted+START_S or front in OURS or self.home in OURS:
                self.home, fresh = front, None
            elif front != self.home:
                fresh = front
                window = window_of(self.home)
                if window:
                    self.hand_back(window)
                else:
                    self.home = front
            elif fresh and (window := window_of(fresh)):
                # An app takes the keyboard before its window opens, and without it the window opens behind the user's.
                fresh = None
                if front_window() != window and window_of(self.home):
                    self.lift(window)

    def lift(self, window):
        """Puts a window on top. macOS does that only while its app is in front, so it is in front for that moment."""
        self.lifting, home, end = True, window_of(self.home), time.monotonic()+.15
        try:
            self.cua.cua_keyboard(*window)
            self.cua.cua_raise(*window)
            while front_window() != window and time.monotonic() < end:
                time.sleep(.003)
            if home:
                self.hand_back(home)
        finally:
            self.lifting = False

    def post(self, kind, button):
        self.posted = self.acted = time.monotonic()
        event = Quartz.CGEventCreateMouseEvent(None, kind, self.at, button)
        Quartz.CGEventSetFlags(event, sum(flag for bit, flag in FLAGS.items() if self.modifiers & bit))
        if kind != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, self.pressed[-1])
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def borrow_over(self, window, button):
        """The same on something in a clear window. False when that does not take the mouse even so."""
        place = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        self.borrowed = button, place, None
        self.post(Quartz.kCGEventMouseMoved, 0)
        end = time.monotonic()+.25
        while self.target()[0] != window:
            if time.monotonic() > end:
                Quartz.CGWarpMouseCursorPosition(place)
                self.borrowed = None
                return False
            time.sleep(.01)
        self.typing = window
        self.count(button)
        self.post(REAL[button][PRESS], button)
        return True

    def bring(self, window):
        """Gives the keyboard to this window and waits until its app is in front. That does not put it on top."""
        self.cua.cua_front(*window)
        end = time.monotonic()+.5
        while self.cua.cua_front_app() != window[0] and time.monotonic() < end:
            time.sleep(.005)

    def borrow(self):
        """Press with the user's own pointer."""
        self.lifting = True  # before `soon` ends, or `keep` would take the browser for the app the user works in
        try:
            (button, (window, *_)), self.soon = self.soon, None
            front = self.cua.cua_front_app()
            before = window_of(front) or front_window()  # where the user works, which need not lie on top
            place = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            system = is_system(window)
            if (front != window[0] or window != before) and not system:
                self.bring(window)  # the first press on a window of an app behind would only bring it forward
                time.sleep(.05)
            before = None if system or before == window else before
            if self.target()[0] != window:  # the user's pointer presses whatever is there by now
                if before:
                    self.bring(before)
                raise Error('another window came to this place, so it was not pressed')
            self.borrowed, self.typing = (button, place, before), None if system else window
        finally:
            self.lifting = False
        self.post(Quartz.kCGEventMouseMoved, 0)
        self.count(button)
        self.post(REAL[button][PRESS], button)

    def give_back(self):
        button, place, before = self.borrowed
        self.post(REAL[button][RELEASE], button)
        time.sleep(.03)  # the release has to arrive where the drag ended
        Quartz.CGWarpMouseCursorPosition(place)
        if before:
            self.bring(before)
        self.borrowed = None  # not before, or `keep` would put the browser on top again

    async def hold(self):
        soon = self.soon
        await asyncio.sleep(CLICK_S)
        async with self.turn:
            if soon and self.soon is soon:  # and not the next click already, which has a timer of its own
                try:
                    await asyncio.to_thread(self.borrow)
                except Error:
                    self.soon = soon  # nobody hears of it here, but the next move does, and a release still clicks the window

    def go(self, to):
        if self.soon is not None:
            self.borrow()
        self.at = to
        if self.borrowed:
            self.post(REAL[self.borrowed[0]][MOVE], self.borrowed[0])
        else:
            self.point(MOVE)

    def press_button(self, button):
        self.begun = True
        target = self.target()
        window = target[0]
        clear = self.unnoticed(window)
        if clear and self.borrow_over(clear, button):
            return
        if not is_system(window) and covered(window):
            self.lift(window)  # as a person's press does, or the rest of it could not be reached
            self.switched = True
            target = self.target()
            if target[0] != window:
                raise Error('another window came to this place, so it was not pressed')
        if is_system(window):
            self.soon = button, target
            self.borrow()
        elif is_browser(window[0]):
            self.soon = button, target
        else:
            self.point(PRESS, button, target)  # the one that was looked at, not what is there by now

    def lift_button(self, button):
        if self.borrowed:
            self.give_back()
        else:
            if self.soon is not None:
                (_, target), self.soon = self.soon, None
                self.point(PRESS, button, target)
            self.point(RELEASE, button)

    async def move(self, x, y):
        async with self.turn:
            await asyncio.to_thread(self.go, (x, y))
        self.arrow.show(x, y, self.held or self.borrowed)

    async def arrive(self):
        """Until the arrow is there, so that the user sees it happen in order."""
        await asyncio.sleep(self.arrow.there-time.monotonic())

    async def down(self, key=None, button=None):
        if button:
            await self.arrive()
            async with self.turn:
                await asyncio.to_thread(self.press_button, BUTTONS.index(button))
            self.arrow.press()
            if self.soon is not None:
                self.holding = asyncio.create_task(self.hold())
        else:
            self.modifiers |= BITS.get(key, 0)
            if key not in BITS:
                await self.key(key, True)

    async def up(self, key=None, button=None):
        if button:
            async with self.turn:
                await asyncio.to_thread(self.lift_button, BUTTONS.index(button))
        else:
            self.modifiers &= ~BITS.get(key, 0)
            if key not in BITS:
                await self.key(key, False)

    def search(self):
        """Command+Space is macOS's own, no window takes it. What is typed next goes to Spotlight."""
        self.begun = True
        self.posted = self.acted = time.monotonic()
        command = Quartz.kCGEventFlagMaskCommand
        for code, down, flags in ((55, True, command), (49, True, command), (49, False, command), (55, False, 0)):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            time.sleep(.02)
        self.typing = None

    async def keys(self):
        if self.typing and not visible(lambda w: w['kCGWindowNumber'] == self.typing[1]):
            self.typing = None  # closed, and the keys must not reach another window
        if not self.begun and not self.typing and (window := front_window()) and window[0] == self.cua.cua_front_app() and window[0] not in OURS:
            self.typing = window  # the first keys of a task go where the user's own would, when that is what lies on top
        self.begun = True
        await self.listen()
        end = time.monotonic()+1
        while not self.typing and not (window := spotlight()) and time.monotonic() < end:
            await asyncio.sleep(.02)  # it takes a moment to open, from the keyboard, the menu bar or the Dock
        self.typing = self.typing or window
        if not self.typing:
            raise Error('click a window before typing')
        return self.session(self.typing)

    async def listen(self):
        """Selects the window again for the keys, without the empty click of a press, which could end a selection of text."""
        if self.typing and (self.typing[0] == self.taken or self.unheard and self.cua.cua_front_app() != self.typing[0]) and not is_system(self.typing):
            self.unheard = False  # before, as it may happen again meanwhile
            if not await asyncio.to_thread(self.choose, self.typing):
                self.unheard = True
                raise Error('the window could not be selected, so nothing was typed')

    def stay(self):
        """Keys go to an app, and it gives them to the window the user chose in it. Selecting the other one for them would
        take the user's own keys there too, so that is left to a press."""
        if self.away and self.typing and self.cua.cua_front_app() == self.typing[0]:
            raise Error('the user is in another window of this app, which would get the keys')

    async def key(self, name, down, modifiers=0):
        self.acted = time.monotonic()
        session = await self.keys()
        if down:  # one that is down can always go up
            self.stay()
        self.did(self.cua.cua_key(session, NAMES.get(name, name).lower().encode(), down, self.modifiers | modifiers))

    async def press(self, key):
        *modifiers, key = key.split('+') if len(key) > 1 else [key]
        modifiers = sum(BITS[m] for m in modifiers)
        if key == 'Space' and self.modifiers | modifiers == BITS['Meta']:
            return await asyncio.to_thread(self.search)
        await self.key(key, True, modifiers)
        await self.key(key, False, modifiers)

    async def type(self, text):
        session, start = await self.keys(), time.monotonic()
        for i, letter in enumerate(text, 1):  # one key each, an app without a text field reads only the first of several
            await self.listen()  # the user may go to another app in the middle of it
            self.stay()
            self.did(self.cua.cua_text(session, letter.encode()))
            await asyncio.sleep(start+i*min(LETTER_S, TEXT_S/len(text))-time.monotonic())  # the user sees it being typed

    insert_text = type

    async def wheel(self, dx, dy):
        target = window, x, y = self.target()  # once, both have to reach the same window
        self.inner[window] = inside(window)
        # ponytail: after the user was in another app, iPhone Mirroring takes no scrolls until something is pressed on its screen. Selecting
        # it, a click outside or on its top edge and a trackpad's phases did not help (2027-01-02), and a press there may do something.
        self.point(MOVE, target=target)  # a window can forget where the pointer is when another app comes forward, and then does not scroll
        self.did(self.cua.cua_scroll(self.session(window), x, y, dy, dx))
