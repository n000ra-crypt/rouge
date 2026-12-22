"""Rouge tray icon ("Rouge Tray.exe"): see and control the background Rouge app.

The icon is Rouge's R; its dot shows the state (red fine, blinking red starting or closing, amber the thread feed
isn't answering, no dot and a dimmed R = not running). Click it for a menu: thread count, app and feed status, and
Open / Start / Close. "Open Rouge" opens it in the web browser, starting the engine first if needed.
Icons come from the icons folder (make_icons.py).
"""
import ctypes as C
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes as W

APP_URL, STATUS_URL = "http://localhost:8642/", "http://127.0.0.1:8642/api/status"
SITE_URL = "https://viper.click/"           # the thread feed the app reads
APP_EXE = "Rouge Engine.exe"                # the background engine, next to this exe
START_GRACE = 45                            # seconds after a start before "not running" is shown
START_WAIT = 90                             # seconds to wait for the engine before giving up on opening the page
CLOSE_BLINK = 2.5                           # closing takes half a second: blink at least this long, so it's seen
BLINK, BLINK_MS = ("rouge", "rouge_nodot"), 500
NO_WINDOW, NEW_GROUP = 0x08000000, 0x00000200

HERE = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
ICON_DIR = os.path.join(getattr(sys, "_MEIPASS", HERE), "icons")
LOOKS_VBS = os.path.join(HERE, "looks", "Start Looks helper hidden.vbs")     # the picture-search helper


# ---------------------------------------------------------------- the app and its helper
def ask(url, timeout):
    """The JSON a local address answers with, or None."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.load(r)
    except Exception:  # noqa: BLE001
        return None


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW).stdout
    except OSError:
        return b""


def in_background(fn):
    threading.Thread(target=fn, daemon=True).start()


def search_ready():
    """The picture-search helper has loaded (or isn't part of this copy of Rouge)."""
    return not os.path.exists(LOOKS_VBS) or bool((ask("http://127.0.0.1:8643/status", 2) or {}).get("ready"))


def start_helper():
    """Start the picture-search helper if it isn't running (it holds ~5 GB of memory while up)."""
    with socket.socket() as s:
        s.settimeout(0.5)
        if os.path.exists(LOOKS_VBS) and s.connect_ex(("127.0.0.1", 8643)):
            subprocess.Popen(["wscript.exe", LOOKS_VBS], close_fds=True, creationflags=NO_WINDOW)


def open_in_browser():
    """Open Rouge in the web browser, starting the engine (and picture search) first if needed."""
    start_helper()
    exe, end = os.path.join(HERE, APP_EXE), time.time() + START_WAIT
    if not ask(STATUS_URL, 3):
        if not os.path.exists(exe):
            return
        subprocess.Popen([exe, "--background"], cwd=HERE, close_fds=True, creationflags=NO_WINDOW | NEW_GROUP,
                         env=dict(os.environ, BROWSER="cmd.exe /c rem %s"))     # the engine itself never opens a browser
        while not ask(STATUS_URL, 3):
            if time.time() > end:
                return
            time.sleep(0.7)
    os.startfile(APP_URL)


def close_app():
    """Quit the engine and the picture-search helper (only its looks_server.py Python); the icon stays."""
    run("taskkill", "/IM", APP_EXE, "/F")
    run("powershell", "-NoProfile", "-NonInteractive", "-Command",
        "Get-CimInstance Win32_Process -Filter \"Name like 'python%.exe' and CommandLine like '%looks_server.py%'\" "
        "| Invoke-CimMethod -MethodName Terminate | Out-Null")


# ---------------------------------------------------------------- checks
class Watcher:
    """Background checks; the icon and menu only read what these threads find."""

    def __init__(self):
        self.lock = threading.Lock()
        # when the current start began; 0 = nothing is starting. At sign-in the engine is launched just before
        # this icon, so its process is already there.
        self.started = time.time() if APP_EXE.lower().encode() in run("tasklist", "/FI", f"IMAGENAME eq {APP_EXE}", "/NH").lower() else 0
        self.closing = False                # Close Rouge is at work
        self.turn = 0                       # goes up when closing begins/ends: older answers are dropped
        self.status = None                  # last /api/status reply, None = app not answering
        self.site = None                    # True / False / None = not checked yet
        self.poke = threading.Event()
        in_background(self.watch_app)
        in_background(self.watch_site)

    def set(self, closing, started):
        with self.lock:
            if closing != self.closing:
                self.closing, self.status, self.turn = closing, None, self.turn + 1
            self.started = started
        self.poke.set()

    def watch_app(self):
        while True:
            turn, status = self.turn, ask(STATUS_URL, 4)
            starting = time.time() - self.started < START_GRACE
            ready = status is not None and starting and search_ready()
            with self.lock:
                if turn == self.turn:
                    self.status = status
                    if ready:
                        self.started = 0                       # all of Rouge is up
            self.poke.wait(0.5 if starting else 4)
            self.poke.clear()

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
        with self.lock:
            status, site, closing, started = self.status, self.site, self.closing, self.started
        waking = not closing and time.time() - started < START_GRACE       # engine or picture search not up yet
        running = bool(status) and not closing
        icon, word = ((None, "closing" if closing else "starting") if closing or waking else ("rouge_off", "not running") if not running
                      else ("rouge_feed", "thread feed not answering") if site is False else ("rouge", "running fine"))
        count = (status or {}).get("threads")
        threads = f"{count:,} threads" if isinstance(count, int) else ""
        return dict(running=running, starting=waking and not running, closing=closing, threads=threads,
                    icon=icon,                                 # None: it blinks
                    tip=f"Rouge · {word}" + (f"\n{threads}" if threads else ""),
                    app="Closing…" if closing else "Starting…" if waking and not running
                    else "Running, picture search is loading…" if waking else "Running" if running else "Not running",
                    feed="Checking…" if site is None else "Reachable" if site else "Not answering")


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
        (kernel32, "CreateMutexW", W.HANDLE, PTR, W.BOOL, STR),
        (kernel32, "GetModuleHandleW", W.HMODULE, STR)):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, takes

WM_TRAY, WM_TIMER, WM_CLOSE, WM_DESTROY = 0x8001, 0x0113, 0x0010, 0x0002
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
MF_DISABLED, MF_SEPARATOR = 0x0002, 0x0800
OPEN, START, CLOSE, PASSWORD = 1, 2, 3, 4                # menu commands


class Tray:
    """Notification-area icon with its own hidden window and message loop."""

    def __init__(self, watcher):
        self.watcher, self.icons, self.shown, self.beat = watcher, {}, None, 0
        self.proc = WNDPROC(self.on_message)                   # keep a reference
        wc = WNDCLASSW(lpfnWndProc=self.proc, lpszClassName="ViperToStatusTray", hInstance=kernel32.GetModuleHandleW(None))
        user32.RegisterClassW(C.byref(wc))
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "Rouge Tray", 0, 0, 0, 0, 0, None, None, wc.hInstance, None)
        self.show(NIM_ADD, "rouge_off", "Rouge")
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
                self.show(NIM_ADD, "rouge_off", "Rouge")
                self.shown = None
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
            elif msg == WM_DESTROY:
                self.show(NIM_DELETE, "rouge_off", "")
                user32.PostQuitMessage(0)
            else:
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
        except Exception:  # noqa: BLE001  never let one bad reading kill the icon
            pass
        return 0

    def menu(self):
        d, m, pt = self.watcher.describe(), user32.CreatePopupMenu(), W.POINT()
        lines = [d["threads"] and f"{d['threads']} in your search", f"App: {d['app']}", f"Thread feed: {d['feed']}"]
        choices = [] if d["closing"] else [(OPEN, "Open Rouge"), (PASSWORD, "Password for other devices"), (CLOSE, "Close Rouge")] if d["running"] \
            else [(OPEN, "Open Rouge")] if d["starting"] else [(START, "Start Rouge")]
        for text in filter(None, lines):
            user32.AppendMenuW(m, MF_DISABLED, 0, text)
        if choices:                                            # nothing to click until closing is done
            user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for command, text in choices:
            user32.AppendMenuW(m, 0, command, text)
        if choices and not d["starting"]:
            user32.SetMenuDefaultItem(m, choices[0][0], False)
        user32.GetCursorPos(C.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        self.do(user32.TrackPopupMenu(m, 0x0100 | 0x0002, pt.x, pt.y, 0, self.hwnd, None))
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(m)
        self.refresh()

    def do(self, command):
        """Start and close run beside the icon, so it can blink (and be clicked) meanwhile."""
        if command == START:
            self.watcher.set(False, time.time())
        if command in (OPEN, START):
            in_background(open_in_browser)
        if command == PASSWORD:
            os.startfile(APP_URL + "password")
        if command == CLOSE:
            self.watcher.set(True, 0)
            in_background(self.close)

    def close(self):
        seen = time.time() + CLOSE_BLINK
        try:
            close_app()
            time.sleep(max(0, seen - time.time()))
        finally:
            self.watcher.set(False, 0)


def main():
    kernel32.CreateMutexW(None, False, "Local\\ViperToStatusPanel")
    if C.get_last_error() == 183:                              # one icon only: a second launch just leaves
        return
    try:
        C.windll.shcore.SetProcessDpiAwareness(2)
        ux = C.WinDLL("uxtheme")                               # the menu follows Windows' dark mode (undocumented calls)
        ux[135](1)
        ux[136]()
    except Exception:  # noqa: BLE001  plain light menu is fine too
        pass
    Tray(Watcher())
    msg = W.MSG()
    while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(C.byref(msg))
        user32.DispatchMessageW(C.byref(msg))


if __name__ == "__main__":
    main()
