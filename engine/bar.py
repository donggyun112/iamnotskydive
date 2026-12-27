"""A small field that floats over the screen. Enter starts the goal in a process of its own, the button stops it.
What is entered meanwhile goes to the work under way."""
import os
import signal
import subprocess

import objc
from AppKit import (NSApplication, NSButton, NSColor, NSFont, NSImage, NSMenu, NSMenuItem, NSPanel, NSScreen, NSFloatingWindowLevel,
                    NSTextField, NSTimer, NSView, NSVisualEffectView)
from Foundation import NSDistributedNotificationCenter, NSObject

WIDTH, HEIGHT = 320, 36
HINT = 'Control computer'
OPENED = 'iamnotskydive.bar.opened'


class Panel(NSPanel):
    def canBecomeKeyWindow(self):
        return True  # a window without a title bar takes no typing otherwise


def background():
    """Liquid Glass where macOS has it, the older blur before that."""
    frame = ((0, 0), (WIDTH, HEIGHT))
    try:
        glass = objc.lookUpClass('NSGlassEffectView').alloc().initWithFrame_(frame)
        glass.setCornerRadius_(HEIGHT/2)
        return glass
    except objc.nosuchclass_error:
        blur = NSVisualEffectView.alloc().initWithFrame_(frame)
        blur.setMaterial_(13)  # HUD window
        blur.setState_(1)      # also while another app is active
        blur.setWantsLayer_(True)
        blur.layer().setCornerRadius_(HEIGHT/2)
        blur.layer().setMasksToBounds_(True)
        return blur


def symbol(name):
    return NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)


class Bar(NSObject):
    def open(self):
        self.work = None
        self.stopping = self.leaving = False
        area = NSScreen.screens()[0].visibleFrame()  # the screen the engine works on
        self.panel = Panel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((area.origin.x+(area.size.width-WIDTH)/2, area.origin.y+area.size.height-HEIGHT-56), (WIDTH, HEIGHT)),
            128, 2, False)  # takes typing without making this the active app
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setCollectionBehavior_(1 | 16 | 256)  # on every space, in place, also over full-screen apps
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setMovableByWindowBackground_(True)

        self.field = NSTextField.alloc().initWithFrame_(((16, 8), (WIDTH-60, 20)))
        self.field.setBordered_(False)
        self.field.setDrawsBackground_(False)
        self.field.setFocusRingType_(1)
        self.field.setFont_(NSFont.systemFontOfSize_weight_(14, .3))
        self.field.cell().setScrollable_(True)
        self.field.cell().setSendsActionOnEndEditing_(False)  # Enter only
        self.field.setTarget_(self)
        self.field.setAction_('start:')
        self.button = NSButton.alloc().initWithFrame_(((WIDTH-38, 6), (24, 24)))
        self.button.setBordered_(False)
        self.button.setTarget_(self)
        self.button.setAction_('press:')

        content = NSView.alloc().initWithFrame_(((0, 0), (WIDTH, HEIGHT)))
        content.addSubview_(self.field)
        content.addSubview_(self.button)
        back = background()
        back.setContentView_(content) if hasattr(back, 'setContentView_') else back.addSubview_(content)
        self.panel.setContentView_(back)
        self.show_(HINT)
        self.panel.orderFrontRegardless()

    def show_(self, hint):
        working = bool(self.work)
        self.field.setPlaceholderString_(hint)
        self.button.setImage_(symbol('stop.fill' if working else 'mic'))
        self.button.setToolTip_('Stop' if working else 'Dictate')

    def start_(self, sender):
        words = ' '.join(self.field.stringValue().split())
        if not words or self.stopping:
            return  # while it stops, the words stay in the field
        if not self.tell(words):
            self.work = subprocess.Popen([*self.command, '--', words], start_new_session=True,  # Ctrl+C reaches it through stop
                                         stdin=subprocess.PIPE, text=True, encoding='utf-8')
        self.field.setStringValue_('')
        self.show_(words)
        self.panel.orderOut_(None)  # gives the keyboard back
        self.panel.orderFrontRegardless()

    @objc.python_method
    def tell(self, words):
        """Whether the work under way took them."""
        if not self.work or self.work.poll() is not None:
            return False
        try:
            self.work.stdin.write(words+'\n')
            self.work.stdin.flush()
            return True
        except BrokenPipeError:
            return False

    def press_(self, sender):
        if self.work:
            self.stop()
        else:
            self.panel.makeKeyWindow()
            self.panel.makeFirstResponder_(self.field)
            NSApplication.sharedApplication().sendAction_to_from_('startDictation:', None, self)

    def stop(self):
        if self.work and not self.stopping:
            self.stopping = True
            self.work.send_signal(signal.SIGINT)  # once, so that it can let go of the mouse

    def look_(self, timer):
        if self.work and self.work.poll() is not None:
            hint = 'Stopped' if self.stopping else {0: 'Done', 2: 'Blocked'}.get(self.work.returncode, 'Not finished')
            self.work, self.stopping = None, False
            self.show_(hint)
        if self.leaving and not self.work:
            NSApplication.sharedApplication().terminate_(None)

    def leave(self):
        """Quit once the work has let go of the mouse. look_ waits for that: waiting here would hang at a second Ctrl+C."""
        self.leaving = True
        self.stop()

    def another_(self, note):
        """Two fields would lie exactly on top of each other, so the newest one stays."""
        if note.object() != str(os.getpid()):
            self.leave()


def menu():
    """Never seen, but it is what makes Command+V and the like work in the field."""
    bar, item, edit = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenu.alloc().init()
    for title, action, key in (('Cut', 'cut:', 'x'), ('Copy', 'copy:', 'c'), ('Paste', 'paste:', 'v'), ('Undo', 'undo:', 'z'),
                               ('Select All', 'selectAll:', 'a'), ('Quit', 'terminate:', 'q')):
        edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
    item.setSubmenu_(edit)
    bar.addItem_(item)
    return bar


def run(command):
    """Show the field until Ctrl+C. `command` is started with the goal as its last argument."""
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # no Dock icon
    app.setMainMenu_(menu())
    bar = Bar.alloc().init()
    bar.command = command
    bar.open()
    # The timer also lets Python see Ctrl+C.
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(.2, bar, 'look:', None, True)

    signal.signal(signal.SIGINT, lambda *_: bar.leave())
    signal.signal(signal.SIGTERM, lambda *_: bar.leave())
    fields = NSDistributedNotificationCenter.defaultCenter()
    fields.addObserver_selector_name_object_suspensionBehavior_(bar, 'another:', OPENED, None, 4)  # 4: also while inactive
    fields.postNotificationName_object_userInfo_deliverImmediately_(OPENED, str(os.getpid()), None, True)
    app.run()
