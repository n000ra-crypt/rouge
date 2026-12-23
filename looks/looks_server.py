"""Rouge's picture search - step 2: answer "which sets look like <words>?".

Runs in the background on http://127.0.0.1:8643 (processor only, no graphics card), using the
fingerprints looks_index.py stored in looks.db.

  GET /search?q=blue+hair&strict=2&limit=500
      -> {"sets":     [{"tid": 123, "score": 0.41, "url": "<best matching preview>"}, ...],
          "pictures": [{"tid": 123, "score": 0.41, "url": "..."}, ...]}
      strict: 1 = loose, 2 = normal (default), 3 = strict. Best match first.
  POST /search  body {"q": "blue dress", "tids": [123, 456, ...], "limit": 500}
      -> same answer, but only those sets are looked at (e.g. every set of one person), and
         all of them come back ranked best first: no strictness cut-off, since the name
         already narrowed things down. Add "strict": 1-3 to get only the pictures that really
         match, with the same cut-offs as GET /search. With "strict", every picture of those sets
         that model_reader.py has read (deep.db) takes part, not just the previews; "read": true
         also has the unread ones read now. "read" in the answer: {"key", "total", "done", ...}.
  GET /reading?key=<key> -> {"total": 40, "done": 12, "pictures": 1890, "running": true, "paused": false}
  GET /status -> {"ready": true, "pictures": 812345, "sets": 210000, "faces": ..., "face_sets": ...}

Tag words (tagger.py: "sunglasses", "red dress", "ponytail", "bikini"...) are matched against the
tags the catalogue stored: a picture tagged with every one of them counts as a match too (ranked
first, by how sure the tagger was), on top of the whole-picture matches. Small things a whole-
picture fingerprint barely registers (sunglasses, a hat) come through this way.

Face words (faces.py: "laughing", "eyes closed", "looking at camera"...) in either search are
matched against the face readings looks_index.py stored; the other words still go to the picture
fingerprints, and a picture must satisfy both ("laughing red dress").

  POST /setfaces  body {"srcs": ["/img?...", ...]}  (the set's pictures, as Rouge serves them)
      -> {"job": "<id>", "total": 120}   starts reading the faces in those pictures (graphics card),
         fetched from Rouge on 127.0.0.1:8642. Called from Rouge's page (cross-origin allowed for it).
  GET /setfaces?job=<id>&q=eyes+closed
      -> {"total": 120, "done": 64, "words": ["eyes closed"], "scores": [0.93, 0, null, ...]}
         null = not read yet; a picture's score is its best face.

Picks up new fingerprints by itself every 10 minutes. Prints counts only.

Memory: only the words half of the model is loaded, at half precision (~1.1 GB); the face
reader loads on first use and unloads after 10 idle minutes.
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import hashlib
import io
import re
import urllib.request
import gc
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import torch
from safetensors import safe_open
from transformers import AutoProcessor, Siglip2TextModel

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import faces as F  # noqa: E402
import tagger as T  # noqa: E402  (tag names only; its model is never loaded here)
import deep_store as D  # noqa: E402

HERE = os.path.dirname(os.path.abspath(sys.argv[0]))
MODEL_DIR = os.path.join(HERE, "model", "siglip2-large-patch16-384")
LOOKS_DB = os.path.join(HERE, "looks.db")
PORT = 8643
# A picture counts as a match when the model's yes-chance is at least this. Tune after looking
# at real results: raise a number if wrong sets show up, lower it if too few come back.
CUTOFF = {1: 0.01, 2: 0.05, 3: 0.20}
FACE_CUT = {1: 0.35, 2: 0.5, 3: 0.7}     # how surely a face must show the asked expression
TAG_CUT = {1: 0.25, 2: 0.35, 3: 0.55}    # how sure the tagger must be that a picture has the tag
ROUGE = "http://127.0.0.1:8642"
PAGE_ORIGIN = re.compile(r"^http://(127\.0\.0\.1|localhost):8642$")
RELOAD_EVERY = 600

torch.set_num_threads(max(2, (os.cpu_count() or 4) // 2))   # leave the rest of the processor free
proc = AutoProcessor.from_pretrained(MODEL_DIR)
# Only the words half, at half precision: ~1.1 GB instead of 2.1 GB, and faster. The pictures'
# half is never needed here (their fingerprints are already in looks.db).
model = Siglip2TextModel.from_pretrained(MODEL_DIR, dtype=torch.bfloat16).eval()
with safe_open(os.path.join(MODEL_DIR, "model.safetensors"), "pt") as _w:   # the yes-chance dial
    SCALE, BIAS = _w.get_tensor("logit_scale").float().exp().item(), _w.get_tensor("logit_bias").float().item()
READER_IDLE = 600                  # seconds: unload the face reader (graphics card + memory) after this

lock = threading.Lock()
data = {"vecs": None, "tids": None, "urls": None, "ids": None, "n": -1, "sets": 0,
        "fpic": None, "ftab": None, "fpx": None, "fpos": None, "nf": -1, "face_sets": 0,
        "tg": None, "tag_top": None, "tagged": 0}


def load():
    """Read every fingerprint into memory (half-size numbers to save memory)."""
    if not os.path.exists(LOOKS_DB):
        return
    db = sqlite3.connect(f"file:{LOOKS_DB}?mode=ro", uri=True)
    n = db.execute("SELECT COUNT(*) FROM pics").fetchone()[0]
    try:                            # pictures whose fingerprint faces_full.py redid at full size
        up = db.execute("SELECT COUNT(*) FROM face_full WHERE ok = 1").fetchone()[0]
    except sqlite3.OperationalError:
        up = 0
    if n == data["n"] and up - data.get("up", 0) < 25000:
        load_faces(db)
        load_tags(db)
        db.close()
        return
    tids, urls, ids, vecs, row, blobs = [], [], [], None, 0, []

    def flush():                    # copy a slice of fingerprints in, so memory never holds two full copies
        nonlocal row, blobs
        if blobs:
            arr = np.frombuffer(b"".join(blobs), dtype=np.float16).reshape(len(blobs), -1)
            vecs[row:row + len(blobs)] = torch.from_numpy(arr.copy()).to(torch.bfloat16)
            row += len(blobs)
            blobs = []

    for pid, tid, url, vec in db.execute("SELECT id, tid, url, vec FROM pics ORDER BY id LIMIT ?", (n,)):
        if vecs is None:
            vecs = torch.empty((n, len(vec) // 2), dtype=torch.bfloat16)
        ids.append(pid)
        tids.append(tid)
        urls.append(url)
        blobs.append(vec)
        if len(blobs) >= 20000:
            flush()
    flush()
    if vecs is not None and row < n:     # rows vanished while reading (a re-run replaced a set)
        vecs = vecs[:row]
    with lock:
        data.update(vecs=vecs, tids=np.array(tids, dtype=np.int64), urls=urls,
                    ids=np.array(ids, dtype=np.int64), n=n, sets=len(set(tids)))
    data["up"] = up
    print(f"{n:,} pictures loaded", flush=True)
    data["nf"] = -1                      # picture rows moved: place the faces and tags again
    data["nf_top"] = data["tag_top"] = None
    load_faces(db)
    load_tags(db)
    db.close()


def load_faces(db):
    """Read every stored face reading and turn it into a table of searchable traits."""
    try:
        nf, top = db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM faces").fetchone()
        nsets = db.execute("SELECT COUNT(*) FROM face_sets").fetchone()[0]
    except sqlite3.OperationalError:     # the indexer hasn't made the face tables yet
        return
    if (nf, top) == data.get("nf_top"):  # count AND newest row: full-size faces replace old ones
        return
    data["nf_top"] = (nf, top)
    pics, tabs, pxs, blobs = [], [], [], []
    for pic, blob in db.execute("SELECT pic, data FROM faces ORDER BY id LIMIT ?", (nf,)):
        pics.append(pic)
        blobs.append(blob)
        if len(blobs) >= 100000:         # a slice at a time keeps memory low
            t, p = F.trait_table(blobs); tabs.append(t); pxs.append(p); blobs = []
    t, p = F.trait_table(blobs); tabs.append(t); pxs.append(p)
    fpic = np.array(pics, dtype=np.int64)
    ids = data["ids"] if data["ids"] is not None else np.zeros(0, np.int64)
    pos = np.searchsorted(ids, fpic).clip(0, max(len(ids) - 1, 0))
    ok = (ids[pos] == fpic) if len(ids) else np.zeros(len(fpic), bool)
    with lock:
        data.update(fpic=fpic[ok], ftab=np.concatenate(tabs)[ok], fpx=np.concatenate(pxs)[ok],
                    fpos=pos[ok], nf=nf, face_sets=nsets)
    print(f"{int(ok.sum()):,} faces loaded", flush=True)


def load_tags(db):
    """Read every stored tag into one table sorted by tag: (tag, picture row, sureness 0..255)."""
    try:
        cnt, top = db.execute("SELECT COUNT(*), COALESCE(MAX(pic), 0) FROM tags").fetchone()
    except sqlite3.OperationalError:     # the catalogue hasn't made the tags table yet
        return
    if (cnt, top) == data.get("tag_top") or data["ids"] is None:
        return
    pics, lens, blobs = [], [], []
    for pic, blob in db.execute("SELECT pic, data FROM tags LIMIT ?", (cnt,)):
        pics.append(pic)
        lens.append(len(blob) // 3)
        blobs.append(blob)
    pairs = np.frombuffer(b"".join(blobs), dtype=[("t", "<u2"), ("p", "u1")])
    del blobs
    pic = np.repeat(np.array(pics, np.int64), np.array(lens, np.int64))
    ids = data["ids"]
    pos = np.searchsorted(ids, pic).clip(0, max(len(ids) - 1, 0))
    ok = ids[pos] == pic                 # tags of pictures that are in the search
    tag, row, sure = pairs["t"][ok], pos[ok].astype(np.int32), pairs["p"][ok]
    order = np.argsort(tag, kind="stable")
    tag, row, sure = tag[order], row[order], sure[order]
    start = np.searchsorted(tag, np.arange(len(T.TAG_NAMES) + 1))
    with lock:
        data.update(tg=(row, sure, start), tag_top=(cnt, top), tagged=len(set(pics)))
    print(f"{len(row):,} tags loaded for {data['tagged']:,} pictures", flush=True)


def _tag_vocab():
    """Typed words -> tag number: 'red dress' -> red_dress, plus singular/plural forms."""
    v = {}
    for i, (name, cat) in enumerate(T.TAGS):
        key = name.replace("_", " ").lower()
        if cat != 4 and len(key) >= 3 and not key.isdigit():
            v.setdefault(key, i)
    for key, i in list(v.items()):
        other = key[:-1] if key.endswith("s") else key + "s"
        if len(other) >= 3:
            v.setdefault(other, i)
    return v


TAG_VOCAB = _tag_vocab()
TAG_SKIP = {"and", "with", "while", "her", "his", "the", "a", "an", "in", "on", "of", "at", "to", "by",
            "for", "from", "wearing", "photo", "picture", "pictures", "photos", "woman", "women", "girl", "girls"}


# everyday words -> the tagger's own words (only kept when that tag exists)
TAG_SAY = {"stockings": "thighhighs", "stocking": "thighhighs", "tights": "pantyhose", "heels": "high heels",
           "sofa": "couch", "naked": "nude", "brunette": "brown hair", "redhead": "red hair",
           "blonde": "blonde hair", "blond": "blonde hair", "shower": "showering", "eyeglasses": "glasses",
           "spectacles": "glasses", "phone": "cellphone", "trainers": "sneakers", "pigtails": "twintails",
           "bun": "hair bun", "plait": "braid", "tee": "t-shirt", "tshirt": "t-shirt"}
TAG_SAY = {k: v for k, v in TAG_SAY.items() if v in TAG_VOCAB}


def match_tags(text):
    """'red dress on a beach' -> ([red_dress, beach], ''): the longest tag phrases first; the
    leftover words (not tags, not filler) come back as the rest. Everyday words are put in the
    tagger's terms first ("black stockings" -> black thighhighs)."""
    words = []
    raw = text.lower().replace(",", " ").split()
    for k, w in enumerate(raw):
        nxt = raw[k + 1] if k + 1 < len(raw) else ""
        words += (TAG_SAY[w].split() if w in TAG_SAY and nxt != "hair" else [w])
    tags, rest, i = [], [], 0
    while i < len(words):
        for k in range(min(4, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + k])
            if phrase in TAG_VOCAB and phrase not in TAG_SKIP:
                if TAG_VOCAB[phrase] not in tags:
                    tags.append(TAG_VOCAB[phrase])
                i += k
                break
        else:
            if words[i] not in TAG_SKIP:
                rest.append(words[i])
            i += 1
    return tags, " ".join(rest)


def tag_scores(tags, n, tg, cut):
    """Per picture: how much of the search its tags cover (0..1) and how sure the tagger was.
    Each wanted tag counts when the tagger is at least `cut` sure; rare tags weigh more than
    common ones ("top hat" says more than "sitting"), so coverage = weight found / weight wanted."""
    row, sure, start = tg
    total = max(data["tagged"], 1)
    often = data["tg"][2] if data["tg"] is not None else start   # how common a tag is in the whole library
    cover, sure_sum, weight = np.zeros(n, np.float32), np.zeros(n, np.float32), 0.0
    for t in tags:
        a, b = start[t], start[t + 1]
        w = float(np.log1p(total / max(often[t + 1] - often[t], 1)))
        weight += w
        r, p = row[a:b], sure[a:b] / 255.0
        ok = p >= cut
        cover[r[ok]] += w
        sure_sum[r[ok]] += w * p[ok]
    found = cover > 0
    mean_sure = np.where(found, sure_sum / np.maximum(cover, 1e-9), 0)
    return cover / max(weight, 1e-9), mean_sure


def reloader():
    while True:
        time.sleep(RELOAD_EVERY)
        try:
            load()
        except Exception as e:  # noqa: BLE001
            print("reload failed:", type(e).__name__, flush=True)


_words = OrderedDict()             # recent searches' word fingerprints: a repeat skips the model
_words_lock = threading.Lock()


def words_vector(q):
    with _words_lock:
        if q in _words:
            _words.move_to_end(q)
            return _words[q]
    with torch.no_grad():
        t = proc(text=[f"This is a photo of {q}."], padding="max_length", max_length=64,
                 return_tensors="pt")
        v = model(**{k: t[k] for k in ("input_ids", "attention_mask") if k in t}).pooler_output[0].float()
    v = (v / v.norm()).to(torch.bfloat16)
    with _words_lock:
        _words[q] = v
        if len(_words) > 500:
            _words.popitem(last=False)
    return v


def face_scores(want, n, ftab, fpos, fpx):
    """Per picture: how surely its best face shows every wanted trait (0..1: decides what matches),
    and the order key (same, weighted by face size and the face's shape agreeing: F.rank_rows)."""
    pic = np.zeros(n, np.float32)
    order = np.zeros(n, np.float32)
    if ftab is not None and len(ftab):
        sc = F.score_rows(ftab, want)
        np.maximum.at(pic, fpos, sc)
        np.maximum.at(order, fpos, np.where(sc > 0, F.rank_rows(ftab, want, fpx), 0).astype(np.float32))
    return pic, order


def deep_table(tids):
    """Every picture model_reader.py read in these sets, in the same shape as `data` (kept while in use)."""
    db = D.connect()
    try:
        stamp = tuple(D.select(db, "SELECT COUNT(*), MAX(id) FROM pics WHERE tid IN ({})", tids))
        key = (hash(tuple(tids)), stamp)
        with _deep_lock:
            if key in _deep:
                _deep.move_to_end(key)
                return _deep[key]
        rows = sorted(D.select(db, "SELECT id, tid, url, im, vec, tags FROM pics WHERE tid IN ({})", tids))
        faces = D.select(db, "SELECT pic, data FROM faces WHERE tid IN ({})", tids)
    finally:
        db.close()
    if not rows:
        return None
    ids = np.array([r[0] for r in rows], np.int64)
    vecs = torch.from_numpy(np.frombuffer(b"".join(r[4] for r in rows), np.float16).reshape(len(rows), -1).copy())
    ftab, fpx = F.trait_table([b for _, b in faces])
    pairs = np.frombuffer(b"".join(r[5] for r in rows), dtype=[("t", "<u2"), ("p", "u1")])
    row = np.repeat(np.arange(len(rows), dtype=np.int32), [len(r[5]) // 3 for r in rows])
    order = np.argsort(pairs["t"], kind="stable")
    tag = pairs["t"][order]
    out = {"vecs": vecs.to(torch.bfloat16), "tids": np.array([r[1] for r in rows], np.int64),
           "urls": [r[2] for r in rows], "ims": [r[3] for r in rows], "ftab": ftab, "fpx": fpx,
           "fpos": np.searchsorted(ids, np.array([p for p, _ in faces], np.int64)),
           "tg": (row[order], pairs["p"][order], np.searchsorted(tag, np.arange(len(T.TAG_NAMES) + 1)))}
    with _deep_lock:
        _deep[key] = out
        while len(_deep) > 3:
            _deep.popitem(last=False)
    return out


_deep, _deep_lock = OrderedDict(), threading.Lock()
READING = OrderedDict()            # key -> the set numbers a page is waiting for
_reader_proc = None


def start_reader():
    """Run model_reader.py (a second copy quits by itself)."""
    global _reader_proc
    if _reader_proc is None or _reader_proc.poll() is not None:
        _reader_proc = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "model_reader.py")],
                                        cwd=HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL,
                                        creationflags=0x08000000 | 0x00004000 if D.WINDOWS else 0)   # no window, below-normal priority


def reading(key):
    tids = READING.get(key)
    if tids is None:
        return {"total": 0, "done": 0, "pictures": 0, "running": False}
    db = D.connect()
    try:
        have = D.finished(db, tids)
        seen = dict(D.select(db, "SELECT tid, COUNT(*) FROM pics WHERE tid IN ({}) GROUP BY tid", tids))
    finally:
        db.close()
    running = _reader_proc is not None and _reader_proc.poll() is None
    return {"key": key, "total": len(tids), "done": len(have), "looked": len(set(have) | set(seen)),
            "pictures": sum(seen.values()), "running": running, "paused": running and D.comfy_busy()}


def person_search(q, strict, limit, tids, read):
    """The matching pictures of these sets: previews (read at full size) + everything model_reader.py read."""
    key = hashlib.sha1(",".join(map(str, tids)).encode()).hexdigest()[:16]
    READING[key] = tids
    while len(READING) > 100:
        READING.popitem(last=False)
    if read and tids:
        db = D.connect()
        try:
            left = D.queue(db, tids)
        finally:
            db.close()
        if left:
            start_reader()
    ans = search(q, strict, limit, tids, True)
    table = deep_table(tids) if tids else None
    if table is not None:
        best = {}
        for p in ans["pictures"] + search(q, strict, limit, None, True, table)["pictures"]:
            k = (p["tid"], p["url"].rsplit("/", 1)[-1].split("?")[0].lower())
            if k not in best:
                best[k] = p
            else:                         # the same picture read both ways: the surer reading counts
                a, b = sorted((best[k], p), key=lambda x: -x["r"])
                best[k] = {**b, **a}
        ans["pictures"] = sorted(best.values(), key=lambda p: -p["r"])[:limit]
        sets = {}
        for p in ans["pictures"]:
            sets.setdefault(p["tid"], {"tid": p["tid"], "score": p["score"], "url": p["url"]})
        ans["sets"] = list(sets.values())
    ans["read"] = reading(key)
    return ans


def search(q, strict=2, limit=500, only=None, cut=False, table=None):
    """only = set numbers to look at (None = all). With `only`, every picture is ranked (no cut-off)
    unless cut=True: then only the pictures that pass the usual cut-offs come back.
    table = search these pictures (deep_table) instead of the library's previews."""
    src = data if table is None else table
    with lock:
        vecs, tids, urls = src["vecs"], src["tids"], src["urls"]
        ftab, fpos, fpx = src["ftab"], src["fpos"], src["fpx"]
        tg, ims = src["tg"], src.get("ims")
    if vecs is None or not q:
        return {"sets": [], "pictures": []}
    want, phrases, rest = F.split_query(q)
    text = " ".join(phrases + ([rest] if rest else [])) if want else q
    n = len(tids)
    rows = None if only is None else np.nonzero(np.isin(tids, np.fromiter(only, dtype=np.int64)))[0]
    if rows is not None and not len(rows):
        return {"sets": [], "pictures": []}
    score = np.ones(n, np.float32)
    keep = np.ones(n, bool)
    chance = None
    if text:
        if rows is None:
            sims = (vecs @ words_vector(text)).float()
            chance = torch.sigmoid(sims * SCALE + BIAS).numpy()
        else:
            chance = np.zeros(n, np.float32)
            chance[rows] = torch.sigmoid((vecs[torch.from_numpy(rows)] @ words_vector(text)).float()
                                         * SCALE + BIAS).numpy()
        score *= chance
        keep &= chance >= CUTOFF.get(strict, CUTOFF[2])
    rank = score
    if want:
        face, order = face_scores(want, n, ftab, fpos, fpx)
        rank = score * order                                    # clear, big, shape-backed faces first
        score *= face
        keep &= face >= FACE_CUT.get(strict, FACE_CUT[2])
    # tags come from everything that isn't a face trait ("glasses" is a face phrase for the look
    # search, and a tag too)
    tags, tag_rest = match_tags(" ".join(phrases + ([rest] if rest else []))) if tg is not None else ([], "")
    if tags:                              # tagged pictures count too, ranked above look-only ones
        cover, tsc = tag_scores(tags, n, tg, TAG_CUT.get(strict, TAG_CUT[2]))
        # all the tags, or (with several) a good part of what the search asks for, rare tags counting
        # most: pictures with every tag come first, then the closest ones
        tkeep = cover >= (0.999 if len(tags) == 1 else 0.5 if len(tags) == 2 else 0.4)
        if tag_rest and chance is not None:
            tkeep &= chance >= CUTOFF[1]  # words that aren't tags must still show, loosely
        if want:
            tkeep &= face >= FACE_CUT.get(strict, FACE_CUT[2])
        look = np.minimum(1, chance / 0.3) if chance is not None else 0
        rank = np.where(tkeep, 10 + 5 * cover + 0.7 * tsc + 0.3 * look, rank)
        score = np.where(tkeep, np.maximum(score, cover * tsc), score)
        keep |= tkeep
    if rows is not None:                  # a name already narrowed it: rank all of them, or (cut) its matches
        mine = np.zeros(n, bool)
        mine[rows] = True
        keep = keep & mine if cut else mine
    hits = np.nonzero(keep)[0]
    hits = hits[np.argsort(-rank[hits], kind="stable")]
    pictures, sets, seen = [], [], set()
    for k in hits:
        tid, sc = int(tids[k]), round(float(score[k]), 4)
        if len(pictures) < limit:
            pictures.append({"tid": tid, "score": sc, "url": urls[k]})
            if cut:
                pictures[-1]["r"] = round(float(rank[k]), 5)
                if ims is not None:
                    pictures[-1]["im"] = json.loads(ims[k])
        if tid not in seen:                     # a set's score = its best picture
            seen.add(tid)
            sets.append({"tid": tid, "score": sc, "url": urls[k]})
            if len(sets) >= limit and len(pictures) >= limit:
                break
    return {"sets": sets[:limit], "pictures": pictures, "face_words": want,
            "tag_words": [T.TAG_NAMES[t].replace("_", " ") for t in tags]}


# ---------------------------------------------------------------- faces inside one set (live)
JOBS = OrderedDict()               # job id -> {"srcs", "read": [None | [face blobs]], "done"}
job_lock = threading.Lock()
work = []                          # job ids waiting for the graphics card
work_ready = threading.Event()
_reader = None


def reader():
    global _reader
    if _reader is None:              # loaded on first use (a few hundred MB on the graphics card)
        _reader = F.FaceReader("cuda" if torch.cuda.is_available() else "cpu")
    return _reader


def _fetch(src):
    """One picture from Rouge, made small enough to read quickly. None if it won't load."""
    from PIL import Image
    try:
        with urllib.request.urlopen(ROUGE + src, timeout=90) as r:
            im = Image.open(io.BytesIO(r.read()))
            im.draft("RGB", (1600, 1600))         # jpeg: decode at a smaller size straight away
            im = im.convert("RGB")
        im.thumbnail((1600, 1600))
        return im
    except Exception:  # noqa: BLE001
        return None


def unload_reader():
    global _reader
    if _reader is not None:
        _reader = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        print("face reader unloaded (idle)", flush=True)


def set_worker():
    pool = ThreadPoolExecutor(6)
    while True:
        if not work_ready.wait(READER_IDLE):       # nothing to read for a while: give the memory back
            unload_reader()
            continue
        with job_lock:
            key = work.pop(0) if work else None
            if not work:
                work_ready.clear()
        if key is None or key not in JOBS:
            continue
        job = JOBS[key]
        todo = [i for i, r in enumerate(job["read"]) if r is None]
        futs = {i: pool.submit(_fetch, job["srcs"][i]) for i in todo}
        batch = []

        def run(batch):
            ims = [im for _, im in batch]
            try:
                found = reader().read(ims) if ims else []
            except Exception as e:  # noqa: BLE001
                print("face reading failed:", type(e).__name__, flush=True)
                found = [[] for _ in ims]
            for (i, _), fs in zip(batch, found):
                job["read"][i] = [F.pack(f) for f in fs]
                job["done"] += 1

        for i in todo:
            im = futs[i].result()
            if im is None:
                job["read"][i] = []
                job["done"] += 1
                continue
            batch.append((i, im))
            if len(batch) >= 8:
                run(batch); batch = []
        run(batch)


def start_set_job(srcs):
    key = hashlib.sha1("\n".join(srcs).encode()).hexdigest()[:16]
    with job_lock:
        if key in JOBS:
            JOBS.move_to_end(key)
        else:
            JOBS[key] = {"srcs": srcs, "read": [None] * len(srcs), "done": 0}
            while len(JOBS) > 30:
                JOBS.popitem(last=False)
            if key in work:
                work.remove(key)
            work.insert(0, key)                   # the set just opened goes first
            work_ready.set()
    return key


def set_scores(key, q):
    job = JOBS.get(key)
    if job is None:
        return {"error": "unknown job"}
    want, _, rest = F.split_query(q)
    out = {"total": len(job["srcs"]), "done": job["done"], "words": want, "other_words": rest}
    if not want:
        return out
    scores = []
    for faces in list(job["read"]):
        if faces is None:
            scores.append(None)
        elif not faces:
            scores.append(0)
        else:
            tab, _ = F.trait_table(faces)
            scores.append(round(float(F.score_rows(tab, want).max()), 3))
    out["scores"] = scores
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        origin = self.headers.get("Origin") or ""
        if PAGE_ORIGIN.match(origin):               # Rouge's own page may ask (only it)
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        arg = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path == "/search":
                strict = int(arg.get("strict", "2")) if arg.get("strict", "2").isdigit() else 2
                limit = min(5000, int(arg.get("limit", "500"))) if arg.get("limit", "500").isdigit() else 500
                self._json(search(arg.get("q", "").strip().lower()[:200], strict, limit))
            elif u.path == "/status":
                self._json({"ready": data["vecs"] is not None, "pictures": max(data["n"], 0),
                            "sets": data["sets"], "faces": max(data["nf"], 0), "face_sets": data["face_sets"],
                            "tagged": data["tagged"]})
            elif u.path == "/reading":
                self._json(reading(arg.get("key", "")))
            elif u.path == "/setfaces":
                self._json(set_scores(arg.get("job", ""), arg.get("q", "").strip().lower()[:200]))
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self._json({"error": type(e).__name__}, 500)

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            if path not in ("/search", "/setfaces"):
                return self._json({"error": "not found"}, 404)
            size = int(self.headers.get("Content-Length") or 0)
            if size > 20_000_000:
                return self._json({"error": "too big"}, 413)
            body = json.loads(self.rfile.read(size) or b"{}")
            if path == "/setfaces":           # only Rouge's own picture links, nothing else is fetched
                srcs = [s for s in body.get("srcs", []) if isinstance(s, str) and s.startswith("/img?")
                        and len(s) < 4000][:3000]
                if not srcs:
                    return self._json({"error": "no pictures"}, 400)
                return self._json({"job": start_set_job(srcs), "total": len(srcs)})
            only = [int(t) for t in body.get("tids", []) if str(t).lstrip("-").isdigit()]
            limit = body.get("limit", 500)
            limit = max(1, min(5000, int(limit))) if str(limit).isdigit() else 500
            strict = body.get("strict")
            strict = strict if strict in (1, 2, 3) else None
            text = str(body.get("q", "")).strip().lower()[:200]
            self._json(person_search(text, strict, limit, only, bool(body.get("read"))) if strict
                       else search(text, 2, limit, only))
        except Exception as e:  # noqa: BLE001
            self._json({"error": type(e).__name__}, 500)


if __name__ == "__main__":
    class Server(ThreadingHTTPServer):
        allow_reuse_address = not D.WINDOWS      # on Windows "reuse" lets a 2nd copy share the port; elsewhere a restart needs it
        daemon_threads = True
    try:
        srv = Server(("127.0.0.1", PORT), Handler)   # claim the port first: a 2nd copy quits at once
    except OSError:
        print("Already running - this copy quits.", flush=True)
        sys.exit(0)
    if "--with-rouge" in sys.argv:       # started by Rouge: never outlive it
        D.close_with_parent(lambda: None)
    load()
    threading.Thread(target=reloader, daemon=True).start()
    threading.Thread(target=set_worker, daemon=True).start()
    print(f"Looks helper on http://127.0.0.1:{PORT}", flush=True)
    srv.serve_forever()
