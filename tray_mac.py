"""Rouge's icon in the Mac's menu bar, and what the Mac asks of any app (see tray_state.py for what the menu does).

Opening Rouge again while it runs, or clicking it in the Dock, opens the page. "Quit" in the Dock closes Rouge as "Close Rouge" does.
"""
import fcntl
import os
import signal
import subprocess
import tempfile

import objc
from AppKit import (NSAlert, NSApplication, NSApplicationActivationPolicyRegular, NSEventTrackingRunLoopMode, NSImage, NSMenu, NSMenuItem,
                    NSStatusBar, NSTerminateNow, NSVariableStatusItemLength)
from Foundation import NSDefaultRunLoopMode, NSObject, NSRunLoop, NSTimer
from PyObjCTools import AppHelper

from tray_state import BLINK_MS, CLOSE, ICON_DIR, OPEN, Icon, Watcher

_locks = []                                 # kept open: the lock ends with this Rouge


def first_copy(name):
    """True for the first Rouge with this name in this account; the Mac's own temporary folder is private to it."""
    f = open(os.path.join(tempfile.gettempdir(), name + ".lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    _locks.append(f)
    return True


def warn(text):
    """Shown on the main thread, as the Mac insists; returns when it is read."""
    from threading import Event, current_thread, main_thread
    read = Event()

    def show():
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        title, _, rest = text.partition("\n\n")
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(rest)
        alert.runModal()
        read.set()
    if current_thread() is main_thread():
        return show()
    AppHelper.callAfter(show)
    read.wait()


def visible():
    return True


class MenuBar(Icon):
    @staticmethod
    def open_page(url):
        subprocess.run(["/usr/bin/open", url])

    def end(self):
        os._exit(0)                         # the background jobs never end by themselves


class Delegate(NSObject):
    def applicationDidFinishLaunching_(self, _):
        self.pictures, self.shown = {}, None
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        menu.setDelegate_(self)
        self.item.setMenu_(menu)
        self.refresh_(None)
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(BLINK_MS / 1000, self, "refresh:", None, True)
        for mode in (NSDefaultRunLoopMode, NSEventTrackingRunLoopMode):      # it also blinks while a menu is open
            NSRunLoop.currentRunLoop().addTimer_forMode_(timer, mode)

    def refresh_(self, _):
        self.icon.beat += 1
        name, tip = self.icon.look()
        if (name, tip) == self.shown:
            return
        if name not in self.pictures:
            picture = NSImage.alloc().initWithContentsOfFile_(os.path.join(ICON_DIR, name + ".ico"))
            picture.setSize_((18, 18))
            self.pictures[name] = picture
        self.item.button().setImage_(self.pictures[name])
        self.item.button().setToolTip_(tip)
        self.shown = name, tip

    def menuNeedsUpdate_(self, menu):
        lines, choices = self.icon.watcher.menu()
        menu.removeAllItems()
        for text in lines:
            menu.addItemWithTitle_action_keyEquivalent_(text, None, "").setEnabled_(False)
        if choices:
            menu.addItem_(NSMenuItem.separatorItem())
        for command, text in choices:
            entry = menu.addItemWithTitle_action_keyEquivalent_(text, "choose:", "")
            entry.setTarget_(self)
            entry.setTag_(command)

    def choose_(self, entry):
        self.icon.do(entry.tag())

    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _windows):
        self.icon.do(OPEN)
        return False

    def applicationShouldTerminate_(self, _app):        # Quit in the Dock, Cmd+Q, signing out
        self.icon.watcher.closing = True
        self.icon.close_app()
        os._exit(0)
        return NSTerminateNow


def run(url, state, releases, close):
    """Show the icon and answer its menu until Rouge ends. `close()` is called just before."""
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    bar, own = NSMenu.alloc().init(), NSMenu.alloc().init()     # the menu beside the apple: just Quit
    own.addItemWithTitle_action_keyEquivalent_("Quit Rouge", "terminate:", "q")
    bar.addItemWithTitle_action_keyEquivalent_("Rouge", None, "").setSubmenu_(own)
    app.setMainMenu_(bar)
    delegate = Delegate.alloc().init()
    delegate.icon = icon = MenuBar(Watcher(state), url, releases, close)
    app.setDelegate_(delegate)
    for sent in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sent, lambda *_: icon.do(CLOSE))
    with objc.autorelease_pool():
        app.run()
