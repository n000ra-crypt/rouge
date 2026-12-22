"""Rouge's icon by the clock on Windows, part of Rouge itself: run() shows it until "Close Rouge" is chosen.

The icon is Rouge's R; its dot shows the state (red fine, blinking red starting or closing, amber the thread feed
isn't answering). Click it for a menu: thread count, app and feed status, Open and Close (tray_state.py).
Icons come from the icons folder (make_icons.py).
"""
import ctypes as C
import os
import signal
from ctypes import wintypes as W

from tray_state import BLINK_MS, CLOSE, ICON_DIR, OPEN, Icon, Watcher


def first_copy(name):
    """True for the first Rouge with this name; Windows forgets the name when that one ends."""
    kernel32.CreateMutexW(None, False, "Local\\" + name)
    return C.get_last_error() != 183


def warn(text):
    user32.MessageBoxW(None, text, "Rouge", 0x30)


def visible():
    return True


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


class Tray(Icon):
    """Notification-area icon with its own hidden window and message loop."""

    def __init__(self, watcher, url, releases, close):
        super().__init__(watcher, url, releases, close)
        self.icons, self.shown = {}, None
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
        now = self.look()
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
        (lines, choices), m, pt = self.watcher.menu(), user32.CreatePopupMenu(), W.POINT()
        for text in lines:
            user32.AppendMenuW(m, MF_DISABLED, 0, text)
        if choices:                                            # nothing to click until closing is done
            user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for command, text in choices:
            user32.AppendMenuW(m, 0, command, text)
        if choices and choices[0][0] == OPEN:
            user32.SetMenuDefaultItem(m, choices[0][0], False)
        user32.GetCursorPos(C.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        self.do(user32.TrackPopupMenu(m, 0x0100 | 0x0002, pt.x, pt.y, 0, self.hwnd, None))
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(m)
        self.refresh()

    open_page = staticmethod(os.startfile)

    def end(self):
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
