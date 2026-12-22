"""Rouge's icon on a Linux desktop (see tray_state.py for what the menu does).

Linux desktops show such icons through the session's message bus: Rouge offers a "StatusNotifierItem" and its menu, and the
desktop (KDE, Ubuntu, Cinnamon, Xfce...) draws them. Some, like plain GNOME, have no place for icons: then visible() is False and the
page itself offers "Close Rouge".
"""
import asyncio
import fcntl
import os
import signal
import subprocess
import sys
import tempfile
import webbrowser

from dbus_fast import BusType, Message, MessageType, NameFlag, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal
from PIL import Image

from tray_state import BLINK_MS, CLOSE, ICON_DIR, OPEN, Icon, Watcher

WATCHER, NAME = "org.kde.StatusNotifierWatcher", f"org.kde.StatusNotifierItem-{os.getpid()}-1"
READ = PropertyAccess.READ
_locks, _shown = [], False                  # the locks are kept open: they end with this Rouge


def first_copy(name):
    """True for the first Rouge with this name in this account."""
    f = open(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(), f"{name}-{os.getuid()}.lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    _locks.append(f)
    return True


def warn(text):
    """As a notification of the desktop, which every one of them has."""
    title, _, rest = text.partition("\n\n")

    async def show():
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        await bus.call(Message(destination="org.freedesktop.Notifications", path="/org/freedesktop/Notifications",
                               interface="org.freedesktop.Notifications", member="Notify", signature="susssasa{sv}i",
                               body=["Rouge", 0, "", title, rest, [], {"urgency": Variant("y", 2)}, 0]))
    try:
        asyncio.run(asyncio.wait_for(show(), 10))
    except Exception:  # noqa: BLE001  no desktop at all
        print(text, file=sys.stderr)


def visible():
    return _shown


def picture(name):
    """An icon as the bus wants it: (width, height, bytes in the order alpha, red, green, blue), in a few sizes."""
    out = []
    for size in (24, 48):
        with Image.open(os.path.join(ICON_DIR, name + ".ico")) as im:
            im.size = (size, size)
            r, g, b, a = im.convert("RGBA").split()
        out.append([size, size, Image.merge("RGBA", (a, r, g, b)).tobytes()])
    return out


class Item(ServiceInterface):
    """The icon."""

    def __init__(self, icon):
        super().__init__("org.kde.StatusNotifierItem")
        self.icon, self.pictures = icon, {}
        self.now = icon.look()

    def refresh(self):
        before, self.now = self.now, self.icon.look()
        if before[0] != self.now[0]:
            self.NewIcon()
        if before[1] != self.now[1]:
            self.NewToolTip()

    @dbus_property(READ)
    def Category(self) -> "s":
        return "ApplicationStatus"

    @dbus_property(READ)
    def Id(self) -> "s":
        return "rouge"

    @dbus_property(READ)
    def Title(self) -> "s":
        return "Rouge"

    @dbus_property(READ)
    def Status(self) -> "s":
        return "Active"

    @dbus_property(READ)
    def WindowId(self) -> "i":
        return 0

    @dbus_property(READ)
    def IconName(self) -> "s":
        return ""

    @dbus_property(READ)
    def IconPixmap(self) -> "a(iiay)":
        name = self.now[0]
        if name not in self.pictures:
            self.pictures[name] = picture(name)
        return self.pictures[name]

    @dbus_property(READ)
    def ToolTip(self) -> "(sa(iiay)ss)":
        title, _, rest = self.now[1].partition("\n")
        return ["", [], title, rest]

    @dbus_property(READ)
    def ItemIsMenu(self) -> "b":
        return True

    @dbus_property(READ)
    def Menu(self) -> "o":
        return "/Menu"

    @dbus_method()
    def Activate(self, x: "i", y: "i"):
        self.icon.do(OPEN)

    @dbus_method()
    def SecondaryActivate(self, x: "i", y: "i"):
        self.icon.do(OPEN)

    @dbus_method()
    def ContextMenu(self, x: "i", y: "i"):
        pass                                # the desktop shows /Menu itself

    @dbus_method()
    def Scroll(self, delta: "i", orientation: "s"):
        pass

    @dbus_signal()
    def NewIcon(self):
        pass

    @dbus_signal()
    def NewToolTip(self):
        pass


class Menu(ServiceInterface):
    """Its menu. Every line has a number: what can be chosen has its command's, the others come from 100 on."""

    def __init__(self, icon):
        super().__init__("com.canonical.dbusmenu")
        self.icon, self.revision, self.entries = icon, 1, {}
        self.refresh()

    def refresh(self):
        lines, choices = self.icon.watcher.menu()
        now = {100 + i: {"label": Variant("s", text), "enabled": Variant("b", False)} for i, text in enumerate(lines)}
        now |= {199: {"type": Variant("s", "separator")}} if choices else {}
        now |= {command: {"label": Variant("s", text)} for command, text in choices}
        if now != self.entries:
            self.entries, self.revision = now, self.revision + 1
            return True
        return False

    @dbus_property(READ)
    def Version(self) -> "u":
        return 3

    @dbus_property(READ)
    def TextDirection(self) -> "s":
        return "ltr"

    @dbus_property(READ)
    def Status(self) -> "s":
        return "normal"

    @dbus_property(READ)
    def IconThemePath(self) -> "as":
        return []

    @dbus_method()
    def GetLayout(self, parent: "i", depth: "i", names: "as") -> "u(ia{sv}av)":
        if parent:
            return [self.revision, [parent, self.entries.get(parent, {}), []]]
        lines = [Variant("(ia{sv}av)", [number, entry, []]) for number, entry in self.entries.items()]
        return [self.revision, [0, {"children-display": Variant("s", "submenu")}, lines if depth else []]]

    @dbus_method()
    def GetGroupProperties(self, ids: "ai", names: "as") -> "a(ia{sv})":
        return [[number, entry] for number, entry in self.entries.items() if number in ids or not ids]

    @dbus_method()
    def GetProperty(self, number: "i", name: "s") -> "v":
        return self.entries.get(number, {}).get(name, Variant("s", ""))

    @dbus_method()
    def Event(self, number: "i", what: "s", data: "v", when: "u"):
        if what == "clicked" and number < 100:
            self.icon.do(number)

    @dbus_method()
    def EventGroup(self, events: "a(isvu)") -> "ai":
        for number, what, _data, _when in events:
            if what == "clicked" and number < 100:
                self.icon.do(number)
        return []

    @dbus_method()
    def AboutToShow(self, number: "i") -> "b":
        return self.refresh()

    @dbus_method()
    def AboutToShowGroup(self, ids: "ai") -> "aiai":
        return [[0] if self.refresh() else [], []]

    @dbus_signal()
    def LayoutUpdated(self) -> "ui":
        return [self.revision, 0]


class Tray(Icon):
    @staticmethod
    def open_page(url):
        try:
            subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError:
            webbrowser.open(url)

    def end(self):
        os._exit(0)                         # the background jobs never end by themselves

    async def show(self):
        """Offer the icon to the desktop, and again whenever its panel starts anew."""
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            await self.show_on(bus)
        finally:
            bus.disconnect()

    async def show_on(self, bus):
        global _shown
        item, menu = Item(self), Menu(self)
        bus.export("/StatusNotifierItem", item)
        bus.export("/Menu", menu)
        await bus.request_name(NAME, NameFlag.DO_NOT_QUEUE)
        panel = None
        while bus.connected:
            if self.beat % 4 == 0:          # who draws the icons now?
                owner = await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                                               interface="org.freedesktop.DBus", member="GetNameOwner", signature="s", body=[WATCHER]))
                now = owner.body[0] if owner.message_type is MessageType.METHOD_RETURN else None
                if now and now != panel:
                    answer = await asyncio.wait_for(bus.call(Message(
                        destination=WATCHER, path="/StatusNotifierWatcher", interface=WATCHER,
                        member="RegisterStatusNotifierItem", signature="s", body=[NAME])), 20)
                    now = now if answer.message_type is MessageType.METHOD_RETURN else None
                panel, _shown = now, bool(now)
            await asyncio.sleep(BLINK_MS / 1000)
            self.beat += 1
            item.refresh()
            if menu.refresh():
                menu.LayoutUpdated()

    async def stay(self):
        """Rouge runs until it is closed, with an icon or without."""
        global _shown
        for sent in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            asyncio.get_running_loop().add_signal_handler(sent, self.do, CLOSE)
        while True:
            try:
                await self.show()
            except Exception as e:  # noqa: BLE001  no message bus: a server, or a very bare desktop
                print(f"no icon: {type(e).__name__}: {e}", file=sys.stderr)
            _shown = False
            await asyncio.sleep(30)


def run(url, state, releases, close):
    """Show the icon and answer its menu until Rouge ends. `close()` is called just before."""
    asyncio.run(Tray(Watcher(state), url, releases, close).stay())
