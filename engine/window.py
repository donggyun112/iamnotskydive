"""The settings window. What is chosen there is saved at once and counts from the next request on."""
import asyncio
import ctypes
import threading

import objc
import Quartz
from AppKit import (NSAlert, NSBezierPath, NSBox, NSButton, NSColor, NSFloatingWindowLevel, NSFont, NSGridView, NSImage, NSPanel, NSPopUpButton,
                    NSScrollView, NSSecureTextField, NSStackView, NSTabViewController, NSTabViewItem, NSTextField, NSTimer, NSView,
                    NSViewController, NSWorkspace)
from Foundation import NSURL, NSFileManager, NSObject
from PyObjCTools import AppHelper

from . import agents, login, notes, settings, terra

WIDTH, EDGE, PAD = 480, 20, 14  # of the window, around the cards and inside them
INNER = WIDTH-2*EDGE-2*PAD
WIDE = 270  # of the menus
MODES = (('api', 'API key', 'You pay for each request'), ('plan', 'ChatGPT plan', 'Uses your subscription'),
         ('agent', 'Agent', 'Works step by step, too slow for games'))
PANE = 'x-apple.systempreferences:com.apple.preference.security?Privacy_'
RIGHTS = (('Screen Recording', 'ScreenCapture'), ('Accessibility', 'Accessibility'), ('Microphone', 'Microphone'))
OWN = 'Its own default'
TALL = 320  # as high as the notes get before they scroll


def trusted(ask=False):
    """Whether this may use the mouse and keyboard. Asking puts it on the list in System Settings."""
    check = ctypes.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices').AXIsProcessTrustedWithOptions
    check.restype, check.argtypes = ctypes.c_bool, [ctypes.c_void_p]
    options = objc.lookUpClass('NSDictionary').dictionaryWithDictionary_({'AXTrustedCheckOptionPrompt': ask})
    return check(objc.pyobjc_id(options))


def forbidden():
    """Whether macOS keeps the screen, or the mouse and keyboard, from this."""
    return not (Quartz.CGPreflightScreenCaptureAccess() and trusted())


def listening():
    """True, False, or None while macOS has not asked the user yet."""
    objc.loadBundle('AVFoundation', {}, '/System/Library/Frameworks/AVFoundation.framework')
    return {0: None, 3: True}.get(objc.lookUpClass('AVCaptureDevice').authorizationStatusForMediaType_('soun'), False)


def size(count):
    for unit in ('bytes', 'KB', 'MB'):
        if count < 1000:
            return f'{count:.0f} {unit}'
        count /= 1000
    return f'{count:.1f} GB'


def sessions(found):
    return f'{len(found)} session'+'s'*(len(found) != 1)


def label(text='', grey=False):
    made = NSTextField.labelWithString_(text)
    if grey:
        made = NSTextField.wrappingLabelWithString_(text)
        made.setSelectable_(False)
        made.setTextColor_(NSColor.secondaryLabelColor())
        made.setFont_(NSFont.systemFontOfSize_(11))
    return made


def wide(view, width):
    view.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
    return view


def pin(view, to, x, y):
    """Keeps the view inside the other one, this far from its edges."""
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    for ours, theirs, gap in ((view.leadingAnchor(), to.leadingAnchor(), x), (view.topAnchor(), to.topAnchor(), y),
                              (to.trailingAnchor(), view.trailingAnchor(), x), (to.bottomAnchor(), view.bottomAnchor(), y)):
        ours.constraintEqualToAnchor_constant_(theirs, gap).setActive_(True)


def line(first, *last, width=INNER):
    """The first at the left, the others at the right."""
    made = NSStackView.alloc().init()
    made.setAlignment_(12)  # one line of text
    made.addView_inGravity_(first, 1)
    for view in last:
        made.addView_inGravity_(view, 3)
    return wide(made, width)


def column(views, gap):
    made = NSStackView.stackViewWithViews_(list(views))
    made.setOrientation_(1)
    made.setAlignment_(5)  # at the left
    made.setSpacing_(gap)
    return made


def card(views, gap=12):
    box, inside = NSBox.alloc().init(), NSView.alloc().init()
    box.setBoxType_(4)  # drawn as told here
    box.setTitlePosition_(0)
    box.setCornerRadius_(10)
    box.setFillColor_(NSColor.quaternaryLabelColor().colorWithAlphaComponent_(.05))
    box.setBorderColor_(NSColor.separatorColor())
    box.setContentViewMargins_((0, 0))
    box.setContentView_(inside)
    pin(inside, box, 0, 0)
    stack = column(views, gap)
    inside.addSubview_(stack)
    pin(stack, inside, PAD, 12)
    return box


def rows(*lines):
    """A card with a thin line between them."""
    found = []
    for one in lines:
        if found:
            rule = NSBox.alloc().init()
            rule.setBoxType_(2)
            found.append(wide(rule, INNER))
        found.append(one)
    return card(found, 10)


def dot(color, chosen):
    """A round of this colour, with a white one in it when it is chosen, as macOS shows its accent colours."""
    def draw(rect):
        for fill, edge in ((NSColor.colorWithSRGBRed_green_blue_alpha_(*color, 1), 2), *([(NSColor.whiteColor(), 8)] if chosen else [])):
            fill.set()
            NSBezierPath.bezierPathWithOvalInRect_(((edge, edge), (22-2*edge, 22-2*edge))).fill()
        return True
    return NSImage.imageWithSize_flipped_drawingHandler_((22, 22), False, draw)


class Top(NSView):
    """Begins at the top when it scrolls."""
    def isFlipped(self):
        return True


class Tabs(NSTabViewController):
    def tabView_didSelectTabViewItem_(self, tabs, item):
        objc.super(Tabs, self).tabView_didSelectTabViewItem_(tabs, item)
        self.fit()


class Window(NSObject):
    def build(self):
        # With a title and a close button. It takes typing without making this the active app, and lies above the others:
        # macOS lets an app come to the front by itself only sometimes, and the window then opened behind them.
        self.window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (460, 300)), 1 | 2 | 128, 2, False)
        self.window.setHidesOnDeactivate_(False)
        self.window.setDelegate_(self)
        self.window.setTitle_('Settings')
        self.window.setReleasedWhenClosed_(False)
        self.window.setCollectionBehavior_(2)  # comes to the space the user is on
        self.model, self.agent, self.its, self.plans = (self.menu('change:') for _ in range(4))
        self.model.addItemsWithTitles_([title for title, _ in settings.MODELS.values()])
        self.agent.addItemsWithTitles_(list(settings.AGENTS.values()))
        self.key = NSSecureTextField.alloc().init()
        self.key.setTarget_(self)
        self.key.setAction_('store:')
        self.key.cell().setSendsActionOnEndEditing_(False)
        self.key.setAccessibilityLabel_('API key')
        self.key.setDelegate_(self)
        wide(self.key, WIDE-80)
        self.set = self.button('Save', 'store:')
        self.state, self.who, self.kept, self.moved = label('', True), label(), label(), label('', True)
        wide(self.state, INNER+2*PAD)
        self.who.cell().setLineBreakMode_(4)  # an ellipsis at the end
        self.who.widthAnchor().constraintLessThanOrEqualToConstant_(WIDE-80).setActive_(True)
        self.sign = self.button('Sign In…', 'sign:')
        self.clear = self.button('Move to Trash…', 'clear:')
        self.list = NSScrollView.alloc().init()
        self.list.setDrawsBackground_(False)
        self.list.setHasVerticalScroller_(True)
        self.list.setAutohidesScrollers_(True)
        wide(self.list, WIDTH-2*EDGE)
        self.high = self.list.heightAnchor().constraintEqualToConstant_(0)
        self.high.setActive_(True)
        self.about, self.wipe, self.lines = wide(label('', True), WIDTH-2*EDGE-110), self.button('Delete All…', 'wipe:'), []
        self.rights = [(label(), self.button('Allow…', 'allow:')) for _ in RIGHTS]
        for i, (_, button) in enumerate(self.rights):
            button.setTag_(i)

        self.dots = []
        for i, (name, color) in enumerate(settings.COLORS.items()):
            one = NSButton.radioButtonWithTitle_target_action_('', self, 'paint:')  # one of several, also to VoiceOver and the keyboard
            one.setImage_(dot(color, False))
            one.setAlternateImage_(dot(color, True))
            one.setImagePosition_(1)  # only the picture
            one.setToolTip_(name.title())
            one.setAccessibilityLabel_(name.title())
            one.setTag_(i)
            self.dots.append(one)
        colors = line(label('Color'), *self.dots)
        colors.setAlignment_(10)  # in the middle, a round has no line of text

        parts = dict(api=[('Model', self.model), ('Key', self.row(self.key, self.set))], plan=[('Model', self.plans), ('Account', self.row(self.who, self.sign))],
                     agent=[('Program', self.agent), ('Model', self.its)])
        self.uses, self.more, self.cards = [], [], []
        for i, (mode, name, about) in enumerate(MODES):
            use = NSButton.radioButtonWithTitle_target_action_(name, self, 'change:')
            use.setFont_(NSFont.systemFontOfSize_weight_(13, .3))
            use.setTag_(i)
            grid = NSGridView.gridViewWithViews_([[label(title), view] for title, view in parts[mode]])
            grid.setRowSpacing_(8)
            grid.setRowAlignment_(2)  # on the line of the first text
            grid.columnAtIndex_(0).setWidth_(72)
            grid.columnAtIndex_(0).setLeadingPadding_(20)  # below the name, not below its button
            self.uses.append(use)
            self.more.append(grid)
            self.cards.append(card([line(use, label(about, True)), grid]))
        self.tabs = Tabs.alloc().init()
        self.tabs.fit = self.fit
        self.tabs.setTabStyle_(2)  # with icons in the title bar, as in the settings of other apps
        self.tabs.setTransitionOptions_(0)
        self.panes = []
        for name, icon, views in (
                ('Model', 'cpu', [*self.cards, self.state]),
                ('Permissions', 'lock.shield', [rows(*(line(label(name), *found) for (name, _), found in zip(RIGHTS, self.rights)))]),
                ('Memory', 'book.closed', [self.list, line(self.about, self.wipe, width=WIDTH-2*EDGE)]),
                ('Records', 'folder', [rows(line(self.kept, self.button('Show', 'show:'), self.clear)), self.moved]),
                ('Appearance', 'paintpalette', [rows(colors), label('The field changes at once, the AI’s mouse from the next task on.', True)])):
            root, stack = NSView.alloc().init(), column(views, 10)
            root.addSubview_(stack)
            pin(stack, root, EDGE, EDGE)
            holder = NSViewController.alloc().init()
            holder.setView_(root)
            holder.setTitle_(name)
            item = NSTabViewItem.tabViewItemWithViewController_(holder)
            item.setLabel_(name)
            item.setImage_(NSImage.imageWithSystemSymbolName_accessibilityDescription_(icon, name))
            self.panes.append(root)
            self.tabs.addTabViewItem_(item)
        self.window.setContentViewController_(self.tabs)
        self.window.setToolbarStyle_(2)
        self.names = {}  # agent or 'plan': the models it has, once it was asked
        self.found, self.signing, self.checking, self.busy = [], False, False, lambda: False
        self.painted = lambda: None
        self.fill('')
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1, self, 'look:', None, True)

    @objc.python_method
    def menu(self, action):
        made = NSPopUpButton.alloc().init()
        made.setTarget_(self)
        made.setAction_(action)
        return wide(made, WIDE)

    @objc.python_method
    def button(self, title, action):
        return NSButton.buttonWithTitle_target_action_(title, self, action)

    @objc.python_method
    def row(self, *views):
        made = NSStackView.stackViewWithViews_(list(views))
        made.setAlignment_(12)  # one line of text
        return made

    @objc.python_method
    def open(self, state='', tab=0):
        """`state` says why it opened by itself, `tab` is where that can be changed."""
        if not self.window.isVisible():
            self.window.center()
        self.names = {agent: names for agent, names in self.names.items() if names}  # ask again those that did not answer
        if state or tab:
            self.tabs.setSelectedTabViewItemIndex_(tab)
        self.moved.setStringValue_('')
        self.window.setLevel_(NSFloatingWindowLevel)
        self.window.orderFrontRegardless()
        self.window.makeKeyWindow()
        self.window.makeFirstResponder_(None)
        self.fill(state)
        self.count()
        self.recall()

    def windowWillClose_(self, note):
        AppHelper.callAfter(self.closed)

    @objc.python_method
    def close(self):
        self.window.orderOut_(None)

    @objc.python_method
    def fill(self, state=None):
        """Show what is saved."""
        saved = settings.load()
        mode, name = saved['mode'], settings.MODELS[saved['model']][1]
        for (one, _, _), use, more, box in zip(MODES, self.uses, self.more, self.cards):
            use.setState_(one == mode)
            more.setHidden_(one != mode)
            box.setBorderColor_(NSColor.controlAccentColor() if one == mode else NSColor.separatorColor())
        for color, one in zip(settings.COLORS, self.dots):
            one.setState_(color == saved['color'])
        self.model.selectItemWithTitle_(settings.MODELS[saved['model']][0])
        self.agent.selectItemWithTitle_(settings.AGENTS[saved['agent']])
        for menu, models, chosen in ((self.its, ['', *self.names.get(saved['agent'], [])], saved['agent_models'].get(saved['agent'], '')),
                                     (self.plans, self.names.get('plan', []), saved['plan_model'])):
            menu.removeAllItems()
            for one in dict.fromkeys([*models, chosen]):
                menu.addItemWithTitle_(settings.title(one) or OWN)
                menu.lastItem().setRepresentedObject_(one)
                if one == chosen:
                    menu.selectItem_(menu.lastItem())
        self.key.setPlaceholderString_('Saved in your Keychain' if settings.has(name) else
                                       'Set outside of the app' if terra.setting(name) else f'Paste your {settings.COMPANY[name]} key')
        signed = login.who()
        self.who.setStringValue_('Continue in the browser' if self.signing else signed or 'Not signed in')
        self.sign.setTitle_('Sign Out' if signed else 'Sign In…')
        self.sign.setEnabled_(not self.signing)
        self.saved = bool(settings.has(name))
        self.controlTextDidChange_(None)
        if state is not None:
            self.state.setStringValue_(state)
            self.state.setTextColor_(NSColor.secondaryLabelColor())
        self.state.setHidden_(not self.state.stringValue())
        self.look_(None)
        self.fit()
        if self.window.isVisible() and (mode == 'agent' or mode == 'plan' and signed and not self.signing):
            self.ask(saved['agent'] if mode == 'agent' else 'plan')

    @objc.python_method
    def fit(self):
        """As high as what is on the tab. The top stays."""
        view = self.panes[max(0, self.tabs.selectedTabViewItemIndex())]
        self.moved.setHidden_(not self.moved.stringValue())
        view.layoutSubtreeIfNeeded()
        frame = self.window.frame()
        whole = frame.size.height-self.window.contentLayoutRect().size.height+view.fittingSize().height
        self.window.setFrame_display_(((frame.origin.x, frame.origin.y+frame.size.height-whole), (WIDTH, whole)), True)

    def controlTextDidChange_(self, note):
        given = bool(self.key.stringValue().strip())
        self.set.setTitle_('Remove' if self.saved and not given else 'Save')
        self.set.setEnabled_((given or self.saved) and not self.checking)

    def look_(self, timer):
        """The user may allow or forbid something in System Settings meanwhile."""
        if timer and not self.window.isVisible():
            return
        for (text, button), given in zip(self.rights, (Quartz.CGPreflightScreenCaptureAccess(), trusted(), listening())):
            text.setStringValue_('Allowed' if given else 'Asked when you first speak' if given is None else 'Not allowed')
            text.setTextColor_(NSColor.systemRedColor() if given is False else NSColor.secondaryLabelColor())
            button.setHidden_(given is not False)
        self.clear.setEnabled_(bool(self.found) and not self.busy())

    def paint_(self, sender):
        settings.save(color=list(settings.COLORS)[sender.tag()])
        self.fill()
        self.painted()

    def change_(self, sender):
        mode, agent = MODES[sender.tag()][0] if sender in self.uses else settings.load()['mode'], list(settings.AGENTS)[self.agent.indexOfSelectedItem()]
        changes = dict(mode=mode, model=list(settings.MODELS)[self.model.indexOfSelectedItem()], agent=agent)
        if sender is self.its:
            changes['agent_models'] = {**settings.load()['agent_models'], agent: str(self.its.selectedItem().representedObject())}
        if sender is self.plans:
            changes['plan_model'] = str(self.plans.selectedItem().representedObject())
        settings.save(**changes)
        self.key.setStringValue_('')  # it may have been for the other company
        self.fill('')

    @objc.python_method
    def beside(self, work, then):
        """Not in the way of the window. `then` gets the result, and the error or nothing."""
        def run():
            try:
                found = work(), None
            except Exception as error:
                found = None, error
            AppHelper.callAfter(then, *found)
        threading.Thread(target=run, daemon=True).start()

    @objc.python_method
    def ask(self, agent):
        """Which models it has. That starts an agent for a moment."""
        if agent in self.names:
            return
        self.names[agent] = []

        def then(names, error):
            if error:
                saved = settings.load()
                if agent == 'plan' == saved['mode']:
                    self.fill('OpenAI did not say which models there are.')
                elif (saved['mode'], saved['agent']) == ('agent', agent):
                    self.fill(f'{settings.AGENTS[agent]} is not installed.' if isinstance(error, FileNotFoundError) else
                              f'{settings.AGENTS[agent]} did not answer. Is it signed in?')
                return
            self.names[agent] = names if agent == 'plan' else settings.newest(names)
            self.fill()
        self.beside(login.models if agent == 'plan' else lambda: asyncio.run(agents.models(agent)), then)

    def store_(self, sender):
        name, value = settings.MODELS[settings.load()['model']][1], self.key.stringValue().strip()
        if self.checking or not value and not settings.has(name):
            return
        if not value:
            return self.forget(name)
        self.checking = True
        self.fill('Checking the key…')

        def work():
            if why := settings.fault(name, value):
                return why
            settings.keep(name, value)
            return 'Saved in your Keychain.'

        def then(state, error):
            self.checking = False
            if state and state.startswith('Saved'):
                self.key.setStringValue_('')
            self.fill(state or 'The key could not be saved.')
        self.beside(work, then)

    @objc.python_method
    def forget(self, name):
        """Save with an empty field."""
        if self.sure(f'Remove your {settings.COMPANY[name]} key from the Keychain?', '', 'Remove'):
            settings.keep(name, '')
            self.fill('Removed.')

    def sign_(self, sender):
        out = bool(login.who())
        if out and not self.sure('Sign out of ChatGPT?', '', 'Sign Out'):
            return
        self.signing = True
        self.window.setLevel_(0 if not out else NSFloatingWindowLevel)  # not over the browser
        self.fill('')

        def then(confirmed, error):
            self.signing = False
            self.names.pop('plan', None)  # another account may have others
            self.fill('' if not error and (confirmed or not out) else
                      'Signed out here, but OpenAI did not confirm it.' if out else f'Not signed in: {error}.')
            if not out:
                self.window.setLevel_(NSFloatingWindowLevel)
        self.beside(login.sign_out if out else login.sign_in, then)

    def allow_(self, sender):
        kind = RIGHTS[sender.tag()][1]
        self.window.setLevel_(0)  # not over System Settings
        if kind == 'ScreenCapture':
            Quartz.CGRequestScreenCaptureAccess()  # puts this on the list
        elif kind == 'Accessibility':
            trusted(ask=True)
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(PANE+kind))

    @objc.python_method
    def count(self):
        self.kept.setStringValue_('Counting…')

        def then(found, error):
            self.found, whole = found or ([], 0)
            self.kept.setStringValue_(f'{sessions(self.found)}, {size(whole)}' if self.found else 'No sessions yet')
            self.look_(None)
        self.beside(lambda: settings.records(self.folder), then)

    @objc.python_method
    def recall(self, gone=()):
        """Show the notes, without the lines that are gone."""
        path = notes.notebook(self.folder/'mac-00000000-000000')

        def work():
            if gone:
                notes.forget(path, gone)
            return notes.lines(path)

        def then(found, error):
            self.lines, views = found or [], []
            for i, (_, text) in enumerate(self.lines):
                words = NSTextField.wrappingLabelWithString_(text)
                words.setPreferredMaxLayoutWidth_(INNER-40)
                button = NSButton.buttonWithImage_target_action_(
                    NSImage.imageWithSystemSymbolName_accessibilityDescription_('trash', f'Delete: {text}'), self, 'drop:')
                button.setBordered_(False)
                button.setToolTip_('Delete')
                button.setTag_(i)
                views.append(line(wide(words, INNER-40), button))
            box = rows(*views) if views else rows(label('The notes could not be read' if error else 'Nothing remembered yet', True))
            inside = Top.alloc().init()
            inside.addSubview_(box)
            pin(box, inside, 0, 0)
            wide(inside, WIDTH-2*EDGE)
            self.list.setDocumentView_(inside)
            inside.setTranslatesAutoresizingMaskIntoConstraints_(False)
            inside.layoutSubtreeIfNeeded()
            self.high.setConstant_(min(TALL, inside.fittingSize().height))
            self.about.setStringValue_('Written by the AI and shown to it in later tasks.' if views else
                                       'Tell the AI what to remember, such as “I like aisle seats”.')
            self.wipe.setHidden_(not views)
            self.fit()
        self.beside(work, then)

    def drop_(self, sender):
        self.recall([self.lines[sender.tag()]])

    def wipe_(self, sender):
        if self.sure('Delete everything the AI remembers?', 'Later tasks start without it. This cannot be undone.', 'Delete All'):
            self.recall(self.lines)

    def show_(self, sender):
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(self.folder)))

    def clear_(self, sender):
        if self.busy() or not self.sure(f'Move {sessions(self.found)} to the Trash?',
                                        'They hold pictures of your screen. The agent can no longer look up what it did in them.', 'Move to Trash'):
            return
        found, self.found = self.found, []

        def work():
            files = NSFileManager.defaultManager()
            return [x for x in found if not files.trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(str(x)), None, None)[0]]

        def then(left, error):
            self.moved.setStringValue_(f'{sessions(left)} could not be moved.' if left else 'Moved to the Trash.')
            self.fit()
            self.count()
        self.beside(work, then)

    @objc.python_method
    def sure(self, question, more, yes):
        alert = NSAlert.alloc().init()
        alert.setMessageText_(question)
        alert.setInformativeText_(more)
        alert.addButtonWithTitle_(yes).setHasDestructiveAction_(True)
        alert.addButtonWithTitle_('Cancel')
        return alert.runModal() == 1000
