"""Does picture search work on Linux and on a Mac, from "Set it up" to finding something?

    python packaging/check_search.py <Rouge.AppImage or Rouge.app/Contents/MacOS/Rouge> [--no-card]

The real thing: it fetches everything (8 GB, on a Mac 5), reads three made-up sets of one public picture each (an astronaut, a cat, a cup of coffee, from
scikit-image) with the graphics card, and searches them. Rouge gets a home folder of its own and may only reach the places picture
search is fetched from (ROUGE_TEST_HOSTS), never the forum or the picture sites.
--no-card: on a computer without an NVIDIA card, everything up to the point where the card is needed.
Needs Pillow, 20 GB of free space, and the ports 8642 and 8643.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

os.environ["ROUGE_TEST_HOSTS"] = "github.com githubusercontent.com huggingface.co hf.co googleapis.com"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_build as C  # noqa: E402

C.PORT, C.URL = 8642, "http://localhost:8642"          # the helper looks for Rouge there
NO_CARD = "--no-card" in sys.argv
FROM = "https://raw.githubusercontent.com/scikit-image/scikit-image/v0.19.3/skimage/data/"
SETS = {99_000_001: ("astronaut", "astronaut.png"), 99_000_002: ("cat", "chelsea.png"), 99_000_003: ("cup of coffee", "coffee.png")}
FILES = {}
until, must = C.until, C.must


class Pictures(BaseHTTPRequestHandler):
    def do_GET(self):
        data = FILES.get(os.path.basename(self.path))
        self.send_response(200 if data else 404)
        self.send_header("Content-Length", str(len(data or b"")))
        self.end_headers()
        self.wfile.write(data or b"")

    def log_message(self, *_):
        pass


# every model once on the card and once on the processor: do they say the same?
SAME_ANSWERS = """
import card_check as K, deep_store as D, faces as F, torch, platform, time
from PIL import Image
ims = [Image.open(r'%s/' + f).convert('RGB') for f in ('astronaut.png', 'chelsea.png', 'coffee.png')]
print(platform.platform(), '| torch', torch.__version__, '|', D.CARD, D.KIND)
want = K.answers(ims, 'cpu', 'float32')
how = K.apart(want, K.answers(ims, D.CARD, D.KIND))
print('fingerprints %%.4f alike, tags %%.3f apart' %% how)
a, b = F.FaceReader('cpu')._boxes(ims), F.FaceReader()._boxes(ims)
print('faces on the processor', [[[round(v) for v in x] for x in p] for p in a], 'on the card', [[[round(v) for v in x] for x in p] for p in b])
boxes = [len(p) for p in a] == [len(p) for p in b] and all(abs(u - v) < 6 for p, q in zip(a, b) for x, y in zip(p, q) for u, v in zip(x, y))
if D.CARD != 'cuda':                    # to learn which ways work on this Mac, and how fast they are
    from timm.layers import set_fused_attn
    for card, kind, way in [(c, k, w) for c, k in (('mps', 'float16'), ('mps', 'bfloat16'), ('mps', 'float32'), ('cpu', 'float32')) for w in ('sdpa', 'eager')]:
        set_fused_attn(way == 'sdpa')
        try:
            began = time.time(); got = K.answers(ims, card, kind, attn_implementation=way)
            print('   ', card, kind, way, '%%.4f alike, %%.3f apart, %%.0f s' %% (*K.apart(want, got), time.time() - began), flush=True)
        except Exception as e:
            print('   ', card, kind, way, type(e).__name__, str(e)[:150], flush=True)
assert K.right(*how) and boxes
"""
# the other reader, which reads every picture of a person's sets with several models and threads at once
WHOLE_SETS = """
import model_reader as m, tagger as T, deep_store as D, numpy as np, time
from PIL import Image
m.borrow_rouge_code()
r = m.Reader()
print('expressions run on', r.faces[0].emo.get_providers()[0], '| the rest on', D.CARD, D.KIND)
ims = [Image.open(r'%s/' + f).convert('RGB') for f in ('astronaut.png', 'chelsea.png', 'coffee.png')] * (16 if D.CARD == 'cuda' else 4)
r.read(ims[:3]); began = time.time(); got = r.read(ims)
print(f'{len(ims) / (time.time() - began):.1f} pictures a second')
vecs = np.stack([np.frombuffer(v, 'float16') for v, _, _ in got]).astype('float32')
same = vecs @ vecs.T
print('alike: the same picture', same[0::3, 0::3].min().round(3), 'another one', same[0::3, 1::3].max().round(3))
tags = [[T.TAG_NAMES[t] for t in T.unpack(b)[0]] for _, b, _ in got[:3]]
print([t[:8] for t in tags], 'faces', [len(f) for _, _, f in got[:3]])
assert np.isfinite(vecs).all() and same[0::3, 0::3].min() > .99 and same[0::3, 1::3].max() < .9
assert 'cat' in tags[1] and 'cup' in tags[2] and '1girl' in tags[0] and len(got[0][2]) >= 1
"""


def get(path, body=None):
    ask = urllib.request.Request(C.URL + path, body and json.dumps(body).encode(), headers={"X-Rouge": "1"})
    with urllib.request.urlopen(ask, timeout=60) as r:
        return json.load(r)


def job(what, minutes, stop_at=None):
    """Press the button, and tell what the page would say. stop_at: press Stop once that text comes up."""
    began, said = time.time(), ("", 0)
    s = get("/api/picture_search/" + what)
    while s["doing"]:
        kind = s["text"].split(":")[0]
        if kind != said[0] or time.time() - said[1] > 20:
            said = kind, time.time()
            print(f"       {time.time() - began:4.0f} s  {'' if s['share'] is None else format(s['share'], '4.0%')}  {s['text']}", flush=True)
        if stop_at and stop_at in s["text"]:
            s = get("/api/picture_search/stop")
            break
        if time.time() - began > minutes * 60:
            get("/api/picture_search/stop")
            must(False, f"it is done within {minutes} minutes")
        time.sleep(1)
        s = get("/api/picture_search")
    print(f"       {time.time() - began:4.0f} s  -> {s['result']}", flush=True)
    return s


def log_of(rouge, lines=60):
    path = os.path.join(rouge.library, "looks", "setup.log")
    print("---- setup.log\n" + "".join(open(path, encoding="utf-8").readlines()[-lines:]) if os.path.exists(path) else "(no setup.log)")


def helper(what="/status"):
    return json.load(urllib.request.urlopen("http://127.0.0.1:8643" + what, timeout=10))


def own_python(rouge, code):
    """Run this with the picture search's own Python, the way its programs run."""
    looks = os.path.join(rouge.library, "looks")
    env = dict(rouge.env, SSL_CERT_FILE=os.path.join(looks, "python/lib/python3.13/site-packages/certifi/cacert.pem"))
    p = subprocess.run([os.path.join(looks, "python/bin/python3"), "-c", "import sys; sys.path.insert(0, '.')\n" + code], cwd=looks, env=env,
                       capture_output=True, text=True, timeout=600)
    print("       " + (p.stdout + ("" if p.returncode == 0 else p.stderr[-2500:])).strip().replace("\n", "\n       "), flush=True)
    return p.returncode == 0


def three_sets(rouge):
    sys.path.insert(0, C.CODE)
    here, sys.argv = sys.argv, ["viper_app.py"]
    import viper_app as V
    sys.argv = here
    db = V.DbIndex(os.path.join(rouge.library, "index.db"))
    for tid, (_, file) in SETS.items():
        # with curl: the Python from python.org doesn't know which sites to trust, and telling it would hide it if Rouge didn't either
        FILES[file] = subprocess.run(["curl", "-fsSL", "--retry", "3", FROM + file], check=True, capture_output=True).stdout
        made_up = dict(dict.fromkeys(V.FIELDS, ""), tid=tid, title=f"Test Studio - Set {tid % 10}", studio="Test Studio", kind="photo",
                       forum_id=V.SCOPE[0], date=V.day(1), previews=[f"http://127.0.0.1:{C.PICTURES}/{file}"], views=10, replies=0)
        db.add_entries([{k: made_up[k] for k in V.FIELDS}])
    db.raw.close()


def setting_up(rouge):
    print("Setting it up")
    s = get("/api/picture_search")
    must(s["can"] and not s["ready"], "the page offers it")
    s = job("get", 10, stop_at="Getting PyTorch: ")
    must(s["result"] and s["result"][1].startswith("Stopped"), "it can be stopped half-way")
    s = job("get", 60)
    if NO_CARD:
        must(s["result"] and "graphics card can't be used" in s["result"][1], "without a card it says so, after fetching everything")
    else:
        must(s["result"] and s["result"][0] and s["ready"], "it carries on, and is ready")
    looks = os.path.join(rouge.library, "looks")
    must(not os.path.exists(os.path.join(looks, "downloads")), "the leftovers of the download are gone")
    print("       " + subprocess.run(["du", "-sh", looks], capture_output=True, text=True).stdout.split()[0], "on the disk")


def without_card(rouge):
    print("What works without a card")
    import search_setup as S
    S.use(rouge.library)
    for turn in range(4):                               # these machines have no desktop: install what it says is missing
        try:
            S.try_parts(S.Job())
            break
        except S.Problem as e:
            print("       " + str(e), flush=True)
            package = re.search(r"called (lib\w+)", str(e))
            must(package and turn < 3, "it says what is missing")
            subprocess.run(["sudo", "apt-get", "install", "-yqq", package[1]], check=True, stdout=subprocess.DEVNULL)
    must(own_python(rouge, "import faces, tagger, cv2; faces.FaceReader('cpu'); print('cv2', cv2.__version__)"), "every library loads")
    must(own_python(rouge, "import model_reader as m; m.borrow_rouge_code()"), "the reader finds Rouge's engine")
    with open(os.path.join(rouge.library, "looks", "python.txt"), "w") as f:
        f.write(os.path.join(rouge.library, "looks/python/bin/python3"))


def with_card(rouge):
    for file, data in FILES.items():
        with open(os.path.join(rouge.home, file), "wb") as f:
            f.write(data)
    print("The models")                                 # all three before judging any, so that one run tells everything
    same = own_python(rouge, SAME_ANSWERS % rouge.home)
    whole = own_python(rouge, WHOLE_SETS % rouge.home)
    print("Reading the pictures")
    s = job("read", 15)
    must(same, "the card and the processor give the same answers")
    must(whole, "the reader for whole sets sees what is in the pictures")
    must(s["result"] and s["result"][0], "the pictures are read")
    must(until(lambda: helper()["ready"] and helper()["pictures"] == 3, 120), "the search has all three")
    print("       " + json.dumps(helper()))
    finding()
    print("Faces")
    face = "/img?mode=thumb&u=" + urllib.parse.quote(f"http://127.0.0.1:{C.PICTURES}/astronaut.png", safe="")
    cat = "/img?mode=thumb&u=" + urllib.parse.quote(f"http://127.0.0.1:{C.PICTURES}/chelsea.png", safe="")
    number = get("/looks/setfaces", {"srcs": [face, cat]})["job"]

    def scores():
        s = get(f"/looks/setfaces?job={number}&q=smiling")
        return s["done"] == 2 and s
    must(until(scores, 120), "the faces in a set are read")
    print("       " + json.dumps(scores()))
    must(scores()["scores"][0] > .5 > scores()["scores"][1], "the astronaut smiles, the cat doesn't")


def finding():
    for tid, (words, _) in SETS.items():
        found = get("/api/search?mix=1&strict=2&q=" + urllib.parse.quote(words))
        must("looks_note" not in found and [r["tid"] for r in found["results"]][:1] == [tid], f"\"{words}\" finds the right picture, and it isn't in the title")


def main():
    if C.answers() or until(helper, 1):
        raise SystemExit("Something already answers on port 8642 or 8643.")
    program = os.path.abspath(sys.argv[1])
    if not C.MAC:                                       # online machines can't mount an AppImage
        subprocess.run([program, "--appimage-extract"], cwd=os.path.dirname(program), check=True, stdout=subprocess.DEVNULL)
        program = os.path.join(os.path.dirname(program), "squashfs-root", "app", "Rouge")
    threading.Thread(target=C.PictureHost(("127.0.0.1", C.PICTURES), Pictures).serve_forever, daemon=True).start()
    rouge = C.Rouge(program)
    if NO_CARD:
        tools = os.path.join(rouge.home, "tools")
        os.makedirs(tools)
        shutil.copy(shutil.which("true"), os.path.join(tools, "nvidia-smi"))
        rouge.env["PATH"] = tools + os.pathsep + os.environ["PATH"]
    try:
        os.makedirs(rouge.library)
        three_sets(rouge)
        rouge.start("--background")
        setting_up(rouge)
        if NO_CARD:
            without_card(rouge)
        else:
            with_card(rouge)
        print("Closing and opening it again")
        rouge.stop()
        must(until(lambda: not up(), 10), "picture search ends with it")
        rouge.start("--background")
        must(until(lambda: helper() and (NO_CARD or helper()["ready"]), 180), "picture search comes back with it")
        if not NO_CARD:
            finding()
        rouge.stop()
        must(until(lambda: not up(), 10), "and ends with it again")
        print("Everything works.")
    except BaseException:
        log_of(rouge)
        raise
    finally:
        if rouge.running and rouge.running.poll() is None:
            rouge.running.kill()
        shutil.rmtree(rouge.home, ignore_errors=True)


def up():
    try:
        return bool(helper())
    except OSError:
        return False


if __name__ == "__main__":
    main()
