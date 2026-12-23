"""Rouge's picture search - step 1: give every set a picture fingerprint.

Reads the saved preview links of every photo set from Rouge's index.db (read-only, never
asks the forum's feed for anything), downloads those small pictures, and stores one
fingerprint per picture in looks.db. Needs an NVIDIA graphics card, or a Mac with Apple's chip.

Also reads the faces in those pictures (faces.py: emotions, eyes, mouth, gaze, head angle) for
the expression search. Sets fingerprinted before faces existed get a faces-only pass (their
pictures are downloaded again, nothing else changes).

Stop it any time (close the window, or create a file named stop.txt next to this script).
Run it again later and it carries on, and also picks up sets the crawler found since.
Prints counts only: never titles or links.
"""
import argparse
import hashlib
from collections import deque
import io
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import json
import torch
from PIL import Image
from transformers import AutoModel, AutoProcessor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # -I leaves this folder out
import deep_store as D  # noqa: E402
import faces as F  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "model", "siglip2-large-patch16-384")
STOP_FILE = os.path.join(HERE, "stop.txt")
DOWNLOADERS = 48         # pictures downloaded at once, over all sites (each site has its own cap below)
AHEAD = 6                # rounds downloaded ahead while the graphics card works on the current one
# Never more than this many downloads at once from one site, so no site gets pushed harder than
# the single 24-download run that fingerprinted the library before (imx.to had ~14 of those 24).
SITE_CAP = {"imx.to": 16, "vipr.im": 10, "pixhost.to": 6}
OTHER_SITE_CAP = 4
# Picture hosts found dead on 2026-12-18 (refused, "not found", or a stand-in picture for
# everything): their pictures count as broken without asking them at all.
DEAD_SITES = {"acidimg.cc", "imgtaxi.com", "picz.site", "imgproof.net", "imgspice.com",
              "imgclick.net", "imgbabes.com", "imagezilla.net"}
SETS_PER_ROUND = 64      # sets fetched + fingerprinted per round
BATCH = 32               # pictures per graphics-card pass (small, so it fits next to a loaded Qwen)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
IMAGE_STARTS = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF")   # jpeg, png, gif, webp
LOCK_FILE = os.path.join(HERE, "running.lock")


LOG_FILE = os.path.join(HERE, "looks_index.log")
_print = print


def print(*a, **k):                 # noqa: A001 - every progress line also goes to looks_index.log
    _print(*a, **k)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M  ") + " ".join(str(x) for x in a) + "\n")
    except OSError:
        pass


def take_lock():
    """Only one copy at a time (the sign-in one and a double-clicked one would do the same sets twice)."""
    f = open(LOCK_FILE, "a+")
    if not D.lock(f):
        print("Already running in another window - nothing to do here.", flush=True)
        sys.exit(3)
    return f          # keep it open: the lock lasts until this Python exits


def open_looks_db(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=30000")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sets(tid INTEGER PRIMARY KEY, n INT, at REAL);
        CREATE TABLE IF NOT EXISTS pics(id INTEGER PRIMARY KEY, tid INT, url TEXT, vec BLOB);
        CREATE INDEX IF NOT EXISTS idx_pics_tid ON pics(tid);
        CREATE TABLE IF NOT EXISTS face_sets(tid INTEGER PRIMARY KEY, n INT, at REAL);
        CREATE TABLE IF NOT EXISTS faces(id INTEGER PRIMARY KEY, pic INT, tid INT, k INT, data BLOB);
        CREATE INDEX IF NOT EXISTS idx_faces_tid ON faces(tid);
    """)
    return db


def faces_to_do(looks):
    """[(tid, [(pic id, link)])] of fingerprinted sets whose faces haven't been read, newest first."""
    rows = looks.execute("SELECT p.tid, p.id, p.url FROM pics p JOIN sets s ON s.tid = p.tid "
                         "WHERE p.tid NOT IN (SELECT tid FROM face_sets) ORDER BY p.tid DESC, p.id").fetchall()
    out = {}
    for tid, pid, url in rows:
        out.setdefault(tid, []).append((pid, url))
    return list(out.items())


def sets_to_do(viper_db, looks, retry_empty):
    """[(tid, [preview links])], newest set first, skipping sets already done."""
    done = {r[0] for r in looks.execute(
        "SELECT tid FROM sets WHERE n > 0" if retry_empty else "SELECT tid FROM sets")}
    src = sqlite3.connect(f"file:{viper_db}?mode=ro", uri=True)
    out = []
    for tid, previews in src.execute(
            "SELECT tid, previews FROM threads WHERE COALESCE(kind,'photo') != 'video' "
            "AND previews != '' ORDER BY tid DESC"):
        if tid in done:
            continue
        try:
            links = [u for u in json.loads(previews) if isinstance(u, str) and u.startswith("http")]
        except ValueError:
            links = []
        if links:
            out.append((tid, links))
    src.close()
    return out


TRY_AGAIN = "try again"   # a download that failed for a passing reason (busy host, dropped connection)
import threading                     # noqa: E402
import urllib.parse                  # noqa: E402

_site_lock = threading.Lock()
_site_gate = {}                      # site -> semaphore (its download cap)
_site_rest = {}                      # site -> [resting until (time), next rest length (s)]


def site_of(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return ".".join(host.split(".")[-2:])


def _gate(site):
    with _site_lock:
        if site not in _site_gate:
            _site_gate[site] = threading.BoundedSemaphore(SITE_CAP.get(site, OTHER_SITE_CAP))
            _site_rest[site] = [0.0, 60.0]
        return _site_gate[site], _site_rest[site]


STAND_INS = ("6a9e076e", "a79c472b", "9a238bfd", "bf52db1e", "db6a8398", "11f1e594", "945177fe", "e5f985d2", "20002faf", "34da5fd9")   # hosts' "removed" pictures (see viper_app.py)


def download(url):
    """Picture bytes → PIL image; None if the picture is gone for good (dead link, web page,
    removed-picture stub...); TRY_AGAIN if it failed for a passing reason."""
    site = site_of(url)
    if site in DEAD_SITES:
        return None
    gate, rest = _gate(site)
    with gate:                                       # this site's cap
        while time.time() < rest[0]:                 # the site asked us to slow down: wait it out
            time.sleep(min(5.0, rest[0] - time.time()) + 0.1)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://imx.to/"})
            with urllib.request.urlopen(req, timeout=6) as r:   # unresponsive pictures count as broken
                data = r.read()
            rest[1] = 60.0                           # it answered normally: no more caution needed
        except urllib.error.HTTPError as e:
            if e.code in (429, 503, 509):            # "too many requests" / "busy": rest this site
                with _site_lock:
                    if time.time() >= rest[0]:
                        rest[0] = time.time() + rest[1]
                        print(f"{site} asked us to slow down - resting it {rest[1]:.0f} s", flush=True)
                        rest[1] = min(600.0, rest[1] * 2)
            return None if e.code in (404, 410) else TRY_AGAIN
        except Exception:  # noqa: BLE001 - timeouts, refused or dropped connections
            return TRY_AGAIN
    if len(data) < 2000 or not data.startswith(IMAGE_STARTS):
        return None
    if len(data) < 400000 and hashlib.sha1(data).hexdigest()[:8] in STAND_INS:   # host's "removed" picture
        return None
    try:
        return Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001 - broken picture file
        return None


def no_click_select():
    """A click in this window would freeze the whole run (Windows text-selection mode): turn that off."""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)
        m = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(m)):
            k.SetConsoleMode(h, (m.value & ~0x40) | 0x80)
    except Exception:  # noqa: BLE001
        pass


def main():
    no_click_select()
    ap = argparse.ArgumentParser()
    ap.add_argument("--viper-db", default=os.path.join(os.path.dirname(HERE), "index.db"))
    ap.add_argument("--looks-db", default=os.path.join(HERE, "looks.db"))
    ap.add_argument("--limit", type=int, default=0, help="stop after this many sets (0 = all)")
    ap.add_argument("--retry-empty", action="store_true", help="try again sets where no picture loaded")
    ap.add_argument("--downloaders", type=int, default=DOWNLOADERS, help="pictures downloaded at once")
    ap.add_argument("--no-faces", action="store_true", help="fingerprints only, don't read faces (now the default)")
    ap.add_argument("--thumb-faces", action="store_true",
                    help="also read faces on the small previews (old way; faces_full.py reads them at full size)")
    a = ap.parse_args()
    a.no_faces = not a.thumb_faces      # 12-19: faces come from faces_full.py (full-size pictures)

    if not D.has_card():
        sys.exit("No graphics card visible to this Python. It needs PyTorch with CUDA (on a Mac: with MPS).")
    lock = take_lock()  # noqa: F841 - held until exit
    looks = open_looks_db(a.looks_db)
    todo = [(tid, links, None) for tid, links in sets_to_do(a.viper_db, looks, a.retry_empty)]
    if not a.no_faces:          # then the sets fingerprinted before faces existed
        todo += [(tid, [u for _, u in pics], [i for i, _ in pics]) for tid, pics in faces_to_do(looks)]
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo):,} sets to do ({sum(t[2] is not None for t in todo):,} of them faces only)", flush=True)
    if not todo:
        print("finished", flush=True)
        return

    proc = AutoProcessor.from_pretrained(MODEL_DIR, backend="torchvision")   # the faster picture resizer
    model = AutoModel.from_pretrained(MODEL_DIR, dtype=torch.float16)
    model.text_model = None           # only the picture side is needed here
    model = model.to(D.CARD, getattr(torch, D.KIND)).eval()
    reader = None if a.no_faces else F.FaceReader()

    start, done_sets, done_pics, bad_rounds = time.time(), 0, 0, 0
    T = dict.fromkeys(['wait for downloads', 'fingerprints', 'faces', 'saving'], 0.0)
    pool = ThreadPoolExecutor(a.downloaders)
    rounds = [todo[k:k + SETS_PER_ROUND] for k in range(0, len(todo), SETS_PER_ROUND)]

    def fetch(chunk):                              # start downloading one round in the background
        jobs = [(tid, url) for tid, links, _ in chunk for url in links]
        return chunk, jobs, [pool.submit(download, u) for _, u in jobs]

    # Downloads run ahead of the graphics card: while it fingerprints one round, the next
    # AHEAD rounds are already coming in, so it never sits waiting for the network.
    pending = deque(fetch(r) for r in rounds[:AHEAD])
    nxt = AHEAD
    i = 0
    while pending:
        if os.path.exists(STOP_FILE):
            print("stop.txt found - stopping. Delete it before the next run.", flush=True)
            pool.shutdown(wait=False, cancel_futures=True)
            sys.exit(2)
        chunk, jobs, futs = pending.popleft()
        if nxt < len(rounds):
            pending.append(fetch(rounds[nxt])); nxt += 1
        t_a = time.time()
        pictures = [f.result() for f in futs]
        T['wait for downloads'] += time.time() - t_a
        got = [(tid, url, im) for (tid, url), im in zip(jobs, pictures) if im is not None and im is not TRY_AGAIN]
        passing = sum(im is TRY_AGAIN for im in pictures)

        # Pause only when almost nothing loads (offline, or the hosts are blocking us). Pictures that
        # time out or fail in an otherwise normal round count as broken: the set is saved without them.
        if passing > len(jobs) * 0.5:        # most failed for a passing reason (gone-for-good ones don't count)
            bad_rounds += 1
            wait = min(600, 60 * bad_rounds)
            print(f"only {len(got)}/{len(jobs)} pictures loaded ({passing} may work later) - waiting {wait} s", flush=True)
            time.sleep(wait)
            if bad_rounds < 5:
                for _, _, f in pending:            # drop what was fetched during the trouble
                    for x in f: x.cancel()
                pending = deque(fetch(c) for c, _, _ in [(chunk, None, None)] + list(pending))
                continue                           # same round again
        bad_rounds = 0

        faces_only = {tid: dict(zip(links, ids)) for tid, links, ids in chunk if ids is not None}
        new = [g for g in got if g[0] not in faces_only]
        t_a = time.time()
        rows = []
        with torch.no_grad():
            for k in range(0, len(new), BATCH):
                part = new[k:k + BATCH]
                inp = proc(images=[im for _, _, im in part], return_tensors="pt").to(D.CARD, getattr(torch, D.KIND))
                v = model.get_image_features(**inp)
                v = getattr(v, "pooler_output", v)          # transformers 5 wraps the numbers
                v = (v / v.norm(dim=-1, keepdim=True)).cpu().numpy().astype("float16")
                rows += [(tid, url, v[j].tobytes()) for j, (tid, url, _) in enumerate(part)]
        T['fingerprints'] += time.time() - t_a; t_a = time.time()
        found = []                                # faces in every loaded picture: [(tid, url, [faces])]
        if reader is not None:
            for k in range(0, len(got), BATCH):
                part = got[k:k + BATCH]
                found += [(tid, url, fs) for (tid, url, _), fs in zip(part, reader.read([im for _, _, im in part]))]
        T['faces'] += time.time() - t_a; t_a = time.time()
        counts = {}
        for tid, _, _ in rows:
            counts[tid] = counts.get(tid, 0) + 1
        with looks:                               # one transaction per round
            for tid, _, ids in chunk:
                if ids is None:
                    looks.execute("DELETE FROM pics WHERE tid=?", (tid,))
                looks.execute("DELETE FROM faces WHERE tid=?", (tid,))
            ids_of = {}
            for tid, url, vec in rows:
                ids_of[(tid, url)] = looks.execute("INSERT INTO pics(tid, url, vec) VALUES(?,?,?)",
                                                   (tid, url, vec)).lastrowid
            for tid, links in faces_only.items():
                for url, pid in links.items():
                    ids_of[(tid, url)] = pid
            nface = {}
            for tid, url, fs in found:
                pid = ids_of.get((tid, url))
                if pid is None:
                    continue
                for k, f in enumerate(fs):
                    looks.execute("INSERT INTO faces(pic, tid, k, data) VALUES(?,?,?,?)", (pid, tid, k, F.pack(f)))
                    nface[tid] = nface.get(tid, 0) + 1
            looks.executemany("INSERT OR REPLACE INTO sets(tid, n, at) VALUES(?,?,?)",
                              [(tid, counts.get(tid, 0), time.time()) for tid, _, ids in chunk if ids is None])
            if reader is not None:
                looks.executemany("INSERT OR REPLACE INTO face_sets(tid, n, at) VALUES(?,?,?)",
                                  [(tid, nface.get(tid, 0), time.time()) for tid, _, _ in chunk])
        T['saving'] += time.time() - t_a
        i += len(chunk)
        done_sets += len(chunk)
        done_pics += len(got)
        if done_sets % (SETS_PER_ROUND * 5) == 0 or i >= len(todo):
            secs = time.time() - start
            left = (len(todo) - i) / max(done_sets / secs, 1e-9)
            print(f"{done_sets:,}/{len(todo):,} sets, {done_pics:,} pictures, "
                  f"{done_pics / secs:.0f} pictures/s, about {left / 3600:.1f} h left  |  time: "
                  + ", ".join(f"{k} {100 * v / secs:.0f}%" for k, v in T.items()), flush=True)
    pool.shutdown(wait=False, cancel_futures=True)
    print("finished", flush=True)


if __name__ == "__main__":
    main()
