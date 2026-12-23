"""Reads every picture of the sets waiting in deep.db (see deep_store.py): look fingerprint, tags and
faces, from the thumbnails enlarged 2x (tested 12-21: finds 65% of the smiles the full-size reading
finds, 31% without enlarging; about ten times faster than fetching full sizes).

Started by the Looks helper when a search needs it; the newest search goes first, and of each set
first a quick look at 16 pictures, then the rest. Quits after 5 idle
minutes, which frees the graphics card. While ComfyUI is working it steps aside: the models leave
the graphics card and it waits until ComfyUI has been quiet for half a minute. Pictures are read in
memory and thrown away. Counts only in model_reader.log.
"""
import json
import os
import shutil
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

# At most about 3 processor threads. Left alone, every model opens one worker per thread and they spin
# while waiting: 11 of 16 threads busy, same results, no faster than the downloads (measured 12-21).
for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_v] = "2"                  # before torch and the rest are imported

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import deep_store as D  # noqa: E402
import picture_net as N  # noqa: E402

ROUGE = os.path.dirname(HERE)
IDLE = 300                # seconds without work before it quits
COMFY_QUIET = 30          # seconds ComfyUI must be without work before reading goes on (another job often follows)
FIRST_LOOK = 16           # pictures of every set read first, so a big model shows broad results early
AHEAD = 600               # about this many pictures fetched ahead of the graphics card
DOWNLOADERS = 24          # over all sites; picture_net.py has the limits per site
FACE_READERS = 3
CHUNK = 48
LOG = os.path.splitext(D.DEEP_DB)[0] + "_reader.log"


def log(*a):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S  ") + " ".join(str(x) for x in a) + "\n")
    except OSError:
        pass


def take_lock():
    f = open(D.DEEP_DB + ".lock", "a+")
    if not D.lock(f):
        sys.exit(0)                       # one is already at work
    return f


def limit_processor():
    """Few, non-spinning workers for the libraries that don't follow the settings at the top."""
    import cv2
    import onnxruntime as ort
    import torch
    torch.set_num_threads(2)
    cv2.setNumThreads(1)
    plain = ort.InferenceSession

    def session(*a, **k):
        o = ort.SessionOptions()
        o.intra_op_num_threads = o.inter_op_num_threads = 1
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        k.setdefault("sess_options", o)
        return plain(*a, **k)
    ort.InferenceSession = session


def borrow_rouge_code():
    """A copy of Rouge's engine code, for its way of listing a set's pictures."""
    eng = os.path.join(HERE, "reader_engine")
    os.makedirs(eng, exist_ok=True)
    for f in ("viper_app.py", "name_finder.py", "search_words.py", "real_words.txt.gz"):   # viper_app needs the other three
        if os.path.exists(os.path.join(ROUGE, f)):         # the Linux app puts them into reader_engine itself
            shutil.copy2(os.path.join(ROUGE, f), os.path.join(eng, f))
    sys.path.insert(0, eng)
    saved, sys.argv = sys.argv, ["viper_app.py", "8698", "--background"]
    import viper_app as V
    sys.argv = saved
    return V


class Reader:
    limited = False

    def __init__(self):
        if not Reader.limited:            # once: it is loaded again after every pause
            limit_processor()
            Reader.limited = True
        import torch
        from transformers import AutoModel, AutoProcessor
        import faces as F
        import tagger as T
        self.torch, self.F, self.T = torch, F, T
        md = os.path.join(HERE, "model", "siglip2-large-patch16-384")
        self.proc = AutoProcessor.from_pretrained(md, backend="torchvision")
        self.model = AutoModel.from_pretrained(md, dtype=torch.float16).cuda().eval()
        self.model.text_model = None
        self.tagger = T.Tagger("cuda")
        self.pool, self.side = ThreadPoolExecutor(FACE_READERS), ThreadPoolExecutor(1)
        self.faces = [F.FaceReader("cuda") for _ in range(FACE_READERS)]

    def _faces(self, k, images):
        from PIL import Image
        big = [max(im.size) < 700 for im in images]
        up = [im.resize((im.width * 2, im.height * 2), Image.LANCZOS) if b else im for im, b in zip(images, big)]
        out = []
        for j in range(0, len(up), 8):
            out += self.faces[k].read(up[j:j + 8])
        for fs, b in zip(out, big):
            for f in fs:
                if b:
                    f["px"] //= 2             # its true size decides how far the reading is trusted
        return [[self.F.pack(f) for f in fs] for fs in out]

    def _looks(self, images):
        out = []
        with self.torch.inference_mode():
            for j in range(0, len(images), 16):
                inp = self.proc(images=images[j:j + 16], return_tensors="pt").to("cuda", self.torch.float16)
                v = self.model.get_image_features(**inp)
                v = getattr(v, "pooler_output", v)
                out += [x.tobytes() for x in (v / v.norm(dim=-1, keepdim=True)).cpu().numpy().astype("float16")]
        return out

    def _tags(self, images):
        return [self.T.pack(p) for j in range(0, len(images), 16) for p in self.tagger.probs(images[j:j + 16])]

    def read(self, images):
        """-> [(fingerprint, tags, [faces])] as stored bytes"""
        n = FACE_READERS
        jobs = [self.pool.submit(self._faces, k, images[k::n]) for k in range(n)]
        tag_job = self.side.submit(self._tags, images)      # both picture models at the same time
        vecs, tags = self._looks(images), tag_job.result()
        faces = [None] * len(images)
        for k, job in enumerate(jobs):
            faces[k::n] = job.result()
        return list(zip(vecs, tags, faces))


def wait_for_comfy():
    """Wait while ComfyUI is working, then until it has been quiet for a moment. Returns the seconds waited."""
    if not D.comfy_busy():
        return 0
    log("ComfyUI is working, waiting")
    start = quiet = time.time()
    while time.time() - quiet < COMFY_QUIET:
        time.sleep(2)
        if D.comfy_busy():
            quiet = time.time()
    log(f"ComfyUI is done, going on after {(time.time() - start) / 60:.1f} minutes")
    return time.time() - start


def load_reader():
    wait_for_comfy()
    return when_free("loading", Reader)


def free_card():
    """Give the graphics card back. The caller has already let go of the reader."""
    import gc
    import torch
    gc.collect()
    torch.cuda.empty_cache()


def when_free(what, fn):
    """Run fn; when the graphics card is full (ComfyUI...), wait for room instead of giving up."""
    for turn in range(60):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if "out of memory" not in str(e).lower():
                raise
            if turn % 10 == 0:
                log(f"graphics card is full ({what}), waiting for room")
        import gc
        import torch
        gc.collect()                      # outside the except: the failed try's memory is let go first
        torch.cuda.empty_cache()
        time.sleep(20)
    raise MemoryError("the graphics card stayed full for 20 minutes")


def main():
    lock = take_lock()  # noqa: F841 - held until exit
    # the helper goes when Rouge is closed; a set cut short simply stays in the queue for the next search
    D.close_with_parent(lambda: log("Rouge was closed, closing too"))
    db = D.connect()
    log("started,", db.execute("SELECT COUNT(*) FROM todo").fetchone()[0], "sets waiting")
    V = borrow_rouge_code()
    N.log = log
    galleries, downloads = ThreadPoolExecutor(4), ThreadPoolExecutor(DOWNLOADERS)
    loader = ThreadPoolExecutor(1)
    ready = loader.submit(load_reader)            # loads while pictures come in

    def fetch(tid, first, have):
        """(pictures in the set, [(record, address, download)]) or None when the feed didn't answer.
        first = the quick look: FIRST_LOOK pictures spread over the set. have = already read."""
        ims = None
        for wait in (0, 3):
            time.sleep(wait)
            try:
                ims = V.feed_gallery_images(tid, timeout=20)
                break
            except V.FeedMissing:
                return 0, []
            except Exception:  # noqa: BLE001
                pass
        if ims is None:
            return None
        rows = [(im, im.get("thumb") or im.get("url")) for im in ims]
        rows = [(im, u) for im, u in rows if u and u.startswith("http")]
        total = len(rows)
        if first and total > FIRST_LOOK * 1.5:
            rows = [rows[int((k + 0.5) * total / FIRST_LOOK)] for k in range(FIRST_LOOK)]
        return total, [(im, u, downloads.submit(N.download, u, V.DEAD_HOSTS, V.STAND_INS))
                       for im, u in rows if u not in have]

    line, taken, last_work, t0, pics_done, sets_done = deque(), set(), time.time(), time.time(), 0, 0
    while True:
        # keep enough pictures on their way; the newest search first, its quick looks before full sets
        load = sum(FIRST_LOOK if first else 170 for _, first, _ in line)
        if load < AHEAD:
            for tid, looked in db.execute("SELECT tid, looked FROM todo ORDER BY asked DESC, looked, pos LIMIT 80").fetchall():
                if load >= AHEAD:
                    break
                if tid in taken:
                    continue
                taken.add(tid)
                have = {u for (u,) in db.execute("SELECT url FROM pics WHERE tid=?", (tid,))} if looked else set()
                line.append((tid, not looked, galleries.submit(fetch, tid, not looked, have)))
                load += 170 if looked else FIRST_LOOK
        if not line:
            if time.time() - last_work > IDLE or D.comfy_busy():      # don't sit on the graphics card for nothing
                log(f"nothing left to read, closing ({sets_done} sets, {pics_done} pictures this time)")
                return
            time.sleep(1)
            t0 += 1
            continue
        group, size = [], 0                       # several quick looks fill one pass of the graphics card
        while line and (not group or (size < CHUNK and line[0][1] and group[0][1])):
            tid, first, job = line.popleft()
            total, items = job.result() or (0, None)
            group.append((tid, first, total, items))
            size += len(items or [])
        flat = [(g, im, u, d) for g, (_, _, _, items) in enumerate(group) for im, u, d in items or []]
        rows, passing, loaded = [[] for _ in group], [0] * len(group), [0] * len(group)
        for k in range(0, len(flat), CHUNK):
            got = [(g, im, u, d.result()) for g, im, u, d in flat[k:k + CHUNK]]
            for g, _, _, p in got:
                passing[g] += p is N.TRY_AGAIN
            got = [x for x in got if x[3] is not None and x[3] is not N.TRY_AGAIN]
            if got:
                before = time.time()
                reader = ready.result()
                while D.comfy_busy():             # step aside: models off the graphics card until it is done
                    reader = ready = None
                    free_card()
                    ready = loader.submit(load_reader)
                    reader = ready.result()
                t0 += time.time() - before        # waiting and loading don't count in the pace
                pics = [p for _, _, _, p in got]
                for (g, im, u, _), r in zip(got, when_free("reading", lambda: reader.read(pics))):
                    rows[g].append((u, im, r))
        with db:
            for (tid, first, total, items), mine, late in zip(group, rows, passing):
                if first:                         # a fresh start for this set
                    db.execute("DELETE FROM faces WHERE tid=?", (tid,))
                    db.execute("DELETE FROM pics WHERE tid=?", (tid,))
                for u, im, (vec, tags, faces) in mine:
                    keep = {x: im[x] for x in ("url", "thumb", "page", "imx") if im.get(x)}
                    pid = db.execute("INSERT INTO pics(tid, url, im, vec, tags) VALUES(?,?,?,?,?)",
                                     (tid, u, json.dumps(keep), vec, tags)).lastrowid
                    db.executemany("INSERT INTO faces(pic, tid, data) VALUES(?,?,?)", [(pid, tid, f) for f in faces])
                asked = len(items or [])
                ok = items is not None and late <= max(2, asked * 0.3)
                dead = first and ok and not mine and not late       # nothing of the quick look exists any more
                if first and ok and not dead and asked < total:
                    db.execute("UPDATE todo SET looked=1 WHERE tid=?", (tid,))
                else:
                    n = db.execute("SELECT COUNT(*) FROM pics WHERE tid=?", (tid,)).fetchone()[0]
                    db.execute("INSERT OR REPLACE INTO done(tid, n, ok, at) VALUES(?,?,?,?)", (tid, n, int(ok), time.time()))
                    db.execute("DELETE FROM todo WHERE tid=?", (tid,))
                    sets_done += 1
        for tid, *_ in group:
            taken.discard(tid)
        last_work = time.time()
        pics_done += sum(map(len, rows))
        log(f"{'quick look at ' + str(len(group)) + ' sets' if group[0][1] else 'set done'}: "
            f"{sum(map(len, rows))} of {len(flat)} pictures, {pics_done / max(time.time() - t0, 1):.0f} pictures/s")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as e:  # noqa: BLE001
        log("stopped by an error:", type(e).__name__, str(e)[:200])
        os._exit(1)
    os._exit(0)                               # don't wait for idle download threads
