"""The Mac's whole main screen, as in a screen share, with a pointer of the engine's own.

Offers what the engine uses of a Playwright page, so the engine works on either:

    async with Desktop() as page:
        status = await engine.run(page, goal, folder)

An input goes to the window that is visible at that point. The user's pointer, keyboard and front app stay theirs.
Everything on the screen is captured, and the engine sends it to the model.

The input is Cua's (github.com/trycua/cua, MIT), through the small library in native/.
Browsers ask macOS whether the real mouse button is down while it moves. So a button held inside one borrows the
user's pointer, and gives it and the front window back at the release. A click does not. The desktop, the Dock, the menu
bar and open menus take the real pointer only, so there a click borrows it too."""
import asyncio
import ctypes
import threading
import time
from pathlib import Path

import cv2 as cv
import numpy as np
import objc
import CoreMedia
import Quartz
import ScreenCaptureKit as Kit
from AppKit import (NSApplication, NSBezierPath, NSColor, NSImage, NSImageView, NSObject, NSRunningApplication, NSScreenSaverWindowLevel,
                    NSWindow, NSWorkspace)
from Quartz import CATransaction
from playwright.async_api import Error

LIBRARY = Path(__file__).resolve().parent.parent/'native/target/release/libcuabridge.dylib'
BITS = dict(Shift=1, Control=2, Alt=4, Meta=8, ControlOrMeta=8)
BUTTONS = ('left', 'right', 'middle')
NAMES = dict(Enter='return', ArrowLeft='left', ArrowRight='right', ArrowUp='up', ArrowDown='down')
MOVE, PRESS, RELEASE = range(3)
CLICK_S = .03  # a button still down after this is held, not clicked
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
            ('cua_select', [whole, bits], ctypes.c_bool), ('cua_rest', [whole, bits], ctypes.c_bool),
            ('cua_front', [whole, bits], ctypes.c_bool),
            ('cua_pointer', [pointer, whole, whole, bits, real, real], whole), ('cua_scroll', [pointer, real, real, real], whole),
            ('cua_key', [pointer, text, ctypes.c_bool, bits], whole), ('cua_text', [pointer, text], whole)):
        function = getattr(library, name)
        function.argtypes, function.restype = arguments, result
    return library


class Output(NSObject, protocols=[objc.protocolNamed('SCStreamOutput')]):
    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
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
    """Shows the user where the engine's pointer is. Clicks go through it and the model's pictures leave it out."""
    def __init__(self, height):
        self.height = height  # AppKit counts from the bottom of the screen
        image = NSImage.alloc().initWithSize_((26, 34))
        image.lockFocus()
        shape = NSBezierPath.bezierPath()
        shape.moveToPoint_((2, 32))
        for corner in ((2, 7), (8.5, 13), (13, 3), (17.5, 5), (13, 14.5), (22, 14.5)):
            shape.lineToPoint_(corner)
        shape.closePath()
        shape.setLineWidth_(3)
        NSColor.whiteColor().set()
        shape.stroke()
        NSColor.systemOrangeColor().set()
        shape.fill()
        image.unlockFocus()
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (26, 34)), 0, 2, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setIgnoresMouseEvents_(True)
        self.window.setLevel_(NSScreenSaverWindowLevel)
        self.window.setCollectionBehavior_(1 | 16 | 256)  # on every space, in place, also over full-screen apps
        self.window.setContentView_(NSImageView.imageViewWithImage_(image))
        self.show(0, 0)

    def show(self, x, y):
        self.window.setFrameOrigin_((x-2, self.height-y-32))  # the tip is at (2, 32)
        self.window.orderFrontRegardless()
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


def front_window():
    return visible(lambda w: w['kCGWindowLayer'] == 0)


def spotlight():
    return visible(lambda w: w['kCGWindowOwnerName'] in ('Spotlight', 'Siri') and w['kCGWindowBounds']['Width'] > 300)


def is_system(window):
    """The desktop, the Dock, the menu bar and open menus lie below or above the windows of the apps."""
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, window[1]):
        return not 0 <= w['kCGWindowLayer'] < Quartz.CGWindowLevelForKey(Quartz.kCGDockWindowLevelKey)
    return False


class Desktop:
    def __init__(self):
        display = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())  # its top left is (0, 0)
        self.viewport_size = dict(width=round(display.size.width), height=round(display.size.height))
        self.mouse = self.keyboard = self.context = self
        self.at = (0, 0)
        self.modifiers = 0
        self.held = None      # the window a button went down in gets the whole drag
        self.typing = None    # the window that was pressed last gets the keys
        self.soon = None      # a button that went down in a browser and may still be a click
        self.borrowed = None  # the button the user's pointer holds, where it was and which window was in front
        self.turn = asyncio.Lock()
        self.sessions = {}    # (process, window): Cua's connection to it

    async def __aenter__(self):
        NSApplication.sharedApplication().setActivationPolicy_(1)  # connects this process to the screen, without a Dock icon
        self.arrow = Arrow(self.viewport_size['height'])
        self.cua = bridge()
        await asyncio.to_thread(self.start)
        return self

    async def __aexit__(self, *_):
        async with self.turn:
            self.soon = None
            if self.borrowed:
                self.give_back()  # never leave the user's button down
        self.arrow.window.close()
        CATransaction.flush()
        await asyncio.to_thread(answer, self.stream.stopCaptureWithCompletionHandler_)
        front = NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
        if self.typing and self.typing[0] != front:
            self.cua.cua_rest(*self.typing)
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
        arrow = [w for w in content.windows() if w.windowID() == self.arrow.window.windowNumber()]
        every = Kit.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, arrow)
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

    async def new_cdp_session(self, page):
        raise Error('the screen has no closer view')

    async def screenshot(self, path=None, quality=78, **_):
        """macOS sends a picture whenever the screen changes, so the last one is the current one."""
        if self.output.error:
            raise Error(str(self.output.error))
        data = await asyncio.to_thread(lambda: cv.imencode('.jpg', self.output.picture, [cv.IMWRITE_JPEG_QUALITY, quality])[1].tobytes())
        if path:
            Path(path).write_bytes(data)
        return data

    # Mouse and keyboard

    def target(self):
        """The window that gets the input, and where in it, as fractions."""
        x, y = self.at
        # Asked of macOS, since some apps cover the whole screen with a clear window that lets the mouse through.
        number = self.held[1] if self.held else NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_(
            (x+.5, self.viewport_size['height']-y-.5), 0)
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, number) if number else ():
            box = w['kCGWindowBounds']
            return ((w['kCGWindowOwnerPID'], number), min(1, max(0, (x-box['X'])/box['Width'])),
                    min(1, max(0, (y-box['Y'])/box['Height'])))
        raise Error('the window is gone' if self.held else 'there is no window at this point')

    def session(self, window):
        if window not in self.sessions:
            session = self.cua.cua_open(*window)
            if not session:
                raise Error('this window takes no input in the background')
            self.sessions[window] = session
        return self.sessions[window]

    def did(self, code):
        if code:
            raise Error('the window did not take the input')

    def point(self, phase, button=0):
        try:
            window, x, y = self.target()
        except Error:
            if phase == MOVE and not self.held:
                return  # nothing there to notice it
            raise
        if phase == MOVE and is_system(window):
            return  # only the real pointer is noticed there
        if phase == PRESS:
            if window != self.typing:
                self.cua.cua_select(*window)  # otherwise the first press would only select the window
            self.typing = self.held = window
        self.did(self.cua.cua_pointer(self.session(window), phase, button, self.modifiers, x, y))
        if phase == RELEASE:
            self.held = None

    def post(self, kind, button):
        event = Quartz.CGEventCreateMouseEvent(None, kind, self.at, button)
        Quartz.CGEventSetFlags(event, sum(flag for bit, flag in FLAGS.items() if self.modifiers & bit))
        if kind != Quartz.kCGEventMouseMoved:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def borrow(self):
        """Press with the user's own pointer."""
        button, self.soon = self.soon, None
        window, before = self.target()[0], front_window()
        place = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        system = is_system(window)
        if window != before and not system:
            self.cua.cua_front(*window)  # the first press on a window behind would only bring it forward
            end = time.monotonic()+.5
            while front_window() != window and time.monotonic() < end:
                time.sleep(.01)
            time.sleep(.05)
        self.borrowed, self.typing = (button, place, None if system or before == window else before), None if system else window
        self.post(Quartz.kCGEventMouseMoved, 0)
        self.post(REAL[button][PRESS], button)

    def give_back(self):
        (button, place, before), self.borrowed = self.borrowed, None
        self.post(REAL[button][RELEASE], button)
        time.sleep(.03)  # the release has to arrive where the drag ended
        Quartz.CGWarpMouseCursorPosition(place)
        if before:
            self.cua.cua_front(*before)

    async def hold(self):
        await asyncio.sleep(CLICK_S)
        async with self.turn:
            if self.soon is not None:
                await asyncio.to_thread(self.borrow)

    def go(self, to):
        if self.soon is not None:
            self.borrow()
        self.at = to
        if self.borrowed:
            self.post(REAL[self.borrowed[0]][MOVE], self.borrowed[0])
        else:
            self.point(MOVE)

    def press_button(self, button):
        window = self.target()[0]
        if is_system(window):
            self.soon = button
            self.borrow()
        elif is_browser(window[0]):
            self.soon = button
        else:
            self.point(PRESS, button)

    def lift_button(self, button):
        if self.borrowed:
            self.give_back()
        else:
            if self.soon is not None:
                self.soon = None
                self.point(PRESS, button)
            self.point(RELEASE, button)

    async def move(self, x, y):
        async with self.turn:
            await asyncio.to_thread(self.go, (x, y))
        self.arrow.show(x, y)

    async def down(self, key=None, button=None):
        if button:
            async with self.turn:
                await asyncio.to_thread(self.press_button, BUTTONS.index(button))
            if self.soon is not None:
                self.holding = asyncio.create_task(self.hold())
        else:
            self.modifiers |= BITS.get(key, 0)
            if key not in BITS:
                self.key(key, True)

    async def up(self, key=None, button=None):
        if button:
            async with self.turn:
                await asyncio.to_thread(self.lift_button, BUTTONS.index(button))
        else:
            self.modifiers &= ~BITS.get(key, 0)
            if key not in BITS:
                self.key(key, False)

    def search(self):
        """Command+Space is macOS's own, no window takes it. What is typed next goes to Spotlight."""
        command = Quartz.kCGEventFlagMaskCommand
        for code, down, flags in ((55, True, command), (49, True, command), (49, False, command), (55, False, 0)):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            time.sleep(.02)
        end = time.monotonic()+1
        while not (window := spotlight()) and time.monotonic() < end:
            time.sleep(.02)
        self.typing = window

    def keys(self):
        if self.typing and not visible(lambda w: w['kCGWindowNumber'] == self.typing[1]):
            self.typing = None  # closed, and the keys must not reach another window
        if not self.typing:
            raise Error('click a window before typing')
        return self.session(self.typing)

    def key(self, name, down, modifiers=0):
        self.did(self.cua.cua_key(self.keys(), NAMES.get(name, name).lower().encode(), down, self.modifiers | modifiers))

    async def press(self, key):
        *modifiers, key = key.split('+')
        modifiers = sum(BITS[m] for m in modifiers)
        if key == 'Space' and self.modifiers | modifiers == BITS['Meta']:
            return await asyncio.to_thread(self.search)
        self.key(key, True, modifiers)
        self.key(key, False, modifiers)

    async def type(self, text):
        self.did(self.cua.cua_text(self.keys(), text.encode()))

    insert_text = type

    async def wheel(self, dx, dy):
        window, x, y = self.target()
        self.did(self.cua.cua_scroll(self.session(window), x, y, dy))
