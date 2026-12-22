"""What Rouge's icon shows and what its menu does, the same on every system.

The icon itself is drawn by tray.py (Windows), tray_mac.py or tray_linux.py. Each of them has:
    first_copy(name)    True for the first Rouge with this name
    warn(text)          a message where there is no window to write it in
    visible()           False when this desktop has no place for the icon (then the page offers "Close Rouge")
    run(url, state, releases, close)    show the icon until Rouge should end; close() is called just before
"""
import os
import sys
import threading
import time
import urllib.error
import urllib.request

SITE_URL = "https://viper.click/"           # the thread feed the app reads
START_GRACE = 45                            # stop blinking after this many seconds, even if picture search isn't up
CLOSE_BLINK = 1.5                           # closing is quick: blink at least this long, so it's seen
BLINK, BLINK_MS = ("rouge", "rouge_nodot"), 500
ICON_DIR = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icons")
OPEN, PASSWORD, CLOSE, UPDATE = 1, 2, 3, 4               # menu commands


def in_background(fn):
    threading.Thread(target=fn, daemon=True).start()


class Watcher:
    """Background checks; the icon and menu only read what these threads find.
    `state()` gives (sets in the library or None while it's still opening, picture search is ready, a newer version or "")."""

    def __init__(self, state):
        self.state, self.began = state, time.time()
        self.threads, self.waking, self.closing, self.update = None, True, False, ""
        self.site = None                    # True / False / None = not checked yet
        in_background(self.watch_app)
        if not os.environ.get("ROUGE_NO_FEED"):         # set by check_build.py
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

    def menu(self):
        """(lines that only tell something, [(command, text)])."""
        d = self.describe()
        lines = [d["threads"] and f"{d['threads']} in your search", f"App: {d['app']}", f"Thread feed: {d['feed']}"]
        choices = [] if d["closing"] else [(OPEN, "Open Rouge"), (PASSWORD, "Password for other devices")] if d["up"] else []
        if not d["closing"]:
            choices += [(UPDATE, f"Get the new version ({self.update})")] if self.update else []
            choices.append((CLOSE, "Close Rouge"))
        return [t for t in lines if t], choices


class Icon:
    """What the menu's choices do. Each system adds how it opens an address (open_page) and how the icon ends (end)."""

    def __init__(self, watcher, url, releases, close):
        self.watcher, self.url, self.releases, self.close_app, self.beat = watcher, url, releases, close, 0

    def look(self):
        """(icon, tip) for this moment."""
        d = self.watcher.describe()
        return d["icon"] or BLINK[self.beat % 2], d["tip"]

    def do(self, command):
        if command in (OPEN, PASSWORD):
            self.open_page(self.url + ("/password" if command == PASSWORD else ""))
        if command == UPDATE:
            self.open_page(self.releases)
        if command == CLOSE and not self.watcher.closing:      # beside the icon, so it can blink meanwhile
            self.watcher.closing = True
            in_background(self.close)

    def close(self):
        seen = time.time() + CLOSE_BLINK
        try:
            self.close_app()
            time.sleep(max(0, seen - time.time()))
        finally:
            self.end()
