"""Whole-set readings of the models people search for ("<name> smiling"), kept in deep.db.

looks.db knows the ~4 preview pictures of every set. deep.db knows EVERY picture of the sets that
belong to a model somebody searched for together with a look. The Looks helper queues those sets
(table todo) and starts model_reader.py, which reads them; next time the answer is instant.
"""
import contextlib
import ctypes
import gc
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import urllib.request

WINDOWS = sys.platform == "win32"
HERE = os.path.dirname(os.path.abspath(__file__))
CARD_FILE = os.path.join(HERE, "card.txt")


def _card():
    """What the models run on and how exactly they calculate, as PyTorch calls it. On a Mac card_check.py finds out what works."""
    if sys.platform != "darwin":
        return "cuda", "float16"
    try:
        with open(CARD_FILE, encoding="utf-8") as f:
            card, kind = f.read().split()
        return card, kind
    except (OSError, ValueError):
        return "mps", "float32"


CARD, KIND = _card()
TURN = threading.Lock() if CARD == "mps" else contextlib.nullcontext()      # Apple's doesn't take models from several threads at once
DEEP_DB = os.environ.get("ROUGE_DEEP_DB") or os.path.join(HERE, "deep.db")
RETRY_AFTER = 6 * 3600          # a set that wouldn't load is tried again after this long
COMFY = os.environ.get("ROUGE_COMFY") or "http://127.0.0.1:8188"      # ComfyUI shares the graphics card


_comfy_gone = 0.0               # when ComfyUI was last found closed


def has_card():
    import torch
    return CARD == "cpu" or (torch.backends.mps if CARD == "mps" else torch.cuda).is_available()


def free_card():
    """Give the card's memory back that nothing uses any more."""
    import torch
    gc.collect()
    if CARD != "cpu":
        getattr(torch, CARD).empty_cache()


def close_with_parent(note):
    """Quit, after note(), when the program that started this one is gone."""
    first = os.getppid()
    if WINDOWS:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        parent = k32.OpenProcess(0x00100000, False, first)         # may only wait for it, nothing else

    def watch():
        if not WINDOWS:                                            # there another program takes over its children
            while os.getppid() == first:
                time.sleep(1)
        elif parent:
            k32.WaitForSingleObject(parent, 0xFFFFFFFF)
        note()
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


def lock(f):
    """Lock this open file for as long as this program runs. False: another one has it."""
    try:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def comfy_busy():
    """True while ComfyUI on this PC has a job running or waiting. Closed or not installed: False."""
    global _comfy_gone
    if time.time() - _comfy_gone < 10:
        return False                # closed a moment ago; Windows is slow to say so, don't ask every time
    host, port = COMFY.split("//")[1].split(":")
    try:
        socket.create_connection((host, int(port)), timeout=0.3).close()
    except OSError:
        _comfy_gone = time.time()
        return False
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(COMFY + "/prompt", timeout=3) as r:
            return json.load(r)["exec_info"]["queue_remaining"] > 0
    except TimeoutError:
        return True                 # it is there but too busy to answer
    except (OSError, ValueError, KeyError, TypeError):
        return False                # something else lives at that address


def connect():
    db = sqlite3.connect(DEEP_DB, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS todo(tid INTEGER PRIMARY KEY, asked REAL, pos INT);
        CREATE TABLE IF NOT EXISTS done(tid INTEGER PRIMARY KEY, n INT, ok INT, at REAL);
        CREATE TABLE IF NOT EXISTS pics(id INTEGER PRIMARY KEY, tid INT, url TEXT, im TEXT, vec BLOB, tags BLOB);
        CREATE INDEX IF NOT EXISTS idx_pics_tid ON pics(tid);
        CREATE TABLE IF NOT EXISTS faces(id INTEGER PRIMARY KEY, pic INT, tid INT, data BLOB);
        CREATE INDEX IF NOT EXISTS idx_faces_tid ON faces(tid);
    """)
    if "looked" not in [c[1] for c in db.execute("PRAGMA table_info(todo)")]:
        try:                        # looked = the quick look is done, the rest of the set isn't
            db.execute("ALTER TABLE todo ADD COLUMN looked INT DEFAULT 0")
        except sqlite3.OperationalError:
            pass                    # another process just added it
    return db


def select(db, sql, tids):
    """Rows of `sql` (with {} for the set numbers), a few hundred sets at a time."""
    out = []
    for i in range(0, len(tids), 500):
        part = tids[i:i + 500]
        out += db.execute(sql.format(",".join("?" * len(part))), part).fetchall()
    return out


def finished(db, tids):
    """{set number: pictures read} for the sets that need no (more) reading for now."""
    old = time.time() - RETRY_AFTER
    return {t: n for t, n, ok, at in select(db, "SELECT tid, n, ok, at FROM done WHERE tid IN ({})", tids)
            if ok or at > old}


def queue(db, tids):
    """Put the unread ones first in line, in this order. Returns how many are left to read."""
    have = finished(db, tids)
    now = time.time()
    rows = [(t, now, i) for i, t in enumerate(tids) if t not in have]
    with db:
        db.executemany("INSERT INTO todo(tid, asked, pos, looked) VALUES(?,?,?,0) "
                       "ON CONFLICT(tid) DO UPDATE SET asked=excluded.asked, pos=excluded.pos", rows)
    return len(rows)
