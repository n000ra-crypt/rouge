"""Does a freshly built Rouge start and work?   python packaging/check_build.py <the program> [folder for pictures of the screen]

Starts it with an empty library in a temporary folder, on its own port, and with no way out to the forum or the picture sites
(ROUGE_NO_FEED), so it never touches a real library, a real Rouge or a real set. Then once more with one made-up set and a picture
served from here.
Needs Pillow; on Linux also dbus-fast, and a message bus of its own: dbus-run-session -- python packaging/check_build.py ...
"""
import asyncio
import io
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer

from PIL import Image

PORT, PICTURES = 8755, 8756
SET = 99_000_001                    # the made-up set: a number far above every real thread
os.environ["ROUGE_NO_FEED"] = "1"   # for what is started here, and for viper_app when it is borrowed below
WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = f"http://localhost:{PORT}"


def good(what):
    print("  ok   " + what, flush=True)


def must(true, what):
    if not true:
        raise SystemExit("  FAILED   " + what)
    good(what)


def ask(path, code=200, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + path, headers={"X-Rouge": "1", **headers}), timeout=30) as r:
            got, data = r.status, r.read()
    except urllib.error.HTTPError as e:
        got, data = e.code, e.read()
    must(got == code, f"{path.split('?')[0]} answers {code}" + (f" (got {got}: {data[:200]})" if got != code else ""))
    return data


def until(true, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if true():
                return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


class Picture(BaseHTTPRequestHandler):
    """A picture host of one picture."""
    def do_GET(self):
        data = io.BytesIO()
        Image.linear_gradient("L").resize((900, 1200)).convert("RGB").save(data, "JPEG")
        self.send_response(200)
        self.send_header("Content-Length", str(data.tell()))
        self.end_headers()
        self.wfile.write(data.getvalue())

    def log_message(self, *_):
        pass


class PictureHost(ThreadingHTTPServer):
    server_bind = TCPServer.server_bind                 # without looking up this machine's name: a Mac asks about local networks then


class Rouge:
    """The program under test, with a home folder of its own."""

    def __init__(self, program):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="rouge-check-"))
        self.env = dict(os.environ, HOME=self.home)
        if WINDOWS:                                     # its library is next to it, so a copy goes to the temporary folder
            self.program = shutil.copy(program, self.home)
            self.library = self.home
        else:
            self.program = os.path.abspath(program)
            self.library = os.path.join(self.home, "Library/Application Support/Rouge" if MAC else ".local/share/Rouge")
            for k in ("XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
                self.env.pop(k, None)
            self.env["TMPDIR"] = self.home
        self.running = None

    def start(self, *options, **env):
        began = time.time()
        self.running = subprocess.Popen([self.program, str(PORT), *options], env=self.env | env, cwd=self.home)
        up = until(lambda: json.load(urllib.request.urlopen(URL + "/api/status", timeout=5)) is not None, 90)
        if not up:
            log = os.path.join(self.library, "throttle.log")
            print(open(log, encoding="utf-8").read() if os.path.exists(log) else "(no log)")
        must(up and self.running.poll() is None, f"it starts ({time.time() - began:.0f} s)")

    def ended(self, seconds=20):
        try:
            self.running.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return until(lambda: not answers(), 5)

    def stop(self):
        """The plain way, for the parts of the check that aren't about closing."""
        if WINDOWS:                                     # only this one and what it started
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.running.pid)], capture_output=True)
        else:
            self.running.send_signal(signal.SIGTERM)
        must(self.ended(), "it ends when it is told to")


def answers():
    try:
        urllib.request.urlopen(URL + "/api/status", timeout=3).close()
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- what is checked
def empty_library(rouge):
    print("An empty library")
    rouge.start("--background")
    must(os.path.exists(os.path.join(rouge.library, "index.db")), "the library is in its place")
    s = json.loads(ask("/api/status"))
    must(s["threads"] == 0 and not s["probe_stats"]["done_total"], "it is empty, and the feed was asked for nothing")
    page = ask("/").decode()
    must("<title>" in page and "__ROUGE_RUN__" not in page, "the page is there")
    must(ask("/favicon.ico")[:4] == b"\0\0\1\0", "the icon is there")
    for path in ("home", "studios", "forums", "history", "favs", "img_favs", "search?q=red+dress&mix=1"):
        json.loads(ask("/api/" + path))
    must(s["news"] and f'"{s["version"]}": [' in page, "the page can say what's new in this version")
    ask("/api/news_seen")
    must(not json.loads(ask("/api/status"))["news"], "and says it once")
    must(b"looks_note" not in ask("/api/search?q=red+dress&mix=1") or WINDOWS, "no word about picture search where there is none")
    must("Password" in ask("/password").decode(), "a password can be chosen")
    ask("/", 401, Host=f"192.168.1.2:{PORT}")
    ask("/api/favs", 401, Host=f"192.168.1.2:{PORT}")
    ask("/api/status", 403, Host="example.com")
    if os.environ.get("ROUGE_UPDATES"):                 # a file on GitHub that announces version 99: also proves https works
        must(until(lambda: json.load(urllib.request.urlopen(URL + "/api/status"))["update"] == "99.0.0", 40), "it hears of a new version, over https")
    second = subprocess.run([rouge.program, str(PORT), "--background"], env=rouge.env, cwd=rouge.home, timeout=60)
    must(second.returncode == 0 and rouge.running.poll() is None and answers(), "a second start leaves the first one alone")


def one_set(rouge):
    print("One made-up set")
    sys.path.insert(0, CODE)
    here, sys.argv = sys.argv, ["viper_app.py"]
    import viper_app as V
    sys.argv = here
    picture = f"http://127.0.0.1:{PICTURES}/one.jpg"
    db = V.DbIndex(os.path.join(rouge.library, "index.db"))
    made_up = dict(dict.fromkeys(V.FIELDS, ""), tid=SET, title="Test Studio - Jane Example - Red Dress", studio="Test Studio",
                   performer="Jane Example", kind="photo", forum_id=V.SCOPE[0], date=V.day(1), previews=[picture], views=10, replies=0)
    db.add_entries([{k: made_up[k] for k in V.FIELDS}])
    db.raw.close()
    rouge.start("--background")
    must(json.loads(ask("/api/status"))["threads"] == 1, "the set is in the library")
    for words in ("red dress", "jane example", "jane exampel"):
        found = json.loads(ask(f"/api/search?q={urllib.parse.quote_plus(words)}&mix=1"))
        must(len(found["results"]) == 1, f"\"{words}\" finds it")
    data = ask("/img?mode=thumb&u=" + urllib.parse.quote(picture, safe=""))
    must(Image.open(io.BytesIO(data)).size == (900, 1200), "its picture comes through")
    cover = Image.open(io.BytesIO(ask(f"/cover?tid={SET}&s=card&u=" + urllib.parse.quote(picture, safe="")))).convert("RGB")
    must(cover.size == (502, 670) and all(max(c) - min(c) < 12 for _, c in cover.getcolors(1 << 24)), "its sharp cover is made from that picture, not from a real set's")
    must(any(files for _, _, files in os.walk(os.path.join(rouge.library, "cache"))), "and is kept in the cache")
    must(json.loads(ask(f"/api/fav_toggle/{SET}"))["fav"] and len(json.loads(ask("/api/favs"))) == 1, "it can be starred")


def mac_closing(rouge, pictures):
    print("The Mac's own ways")
    app = rouge.program.split("/Contents/")[0]
    subprocess.run(["open", app], check=True)           # what a double-click does: the running one is told, and opens the page
    must(until(lambda: subprocess.run(["pgrep", "-x", "Safari"], capture_output=True).returncode == 0, 40), "opening it again opens the page")
    if pictures:
        time.sleep(8)
        os.makedirs(pictures, exist_ok=True)
        subprocess.run(["screencapture", "-x", os.path.join(pictures, f"mac-{os.uname().machine}.png")])
    try:
        subprocess.run(["osascript", "-e", f'tell application "{app}" to quit'], timeout=30)
    except subprocess.TimeoutExpired:
        pass
    if rouge.ended(10):
        good("Quit closes it")
    else:
        print("  NOT CHECKED   Quit: this machine doesn't let the check ask for it", flush=True)
        rouge.stop()


async def linux_icon(rouge):
    """Plays the desktop's panel: takes the icon, reads its menu and clicks "Close Rouge"."""
    from dbus_fast import Message, MessageType
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, dbus_method
    offered = asyncio.get_running_loop().create_future()

    class Panel(ServiceInterface):
        @dbus_method()
        def RegisterStatusNotifierItem(self, name: "s"):
            if not offered.done():
                offered.set_result(name)
    bus = await MessageBus().connect()
    bus.export("/StatusNotifierWatcher", Panel("org.kde.StatusNotifierWatcher"))
    await bus.request_name("org.kde.StatusNotifierWatcher")
    name = await asyncio.wait_for(offered, 20)
    good(f"the icon is offered to the desktop ({name})")

    async def call(path, interface, member, signature="", *body):
        r = await bus.call(Message(destination=name, path=path, interface=interface, member=member, signature=signature, body=list(body)))
        must(r.message_type is MessageType.METHOD_RETURN, f"{member} works" + (f": {r.body}" if r.message_type is not MessageType.METHOD_RETURN else ""))
        return r.body
    seen = (await call("/StatusNotifierItem", "org.freedesktop.DBus.Properties", "GetAll", "s", "org.kde.StatusNotifierItem"))[0]
    must([len(p[2]) == p[0] * p[1] * 4 for p in seen["IconPixmap"].value] == [True, True], "it has its picture")
    must(seen["ToolTip"].value[2].startswith("Rouge"), "and says what it is: " + " / ".join(seen["ToolTip"].value[2:]))
    menu = seen["Menu"].value
    layout = (await call(menu, "com.canonical.dbusmenu", "GetLayout", "iias", 0, -1, []))[1]
    lines = {line.value[1]["label"].value: line.value[0] for line in layout[2] if "label" in line.value[1]}
    print("       its menu: " + " | ".join(lines))
    must({"Open Rouge", "Password for other devices", "Close Rouge"} <= set(lines), "its menu is complete")
    must(not json.loads(await asyncio.to_thread(ask, "/api/status"))["no_icon"], "the page leaves closing to the icon")
    await asyncio.to_thread(ask, "/api/quit", 500)
    from dbus_fast import Variant
    await call(menu, "com.canonical.dbusmenu", "Event", "isvu", lines["Close Rouge"], "clicked", Variant("i", 0), 0)
    must(await asyncio.to_thread(rouge.ended), "\"Close Rouge\" closes it")
    bus.disconnect()


def picture_search(rouge):
    """Only the way there: check_search.py does the real thing, which is 8 GB and needs the card."""
    def search(what=""):
        return json.load(urllib.request.urlopen(urllib.request.Request(URL + "/api/picture_search/" + what, headers={"X-Rouge": "1"}), timeout=30))
    must(search()["can"] and not search()["ready"], "with a card that can, the page offers picture search")
    ask("/api/picture_search/get", 403, **{"X-Rouge": "0"})
    ask("/api/picture_search/get", 401, Host=f"192.168.1.2:{PORT}")
    must(not search()["doing"], "and nobody else can start it")
    search("get")
    must(until(lambda: search()["text"].startswith("Getting Python") or search()["result"], 20), "setting it up starts")
    must(all(os.path.exists(os.path.join(rouge.library, "looks", f)) for f in ("looks_server.py", "requirements.txt", "reader_engine/viper_app.py")),
         "its programs are in their place")
    s = search("stop")
    must(not s["doing"] and s["result"] and not s["ready"], f"and it can be stopped ({s['result'] and s['result'][1]})")


def linux_without_icon(rouge):
    print("A desktop without a place for icons")
    tools, note = os.path.join(rouge.home, "tools"), os.path.join(rouge.home, "opened.txt")
    os.makedirs(tools)
    with open(os.path.join(tools, "xdg-open"), "w") as f:      # stands in for the browser
        f.write(f'#!/bin/sh\necho "$1 [$LD_LIBRARY_PATH]" > "{note}"\n')
    os.chmod(f.name, 0o755)
    shutil.copy(f.name, os.path.join(tools, "nvidia-smi"))      # and for the card's driver
    rouge.start(PATH=tools + os.pathsep + os.environ["PATH"], DISPLAY=os.environ.get("DISPLAY") or ":99")
    must(until(lambda: os.path.exists(note) and open(note).read().strip(), 20), "it opens the page")
    must(open(note).read().strip() == f"{URL} [{os.environ.get('LD_LIBRARY_PATH', '')}]", "and the browser gets its own libraries, not Rouge's")
    must(json.loads(ask("/api/status"))["no_icon"], "the page offers what the icon can't")
    picture_search(rouge)
    ask("/api/quit", 403, **{"X-Rouge": "0"})
    ask("/api/quit", 401, Host=f"192.168.1.2:{PORT}")
    ask("/api/quit")
    must(rouge.ended(), "\"Close Rouge\" on the page closes it")


def main():
    if answers():
        raise SystemExit(f"Something already answers on port {PORT}.")
    threading.Thread(target=PictureHost(("127.0.0.1", PICTURES), Picture).serve_forever, daemon=True).start()
    rouge = Rouge(sys.argv[1])
    try:
        empty_library(rouge)
        rouge.stop()
        one_set(rouge)
        if MAC:
            print("Picture search")
            if platform.machine() == "arm64" and int(platform.mac_ver()[0].split(".")[0]) >= 14:
                picture_search(rouge)
            else:
                must(not json.loads(ask("/api/picture_search"))["can"], "this Mac isn't offered what it can't do")
            mac_closing(rouge, sys.argv[2] if len(sys.argv) > 2 else "")
        elif WINDOWS:
            rouge.stop()
        else:
            print("The icon")
            asyncio.run(linux_icon(rouge))
            linux_without_icon(rouge)
        print("Everything works.")
    finally:
        if rouge.running and rouge.running.poll() is None:
            rouge.running.kill() if not WINDOWS else subprocess.run(["taskkill", "/F", "/T", "/PID", str(rouge.running.pid)], capture_output=True)
        time.sleep(1)
        shutil.rmtree(rouge.home, ignore_errors=True)


if __name__ == "__main__":
    main()
