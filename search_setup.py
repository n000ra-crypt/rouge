"""Setting up picture search, and reading new pictures for it, with a progress bar instead of a command window.

    Rouge.exe --get-picture-search      its own Python, the libraries and the models (about 7.5 GB) into the looks folder
    Rouge.exe --read-new-pictures       runs looks_index.py for the sets found since the last time

Each opens a small window. With --progress <file> there is no window: how far it is goes into that file, which the installer
shows, and a file <file>.stop ends it. Every download is kept or carried on when it is started again.

On a Mac and on Linux Rouge itself does both, and its page has the buttons and the progress bar (begin, now, stop).
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
HERE = LOOKS = DOWNLOADS = OWN_PYTHON = None        # Rouge's folder, the picture search's in it, and the Python that gets installed there: see use()
NO_WINDOW = 0x08000000 if WINDOWS else 0
PYTHON_ZIP = ("https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip", 10941233,
              "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0")
PYTHON_TAR = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-"
PYTHON_LINUX = (PYTHON_TAR + "x86_64-unknown-linux-gnu-install_only_stripped.tar.gz", 31647691,
                "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7")
PYTHON_MAC = (PYTHON_TAR + "aarch64-apple-darwin-install_only_stripped.tar.gz", 22986874,
              "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8")
TORCH = ("torch==2.11.0", "torchvision==0.26.0", *(() if MAC else ("--index-url", "https://download.pytorch.org/whl/cu130")))
SIGLIP = "https://huggingface.co/google/siglip2-large-patch16-384/resolve/1b426889ea62b5a72bf9839009a1b184bfc9c178/"
TAGGER = "https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3/resolve/b25b82a03f7282e41aa2f257a52c7583b710bd1c/"
# folder in looks/model, where from, {file: (bytes, SHA-256)}
MODELS = [
    ("siglip2-large-patch16-384", SIGLIP, {
        "config.json": (537, "7859ae71a2316c7104f9f64f8cf500ebaa53a7eb315ff28463422e18ce954721"),
        "preprocessor_config.json": (394, "fb2817d3523ca3b666c859f15320c7138416bc38ffc515e2963f78c868c51c90"),
        "special_tokens_map.json": (636, "baec30ea10906f16adb8c18af7a34023002c1746542612b8b41c9f09e1351351"),
        "tokenizer_config.json": (47164, "14afe629fe4959b9e0d51e1852b8d9f7ad074f90a1a7125a4fcdd17f06e78fc8"),
        "tokenizer.model": (4241003, "61a7b147390c64585d6c3543dd6fc636906c9af3865a5548f27f31aee1d4c8e2"),
        "tokenizer.json": (34363039, "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
        "model.safetensors": (3527515080, "11bdb3cf00c4dc4f87e437c9c75087ca16fa21aea437b3576c103670ee3c73be"),
    }),
    ("wd-eva02-large-tagger-v3", TAGGER, {
        "config.json": (634, "1db05aefb1a245533818e33bea22852300ac647a64636854095d1a313cd2e9dc"),
        "selected_tags.csv": (308468, "298633d94d0031d2081c0893f29c82eab7f0df00b08483ba8f29d1e979441217"),
        "model.safetensors": (1260796004, "74f05b0aad869d9f91fbc597bc8d157d98abdead573d5c23509a195dbb8a7ef5"),
    }),
    ("faces", "https://huggingface.co/Bingsu/adetailer/resolve/53cc19de382014514d9d4038601d261a7faa9b7b/", {
        "face_yolov8m.pt": (52026019, "717923c19b3f4bbf5250b728f1fa6b2cb72a33aed1d236ea9caf0e21ad943e5f"),
    }),
    ("faces", "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/", {
        "face_landmarker.task": (3758596, "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    }),
    ("faces", "https://github.com/HSE-asavchenko/face-emotion-recognition/raw/main/models/affectnet_emotions/onnx/", {
        "enet_b0_8_va_mtl.onnx": (16049834, "c43e056ad388d4a8dc911832b8291435b2af537f967e5870ebd731574ec7e812"),
    }),
]
# how much of the bar each part takes: its download in MB
PYTHON_MB, TORCH_MB, LIBRARIES_MB = (15, 1925, 600) if WINDOWS else (23, 105, 235) if MAC else (32, 2750, 520)   # Linux: NVIDIA's part comes along
ROOM = 9e9 if WINDOWS else 12e9 if MAC else 20e9        # free space it asks for before it starts
MODELS_MB = sum(size for _, _, files in MODELS for size, _ in files.values()) / 1e6
ALL_MB = PYTHON_MB + TORCH_MB + LIBRARIES_MB + MODELS_MB
DETAILS = f"The details are in {os.path.join('looks', 'setup.log')}."


def use(here):
    """Rouge's folder, where its library is too."""
    global HERE, LOOKS, DOWNLOADS, OWN_PYTHON
    HERE, LOOKS = here, os.path.join(here, "looks")
    DOWNLOADS = os.path.join(LOOKS, "downloads")
    OWN_PYTHON = os.path.join(LOOKS, "python", *(["python.exe"] if WINDOWS else ["bin", "python3"]))


class Stopped(Exception):
    """The user chose to stop."""


class Problem(Exception):
    """Something the user should read, in plain words."""


class Failed(Problem):
    """A program this started didn't end well."""

    def __str__(self):
        return ("A part of picture search couldn't be installed. Check the internet connection and start this again. "
                + DETAILS)


class Job:
    """What the work reports to: a line of text and how full the bar is (None = moving, no end known)."""

    def __init__(self):
        self.text, self.share, self.stop, self.result = "Starting...", None, False, None

    def say(self, text, share=None):
        if self.stop:
            raise Stopped
        self.text, self.share = text, share

    def run(self, work):
        """work(self), with every ending turned into result = (went well, sentence)."""
        try:
            self.result = True, work(self)
        except Stopped:
            self.result = False, "Stopped. Next time it carries on from here."
        except Problem as e:
            self.result = False, str(e)
        except OSError as e:
            note(f"{type(e).__name__}: {e}")
            self.result = False, ("The disk is full. Make some room and start this again." if e.errno == 28 else
                                  "The download was cut off. Check the internet connection and start this again: it carries on from here.")
        except Exception as e:  # noqa: BLE001
            note(f"{type(e).__name__}: {e}")
            self.result = False, "Something went wrong. " + DETAILS


def note(line):
    with open(os.path.join(LOOKS, "setup.log"), "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + line.rstrip() + "\n")


# ---------------------------------------------------------------- downloading
def fingerprint(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(job, url, path, size, sha, progress):
    """One file, checked; what is there already is kept, half a file is carried on. progress(MB so far)."""
    if os.path.exists(path) and os.path.getsize(path) == size and fingerprint(path) == sha:
        return progress(size / 1e6)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part, error = path + ".part", None
    for turn in range(6):
        for _ in range(turn * 6):
            job.say(job.text, job.share)
            time.sleep(0.5)
        try:
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if have < size:
                ask = urllib.request.Request(url, headers={"User-Agent": "Rouge-setup", **({"Range": f"bytes={have}-"} if have else {})})
                with urllib.request.urlopen(ask, timeout=60) as r, open(part, "ab" if r.status == 206 else "wb") as f:
                    have = have if r.status == 206 else 0
                    while block := r.read(1 << 18):
                        f.write(block)
                        have += len(block)
                        progress(have / 1e6)
            if have >= size:
                if fingerprint(part) == sha:
                    return os.replace(part, path)
                os.remove(part)                         # damaged on the way: once more from zero
        except OSError as e:                            # the network's errors too
            if e.errno == 28:
                raise
            error = e
            note(f"{url}: {type(e).__name__}: {e}")
    raise error or Problem(f"{os.path.basename(path)} arrived damaged several times. Please try again later.")


def surroundings():
    """What the programs started here find around them. Linux: the list of trusted sites, which every system keeps elsewhere, and
    room for the downloads on the disk, as the usual place for them is often in memory."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    if not WINDOWS:
        trusted = os.path.join(LOOKS, "python", "lib", "python3.13", "site-packages", "certifi", "cacert.pem")
        if os.path.exists(trusted):
            env["SSL_CERT_FILE"] = trusted
        if os.path.isdir(DOWNLOADS):
            env.update(TMPDIR=DOWNLOADS, PIP_CACHE_DIR=os.path.join(DOWNLOADS, "kept"))
    return env


def lines_of(job, *cmd):
    """Run a program without a window; its output line by line. Ends it when the user stops. Raises Failed if it goes wrong."""
    p = subprocess.Popen(cmd, cwd=LOOKS, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", creationflags=NO_WINDOW, env=surroundings())

    def watch():
        while p.poll() is None:
            if job.stop:
                p.kill()
            time.sleep(0.3)
    threading.Thread(target=watch, daemon=True).start()
    try:
        yield from p.stdout
        p.wait()
    finally:
        if p.poll() is None:
            p.kill()
    if job.stop:
        raise Stopped
    if p.returncode:
        raise Failed


def pip(job, what, before, mb, *args):
    """pip install, on the bar's stretch from `before` that is `mb` long."""
    job.say(f"Getting {what}...", before / ALL_MB)
    whole = last = 0                                    # bytes of the finished files / of the one coming in now
    for line in lines_of(job, OWN_PYTHON, "-m", "pip", "install", "--no-input", "--disable-pip-version-check",
                         "--no-warn-script-location", "--progress-bar", "raw", *args):
        got = re.match(r"Progress (\d+) of (\d+)", line)
        if got:
            now, size = map(int, got.groups())
            if now < last:
                whole += last
            last = now
            so_far = min((whole + now) / 1e6, mb)
            job.say(f"Getting {what}: {so_far:,.0f} of about {mb:,} MB", (before + so_far) / ALL_MB)
        else:
            note(line)
            if line.startswith("Installing collected"):
                job.say(f"Installing {what}. This can take a few minutes...", (before + mb) / ALL_MB)


# ---------------------------------------------------------------- the two jobs
def has_card():
    """A Mac with Apple's chip and macOS 14 or newer, or an NVIDIA graphics card with its driver, which brings nvidia-smi along."""
    if MAC:
        return platform.machine() == "arm64" and int(platform.mac_ver()[0].split(".")[0] or 0) >= 14
    return os.path.exists(os.path.join(os.environ["SystemRoot"], "System32", "nvidia-smi.exe")) if WINDOWS else bool(shutil.which("nvidia-smi"))


def get_python(job):
    """A Python of its own, with pip."""
    folder, pack = os.path.join(LOOKS, "python"), os.path.join(LOOKS, "python.zip" if WINDOWS else "python.tar.gz")
    if not os.path.exists(OWN_PYTHON):
        url, *check = PYTHON_ZIP if WINDOWS else PYTHON_MAC if MAC else PYTHON_LINUX
        job.say("Getting Python...", 0)
        download(job, url, pack, *check, lambda mb: job.say("Getting Python...", mb / ALL_MB))
        if WINDOWS:
            with zipfile.ZipFile(pack) as z:
                z.extractall(folder)
        else:                                           # it has a folder "python" in it, which only gets its place when it is complete
            shutil.rmtree(folder + ".new", ignore_errors=True)
            with tarfile.open(pack) as t:
                t.extractall(folder + ".new", filter="data")
            os.rename(os.path.join(folder + ".new", "python"), folder)
            os.rmdir(folder + ".new")
        os.remove(pack)
    if not WINDOWS:                                     # that one has pip already
        return
    with open(os.path.join(folder, "python313._pth"), "w") as f:       # lets this Python use what is installed below
        f.write("python313.zip\n.\nimport site\n")
    if not os.path.exists(os.path.join(folder, "Lib", "site-packages", "pip")):
        helper = os.path.join(folder, "get-pip.py")
        with urllib.request.urlopen("https://bootstrap.pypa.io/get-pip.py", timeout=60) as r, open(helper, "wb") as f:
            shutil.copyfileobj(r, f)
        for line in lines_of(job, OWN_PYTHON, helper, "--no-warn-script-location"):
            note(line)


def try_parts(job):
    """Load everything once. On Linux the libraries need a few files every desktop normally has: say which one is missing."""
    if MAC:
        job.say("Trying out what this Mac's chip does best. This can take a few minutes...", 1)
        for line in lines_of(job, OWN_PYTHON, "card_check.py"):
            note(line)
    job.say("Trying everything out...", 1)
    last = []
    try:
        for line in lines_of(job, OWN_PYTHON, "-c", "import sys; sys.path.insert(0, '.'); import faces, tagger; faces.FaceReader()"):
            note(line)
            last = last[-30:] + [line]
    except Failed:
        missing = re.findall(r"(lib[\w.+-]+?\.so[.\d]*): cannot open", "".join(last))      # the last one ended it; others may be warnings
        if not missing:
            raise
        package = {"libGL.so.1": "libgl1", "libEGL.so.1": "libegl1", "libGLESv2.so.2": "libgles2"}.get(missing[-1])
        raise Problem(f"Everything is downloaded, but this Linux doesn't have {missing[-1]}, which picture search needs. Install it"
                      + (f" (on Ubuntu, Debian and Mint the package is called {package})" if package else "") + ", then start this again.") from None


def get_picture_search(job):
    if not has_card():
        raise Problem("Picture search needs a Mac with Apple's chip and macOS 14 or newer. Rouge itself works without it." if MAC else
                      "Picture search needs an NVIDIA graphics card with its driver, and this PC doesn't seem to have one. "
                      "Rouge itself works without it.")
    folder = os.path.dirname(OWN_PYTHON)
    if not os.path.exists(os.path.join(folder, "ready")):
        if shutil.disk_usage(LOOKS).free < ROOM and not os.path.exists(OWN_PYTHON):
            raise Problem("There isn't enough free space on this disk for picture search. Make some room and start this again.")
        get_python(job)
        if not WINDOWS:
            os.makedirs(DOWNLOADS, exist_ok=True)
        pip(job, "PyTorch", PYTHON_MB, TORCH_MB, *TORCH)
        pip(job, "the other libraries", PYTHON_MB + TORCH_MB, LIBRARIES_MB, "-r", "requirements.txt")
        open(os.path.join(folder, "ready"), "w").close()
        shutil.rmtree(DOWNLOADS, ignore_errors=True)
    before = done = PYTHON_MB + TORCH_MB + LIBRARIES_MB
    for name, base, files in MODELS:
        for file, (size, sha) in files.items():
            download(job, base + file, os.path.join(LOOKS, "model", name, file), size, sha,
                     lambda mb: job.say(f"Getting the models: {done - before + mb:,.0f} of {MODELS_MB:,.0f} MB", (done + mb) / ALL_MB))
            done += size / 1e6
    job.say("Trying the graphics card...", 1)
    try:
        see = "torch.backends.mps.is_available()" if MAC else "torch.cuda.is_available()"
        for line in lines_of(job, OWN_PYTHON, "-c", f"import torch, sys; sys.exit(not {see})"):
            note(line)
    except Failed:
        raise Problem(f"Everything is downloaded, but the graphics card can't be used yet. Updating {'macOS' if MAC else 'the NVIDIA driver'} "
                      "usually helps; then start this again.") from None
    if not WINDOWS:
        try_parts(job)
    with open(os.path.join(LOOKS, "python.txt"), "w", encoding="utf-8") as f:
        f.write(os.path.join(folder, "pythonw.exe") if WINDOWS else OWN_PYTHON)
    return ("Picture search is ready. If Rouge is open, close it and open it again." if WINDOWS else
            "Picture search is ready. Now let it read your pictures once.")


def read_new_pictures(job):
    if not os.path.exists(OWN_PYTHON) or not os.path.exists(os.path.join(LOOKS, "python.txt")):
        raise Problem("Picture search isn't set up yet. Choose \"Finish setting up picture search\" in the Start menu first.")
    if not os.path.exists(os.path.join(HERE, "index.db")):
        raise Problem("Rouge hasn't found any sets yet. Open Rouge, let it run for a while, then come back.")
    job.say("Looking for new pictures...")
    last = []
    try:
        for line in lines_of(job, OWN_PYTHON, "looks_index.py", "--thumb-faces"):
            last = last[-20:] + [line]
            got = re.match(r"([\d,]+)/([\d,]+) sets, .*?about ([\d.]+) h left", line)
            if got:
                done, total = (int(n.replace(",", "")) for n in got.groups()[:2])
                minutes = float(got[3]) * 60
                left = (f"about {minutes / 60:.0f} hours left" if minutes > 90 else f"about {minutes:.0f} minutes left" if minutes >= 1.5
                        else "about a minute left" if done < total else "almost done")
                job.say(f"Read {done:,} of {total:,} sets, {left}", done / total)
    except Failed:
        note("".join(last))
        raise Problem("Reading the pictures stopped because of an error. What was read is kept, so you can start this again. "
                      + DETAILS) from None
    return "All pictures are read. Picture search can find them now."


# ---------------------------------------------------------------- Mac and Linux: part of Rouge itself, shown on its page
_doing, _job = "", None                 # "get" or "read", and how far it is


def ready():
    return os.path.exists(os.path.join(LOOKS, "python.txt"))


def unpack(bundle):
    """The picture search's programs, out of the app: they run with another Python, next to what they write."""
    shutil.copytree(os.path.join(bundle, "looks"), LOOKS, dirs_exist_ok=True)


def now():
    """For the page. `can`: this computer has the graphics card for it. `result`: how the last job ended, (went well, sentence)."""
    job = _job
    busy = job is not None and job.result is None
    return {"can": has_card(), "with": "this Mac's own chip" if MAC else "its NVIDIA card", "gb": round(ALL_MB / 1000), "room": round(ROOM / 1e9),
            "ready": ready(), "doing": _doing if busy else "", "text": job.text if busy else "",
            "share": job.share if busy else None, "result": job.result if job and not busy else None}


def begin(what, bundle, after):
    """Start "get" or "read", unless something is running. after() is called when it went well."""
    global _doing, _job
    if _job is not None and _job.result is None:
        return
    os.makedirs(LOOKS, exist_ok=True)
    job = Job()
    work = {"get": get_picture_search, "read": read_new_pictures}[what]

    def all_of_it(job):
        awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())]) if MAC else None     # or a Mac falls asleep in the middle
        try:
            if bundle:
                unpack(bundle)
            sentence = work(job)
        finally:
            if awake:
                awake.terminate()
        after()
        return sentence
    _doing, _job = what, job
    threading.Thread(target=job.run, args=(all_of_it,), daemon=True).start()


def stop():
    """End what is running, and wait until it has."""
    job = _job
    if job is not None:
        job.stop = True
        until = time.time() + 5
        while job.result is None and time.time() < until:
            time.sleep(0.1)


# ---------------------------------------------------------------- Windows: a window of its own, or the installer's
def in_file(job, path):
    """For the installer: "<0-1000 or -1> <text>" while it runs, then "done <text>" or "failed <text>"."""
    def write(line):
        try:
            with open(path + ".new", "w", encoding="utf-8-sig") as f:
                f.write(line)
            os.replace(path + ".new", path)
        except OSError:                                 # being read just now
            return False
        return True
    while not job.result:
        write(f"{-1 if job.share is None else round(job.share * 1000)} {job.text}")
        job.stop = job.stop or os.path.exists(path + ".stop")
        time.sleep(0.25)
    while not write(f"{'done' if job.result[0] else 'failed'} {job.result[1]}"):
        time.sleep(0.1)


BLACK, TRACK, BONE, DIM, RED, RED_HI = "#0c0908", "#2c2620", "#f2e9df", "#b3a599", "#b8132f", "#e0213f"    # as in ui.html


def in_window(job, title, icon):
    """A small window in Rouge's look: what it's doing, a red bar and one button."""
    import ctypes
    import tkinter as tk
    from tkinter import font
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except OSError:
        pass
    top = tk.Tk()
    top.withdraw()
    top.title("Rouge")
    top.iconbitmap(default=icon)
    top.resizable(False, False)
    top.configure(bg=BLACK)
    here, grow = set(font.families()), top.winfo_fpixels("1i") / 96

    def px(n):
        return round(n * grow)

    def face(*names):
        return next((n for n in names if n in here), "Segoe UI")
    body = face("Clash Display", "Segoe UI Variable Display")
    wide = px(460)
    box = tk.Frame(top, bg=BLACK, padx=px(30), pady=px(26))
    box.pack()
    tk.Label(box, text=title, bg=BLACK, fg=BONE, font=(face("Clash Display Extralight", "Segoe UI Variable Display Light", "Segoe UI Light"), 20),
             bd=0, padx=0).pack(anchor="w")
    text = tk.Label(box, bg=BLACK, fg=DIM, font=(body, 11), wraplength=wide, justify="left", anchor="nw", height=3, bd=0, padx=0)
    text.pack(anchor="w", fill="x", pady=(px(10), px(6)))
    bar = tk.Canvas(box, width=wide, height=px(6), bg=TRACK, highlightthickness=0)
    bar.pack()
    full = bar.create_rectangle(0, 0, 0, px(6), fill=RED, width=0)
    button = tk.Button(box, text="STOP", command=lambda: end(), bg=RED, fg="white", activebackground=RED_HI, activeforeground="white",
                       disabledforeground=DIM, font=(body, 9, "bold"), relief="flat", bd=0, padx=px(26), pady=px(9), cursor="hand2")
    button.pack(anchor="e", pady=(px(24), 0))
    button.bind("<Enter>", lambda _: button.configure(bg=RED_HI))
    button.bind("<Leave>", lambda _: button.configure(bg=RED))
    beat = 0

    def end():
        if job.result:
            return top.destroy()
        job.stop = True
        button["state"] = "disabled"

    def refresh():
        nonlocal beat
        beat += 1
        left, right = 0, wide
        if job.result:
            text["text"], button["text"], button["state"] = job.result[1], "CLOSE", "normal"
            right = wide if job.result[0] else 0
        else:
            text["text"] = "Stopping..." if job.stop else job.text
            if job.share is None:                       # no end known: a piece that keeps moving along
                left = (beat * px(9)) % (wide + px(120)) - px(120)
                right = left + px(120)
            else:
                right = wide * job.share
            top.after(40 if job.share is None else 200, refresh)
        bar.coords(full, left, 0, right, px(6))
    top.protocol("WM_DELETE_WINDOW", end)
    top.bind("<Escape>", lambda _: end())
    refresh()
    top.update_idletasks()
    top.geometry(f"+{(top.winfo_screenwidth() - top.winfo_reqwidth()) // 2}+{(top.winfo_screenheight() - top.winfo_reqheight()) // 3}")
    for what, value in ((20, 1), (35, 0x08090C)):       # a dark title bar, in Rouge's black where Windows can (11)
        number = ctypes.c_int(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(top.wm_frame(), 16)), what, ctypes.byref(number), 4)
    top.deiconify()
    top.mainloop()


def main(first_copy, icon):
    reading = "--read-new-pictures" in sys.argv
    if not first_copy("RougeReadPictures" if reading else "RougeSearchSetup"):
        return
    os.makedirs(LOOKS, exist_ok=True)
    job = Job()
    threading.Thread(target=job.run, args=(read_new_pictures if reading else get_picture_search,), daemon=True).start()
    if "--progress" in sys.argv:
        in_file(job, sys.argv[sys.argv.index("--progress") + 1])
    else:
        in_window(job, "Reading new pictures" if reading else "Setting up picture search", icon)
