"""Rouge's icon by the clock, part of Rouge itself: run() shows it until "Close Rouge" is chosen.

The icon is Rouge's R; its dot shows the state (red fine, blinking red starting or closing, amber the thread feed
isn't answering). Click it for a menu: thread count, app and feed status, Open and Close.
Icons come from the icons folder (make_icons.py).
"""
import ctypes as C
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes as W

SITE_URL = "https://viper.click/"           # the thread feed the app reads
START_GRACE = 45                            # stop blinking after this many seconds, even if picture search isn't up
CLOSE_BLINK = 1.5                           # closing is quick: blink at least this long, so it's seen
BLINK, BLINK_MS = ("rouge", "rouge_nodot"), 500
ICON_DIR = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icons")


def in_background(fn):
    threading.Thread(target=fn, daemon=True).start()


def first_copy(name):
    """True for the first Rouge with this name; Windows forgets the name when that one ends."""
    kernel32.CreateMutexW(None, False, "Local\\" + name)
    return C.get_last_error() != 183


def warn(text):
    user32.MessageBoxW(None, text, "Rouge", 0x30)


# ---------------------------------------------------------------- checks
class Watcher:
    """Background checks; the icon and menu only read what these threads find.
    `state()` gives (sets in the library or None while it's still opening, picture search is ready, a newer version or "")."""

    def __init__(self, state):
        self.state, self.began = state, time.time()
        self.threads, self.waking, self.closing, self.update = None, True, False, ""
        self.site = None                    # True / False / None = not checked yet
        in_background(self.watch_app)
        in_background(self.watch_site)

    def watch_app(self):
        while True:
            try:
                self.threads, ready, self.update = self.state()
                if ready or time.time() - self.began > START_GRACE:
                    self.waking = self.threads is None
            except Exception:  # noqa: BLE001  asked again in a moment
                pass
            time.sleep(0.5 if self.waking else 4)

    def watch_site(self):
        req = urllib.request.Request(SITE_URL, method="HEAD", headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"})
        while True:
            try:
                urllib.request.urlopen(req, timeout=15).close()
                self.site = True
            except urllib.error.HTTPError as e:
                self.site = e.code < 500                       # it answered
            except Exception:  # noqa: BLE001
                self.site = False
            time.sleep(60)

    def describe(self):
        """What the icon and menu say."""
        up = self.threads is not None
        icon, word = ((None, "closing") if self.closing else (None, "starting") if self.waking
                      else ("rouge_feed", "thread feed not answering") if self.site is False else ("rouge", "running fine"))
        threads = f"{self.threads:,} threads" if up else ""
        return dict(up=up, closing=self.closing, threads=threads,
                    icon=icon,                                 # None: it blinks
                    tip=f"Rouge · {word}" + (f"\n{threads}" if threads else "") + (f"\nVersion {self.update} is out" if self.update else ""),
                    app="Closing…" if self.closing else "Starting…" if not up
                    else "Running, picture search is loading…" if self.waking else "Running",
                    feed="Checking…" if self.site is None else "Reachable" if self.site else "Not answering")


# ---------------------------------------------------------------- Win32 bits
LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class NOTIFYICONDATAW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT), ("uCallbackMessage", W.UINT),
                ("hIcon", W.HICON), ("szTip", W.WCHAR * 128), ("dwState", W.DWORD), ("dwStateMask", W.DWORD),
                ("szInfo", W.WCHAR * 256), ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", W.DWORD * 4), ("hBalloonIcon", W.HICON)]


user32, shell32, kernel32 = C.WinDLL("user32"), C.WinDLL("shell32"), C.WinDLL("kernel32", use_last_error=True)
INT, PTR, STR = C.c_int, C.c_void_p, W.LPCWSTR
for dll, name, result, *takes in (          # handles are 64 bits wide, so Python has to be told about them
        (user32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
        (user32, "CreateWindowExW", W.HWND, W.DWORD, STR, STR, W.DWORD, INT, INT, INT, INT, W.HWND, W.HMENU, W.HINSTANCE, PTR),
        (user32, "PostMessageW", INT, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
        (user32, "LoadImageW", W.HANDLE, W.HINSTANCE, STR, W.UINT, INT, INT, W.UINT),
        (user32, "CreatePopupMenu", W.HMENU),
        (user32, "AppendMenuW", INT, W.HMENU, W.UINT, C.c_size_t, STR),
        (user32, "SetMenuDefaultItem", INT, W.HMENU, W.UINT, W.UINT),
        (user32, "TrackPopupMenu", INT, W.HMENU, W.UINT, INT, INT, INT, W.HWND, PTR),
        (user32, "DestroyMenu", INT, W.HMENU),
        (user32, "SetForegroundWindow", INT, W.HWND),
        (user32, "SetTimer", PTR, W.HWND, C.c_size_t, W.UINT, PTR),
        (user32, "DestroyWindow", INT, W.HWND),
        (user32, "MessageBoxW", INT, W.HWND, STR, STR, W.UINT),
        (kernel32, "CreateMutexW", W.HANDLE, PTR, W.BOOL, STR),
        (kernel32, "GetModuleHandleW", W.HMODULE, STR)):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, takes

WM_TRAY, WM_TIMER, WM_CLOSE, WM_DESTROY = 0x8001, 0x0113, 0x0010, 0x0002
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
MF_DISABLED, MF_SEPARATOR = 0x0002, 0x0800
OPEN, PASSWORD, CLOSE, UPDATE = 1, 2, 3, 4               # menu commands


class Tray:
    """Notification-area icon with its own hidden window and message loop."""

    def __init__(self, watcher, url, releases, close):
        self.watcher, self.url, self.releases, self.close_app = watcher, url, releases, close
        self.icons, self.shown, self.beat = {}, None, 0
        self.proc = WNDPROC(self.on_message)                   # keep a reference
        wc = WNDCLASSW(lpfnWndProc=self.proc, lpszClassName="RougeTray", hInstance=kernel32.GetModuleHandleW(None))
        user32.RegisterClassW(C.byref(wc))
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "Rouge", 0, 0, 0, 0, 0, None, None, wc.hInstance, None)
        self.show(NIM_ADD, "rouge", "Rouge")
        user32.SetTimer(self.hwnd, 1, BLINK_MS, None)          # icon, blink + tooltip

    def show(self, action, icon, tip):
        if icon not in self.icons:                             # loaded once, at the tray's size (SM_CXSMICON)
            size = max(16, user32.GetSystemMetrics(49))
            self.icons[icon] = user32.LoadImageW(None, os.path.join(ICON_DIR, icon + ".ico"), 1, size, size, 0x0010)
        nid = NOTIFYICONDATAW(cbSize=C.sizeof(NOTIFYICONDATAW), hWnd=self.hwnd, uID=1, uFlags=7, uCallbackMessage=WM_TRAY,
                              hIcon=self.icons[icon], szTip=tip[:127])
        shell32.Shell_NotifyIconW(action, C.byref(nid))

    def refresh(self):
        d = self.watcher.describe()
        now = d["icon"] or BLINK[self.beat % 2], d["tip"]
        if now != self.shown:
            self.show(NIM_MODIFY, *now)
            self.shown = now

    def on_message(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TRAY:
                if lp & 0xFFFF in (0x0202, 0x0205, 0x007B):    # left up / right up / menu key
                    self.menu()
            elif msg == WM_TIMER:
                self.beat += 1
                self.refresh()
            elif msg == self.taskbar_created:                  # Explorer restarted
                self.show(NIM_ADD, "rouge", "Rouge")
                self.shown = None
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
            elif msg == WM_DESTROY:
                self.show(NIM_DELETE, "rouge", "")
                user32.PostQuitMessage(0)
            else:
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
        except Exception:  # noqa: BLE001  never let one bad reading kill the icon
            pass
        return 0

    def menu(self):
        d, m, pt = self.watcher.describe(), user32.CreatePopupMenu(), W.POINT()
        lines = [d["threads"] and f"{d['threads']} in your search", f"App: {d['app']}", f"Thread feed: {d['feed']}"]
        choices = [] if d["closing"] else [(OPEN, "Open Rouge"), (PASSWORD, "Password for other devices")] if d["up"] else []
        if not d["closing"]:
            choices += [(UPDATE, f"Get the new version ({self.watcher.update})")] if self.watcher.update else []
            choices.append((CLOSE, "Close Rouge"))
        for text in filter(None, lines):
            user32.AppendMenuW(m, MF_DISABLED, 0, text)
        if choices:                                            # nothing to click until closing is done
            user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for command, text in choices:
            user32.AppendMenuW(m, 0, command, text)
        if d["up"] and choices:
            user32.SetMenuDefaultItem(m, choices[0][0], False)
        user32.GetCursorPos(C.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        self.do(user32.TrackPopupMenu(m, 0x0100 | 0x0002, pt.x, pt.y, 0, self.hwnd, None))
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(m)
        self.refresh()

    def do(self, command):
        if command in (OPEN, PASSWORD):
            os.startfile(self.url + ("/password" if command == PASSWORD else ""))
        if command == UPDATE:
            os.startfile(self.releases)
        if command == CLOSE:                                   # beside the icon, so it can blink meanwhile
            self.watcher.closing = True
            in_background(self.close)

    def close(self):
        seen = time.time() + CLOSE_BLINK
        try:
            self.close_app()
            time.sleep(max(0, seen - time.time()))
        finally:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


def run(url, state, releases, close):
    """Show the icon and answer its menu; returns once Rouge should end. `close()` is called just before."""
    try:
        C.windll.shcore.SetProcessDpiAwareness(2)
        ux = C.WinDLL("uxtheme")                               # the menu follows Windows' dark mode (undocumented calls)
        ux[135](1)
        ux[136]()
    except Exception:  # noqa: BLE001  plain light menu is fine too
        pass
    icon = Tray(Watcher(state), url, releases, close)
    signal.signal(signal.SIGINT, lambda *_: icon.do(CLOSE))    # Ctrl+C, when run from a console
    msg = W.MSG()
    while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(C.byref(msg))
        user32.DispatchMessageW(C.byref(msg))
