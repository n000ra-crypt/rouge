#!/usr/bin/env python3
"""Rouge: local search + galleries for the forum's photo sets.

Keeps its own SQLite/FTS5 index from the forum's gallery feed on viper.click, watches for new threads in the
background, shows sets as galleries and passes pictures through a disk cache.

Usage:  python viper_app.py [port] [--background]     (default port 8642; on Windows search_setup.py has two more)
Importing this file starts nothing: the picture-search programs borrow its feed and picture-host code.
"""
import ctypes
import gzip
import hashlib
import hmac
import http.client
import io
import json
import math
import os
import queue
import random
import re
import secrets
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import islice
from socketserver import TCPServer
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlparse, urlsplit

from PIL import Image, ImageOps

import name_finder
import search_words

VERSION = "1.3.0"                   # the exe, the installer and the Mac app take theirs from here
RELEASES = "https://github.com/n000ra-crypt/rouge/releases/latest"
BASE = "https://viper.to"           # only for the "viper.to" link on a set
FEED_HOST = "viper.click"           # the app's only source of threads
BACKGROUND = "--background" in sys.argv[1:]     # start without opening the page
PORT = int(next((a for a in sys.argv[1:] if a.isdigit()), 8642))
RUN_ID = str(int(time.time())).encode()         # which start of Rouge this is: ui.html plays the intro once per start
WINDOWS, MAC, BUILT = sys.platform == "win32", sys.platform == "darwin", getattr(sys, "frozen", False)     # BUILT: the exe or the app
NO_FEED = bool(os.environ.get("ROUGE_NO_FEED"))         # check_build.py: no crawling, and no way out to the forum or the picture sites
if NO_FEED:
    _MAY = tuple(os.environ.get("ROUGE_TEST_HOSTS", "").split())       # check_search.py: where picture search is fetched from

    def _stay_here(address, *args, _connect=socket.create_connection, **kw):
        """In the place of socket.create_connection, which every request goes through."""
        if address[0] not in ("127.0.0.1", "localhost", urlsplit(os.environ.get("ROUGE_UPDATES", "")).hostname) and \
                not any(f".{address[0]}".endswith("." + name) for name in _MAY):
            raise OSError(f"ROUGE_NO_FEED: {address[0]} is not asked")
        return _connect(address, *args, **kw)
    socket.create_connection = _stay_here


def own_folder():
    """Where the library, the cache and the password live: next to Rouge.exe (not in its temporary unpack folder), or next to
    this file. The Mac and Linux apps can't be written into, so there it is the folder the system has for this."""
    if WINDOWS or not BUILT:
        return os.path.dirname(os.path.abspath(sys.executable if BUILT else __file__))
    folder = os.path.join(os.path.expanduser("~/Library/Application Support" if MAC else os.environ.get("XDG_DATA_HOME") or "~/.local/share"),
                          "Rouge")
    os.makedirs(folder, exist_ok=True)
    return folder


HERE = own_folder()
FOLDERS = [f for f in (HERE, getattr(sys, "_MEIPASS", None)) if f]     # files next to the exe win over the bundled ones
CACHE_DIR = os.path.join(HERE, "cache", "img")
LOG_FILE = os.path.join(HERE, "throttle.log")
FAV_BACKUPS = os.path.join(HERE, "Favourites backup")
SCOPE = (235, 304, 238)             # Adult Photo Sets, Hardcore Photo Sets, and its archive: nothing else is kept
PROBE_WORKERS = 12                  # parallel feed requests during a full crawl (user's limit: keep <= 12)
WATCH_WORKERS = 2                   # ...and while only watching for new threads
FEED_MAX_PER_SEC = 20               # cap on all feed requests together (user's choice)
PROBE_CHUNK, FRONTIER_MARGIN = 4000, 20_000     # numbers per crawl batch / checked past the newest known thread
START_AT = 16_520_000                # an empty library starts around here (threads of December 2026), not at number 1
WATCH_EVERY, WATCH_STEP = 3 * 3600, 100         # look for new threads this often, this many numbers at a time
MISS_RUN_CHECK = 30                 # this many "no such thread" in a row: check that the feed isn't refusing us
THREAD_TTL = RETRY_LATER = 30 * 60  # a gallery is kept this long / a picture that wouldn't come is left alone this long
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
DB = WORDS = None                   # opened by main()


if BUILT and not WINDOWS:           # these apps carry the list of trusted sites with them: every system keeps its own elsewhere
    import certifi
    ssl._create_default_https_context = lambda: ssl.create_default_context(cafile=certifi.where())


def attempt(fn, *args, default=None):
    """fn(*args), or `default` when it fails: for everything that's nice to have but not needed."""
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001
        return default


def in_background(fn):
    threading.Thread(target=fn, daemon=True).start()


def every(seconds, job, first=0):
    """Run job() for ever on its own thread; an error is noted and never ends it."""
    def loop():
        time.sleep(first)
        while True:
            try:
                job()
            except Exception as e:  # noqa: BLE001
                log_line(f"{job.__name__}: {type(e).__name__}: {e}")
                time.sleep(20)
            time.sleep(seconds)
    in_background(loop)


def log_line(text):
    """Append one dated line to throttle.log, rotating it at 200 KB."""
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 200_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}\n")
    except OSError:
        pass


def read_file(path):
    with open(path, "rb") as f:
        return f.read()


def write_file(path, data):
    """All or nothing: a crash half-way leaves the old file."""
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def day(ago):
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - ago * 86400))


def marks(items):
    return ",".join("?" * len(items))


# ---- downloads -----------------------------------------------------------------------------------

def _headers(extra=None):
    return {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            **(extra or {})}


def _unzip(data):
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def _clean(url):
    return quote(url, safe=":/?&=%#~@;+,$!*'()[]")          # addresses with accents


def fetch(url, binary=False, retries=2, timeout=40, headers=None, form=None):
    """A page (str) or file (binary=True: bytes), with retries; 404 raises at once. form = sent as a filled-in form."""
    url, err = _clean(url), None
    data = urlencode(form).encode() if form else None
    if form:
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Referer": url, **(headers or {})}
    for n in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, _headers(headers)), timeout=timeout) as r:
                got = _unzip(r.read())
            return got if binary else got.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            if getattr(e, "code", 0) == 404:
                raise
            err = e
        time.sleep(1.5 * (n + 1) + random.uniform(0, 1))
    raise RuntimeError(f"fetch failed for {url}: {err}")


def _try_fetch(url, **kw):
    return attempt(lambda: fetch(url, binary=True, **kw))


# Pictures: connections are kept open and reused (0.1 s instead of 0.6 s each), a site that doesn't answer is left
# alone for a while, and a picture that is gone isn't asked for again and again.
_pic_lock, _ssl_ctx = threading.Lock(), ssl._create_default_https_context()
_pic_idle = {}                      # (scheme, host) -> [(connection, last used), ...]
_pic_sems = {}                      # site -> 8 downloads at once, so one slow site can't take every slot
_site_bad = {}                      # site -> (failures in a row, left alone until)
_pic_gone = {}                      # address -> until when not to ask again
_pic_last_ok = 0.0                  # when any site last answered: tells "this site is down" from "we're offline"


def _host_of(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _site_of(url):
    return ".".join(_host_of(url).split(".")[-2:])


def site_down(url):
    """True for sites that are gone, or that just failed three times in a row."""
    site = _site_of(url)
    return site in DEAD_HOSTS or _site_bad.get(site, (0, 0))[1] > time.time()


def not_coming(url):
    return site_down(url) or _pic_gone.get(url, 0) > time.time()


def _pic_request(url, timeout):
    """(status, headers, bytes) of one address, over a kept-open connection when there is one."""
    u = urlsplit(url)
    pool = _pic_idle.setdefault((u.scheme, u.netloc), [])
    for fresh in (False, True):
        conn = None
        with _pic_lock:
            while pool and not conn:
                c, at = pool.pop()
                if time.time() - at < 25 and not fresh:
                    conn = c
                else:
                    c.close()
        kept = conn is not None
        try:
            if not kept:                                    # 6 s to answer at all, longer for the picture itself
                conn = (http.client.HTTPSConnection(u.netloc, timeout=6, context=_ssl_ctx) if u.scheme == "https"
                        else http.client.HTTPConnection(u.netloc, timeout=6))
                conn.connect()
                conn.sock.settimeout(timeout)
            conn.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), headers=_headers())
            r = conn.getresponse()
            data = r.read()
        except Exception:
            conn.close()
            if kept:                                        # the site had closed the kept one: once more, anew
                continue
            raise
        with _pic_lock:
            if r.will_close or len(pool) >= 8:
                conn.close()
            else:
                pool.append((conn, time.time()))
        return r.status, r.headers, data


def fetch_picture(url, timeout=20):
    """A picture's bytes, or None. Never waits long: see site_down() and _pic_gone."""
    global _pic_last_ok
    first = url = _clean(url).split("#")[0]
    web = ("http://", "https://")
    if not url.startswith(web) or not_coming(url):
        return None
    site = _site_of(url)
    with _pic_lock:
        sem = _pic_sems.setdefault(site, threading.Semaphore(8))
        if len(_pic_gone) > 20000:
            _pic_gone.clear()
    with sem:
        for last_try in (False, True):
            if site_down(url):                              # it went down while this one waited its turn
                return None
            try:
                for _hop in range(6):
                    status, headers, data = _pic_request(url, timeout)
                    if status not in (301, 302, 303, 307, 308) or not headers.get("Location"):
                        break
                    url = _clean(urljoin(url, headers["Location"]))
                    if not url.startswith(web):
                        return None
            except Exception:  # noqa: BLE001  no answer
                with _pic_lock:
                    n = _site_bad.get(site, (0, 0))[0] + 1
                    online = time.time() - _pic_last_ok < 60
                    _site_bad[site] = (n, time.time() + (1800 if online else 20) if n >= 3 else 0)
                _pic_gone[first] = time.time() + 60
                return None
            _site_bad.pop(site, None)
            _pic_last_ok = time.time()
            if status == 200 and data:
                return _unzip(data)
            if status in (404, 410):
                _pic_gone[first] = time.time() + 86400
                return None
            if status < 500 and status != 429:
                break
            if not last_try:                                # busy: once more
                time.sleep(1 + random.uniform(0, .5))
                url = first
    _pic_gone[first] = time.time() + 120
    return None


# ---- studios and logos ---------------------------------------------------------------------------

def _norm_name(s):
    """"Naughty America" == "NaughtyAmerica" == "naughtyamerica"."""
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _studio_key(s):
    """"Bang Bros", "BangBros.com" and "bangbros" are one studio."""
    return _norm_name(re.sub(r"[ ._](?:com|net|org|xxx)$", "", (s or "").strip(), flags=re.I))


# logos/<studio key>.svg|png: drop a file in and it's used within a minute. Shown in plain white;
# <studio key>.color.png keeps its own colours.
LOGO_ALIASES = {"blackedraw": "blacked", "vixenraw": "vixen", "wickedpictures": "wicked",
                "littlecapricedreams": "littlecaprice"}
_logo_files = (0.0, {})


def local_logo(name):
    """"/logos/..." for a studio with a logo file, else ''."""
    global _logo_files
    if time.time() - _logo_files[0] > 60:
        _logo_files = (time.time(), {f.split(".")[0].lower(): f"/logos/{f}" for base in reversed(FOLDERS)
                                     for f in sorted(attempt(os.listdir, os.path.join(base, "logos"), default=()))
                                     if f.lower().endswith((".svg", ".png"))})
    key = _studio_key(name)
    return _logo_files[1].get(key) or _logo_files[1].get(LOGO_ALIASES.get(key, ""), "")


# Studio names the forum glues to the front of titles ("BangBros Jillian ..."); new ones from the feed are added.
KNOWN_STUDIOS = set("""BangBros BJRaw NaughtyAmerica GlowingDesire 50PlusMILFs GotFilled Reptyle Penthouse WickedPictures
    DevilsFilm TeenMegaWorld EvilAngel SexMex CumLouder AllOver30 PornBox TeenyTaboo Brazzers BlackedRaw OnlyTarts AVJiali
    40SomethingMag FacialAbuse SexArt RealityJunkies NewSensations DoubleTeamedTeens Private PornPlus Angels.Love
    CumSwappingSis BrattyMILF NubileFilms KarupsHA CastingCouch-X Exotic4K Diabolic Petite18 60PlusMILFs TushyRaw Tushy
    X-Art PureMature 21Sextury Hamezo HomeGrownEurope AMKingdom PornWorld PremiumPass Wifey Stunning18 BlacksOnBlondes
    MyFamilyPies HardX HungarianHoneys HussiePass ClubSweethearts JulesJordan NaughtyMag 18eighteen""".split())


def _studio_from_prefix(pfx):
    """The forum's tag -> studio name: "Blacked_com" -> "Blacked"."""
    return re.sub(r"_com$|_net$|_xxx$", "", pfx or "", flags=re.I).replace("_", " ").strip()


# ---- reading titles ------------------------------------------------------------------------------

MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
DATE_RE = re.compile(rf"\((?:({MONTHS})\s*-?\s*(\d{{1,2}})\s*-\s*(\d{{4}})|({MONTHS})\s+(\d{{1,2}}),\s*(\d{{4}}))\)")
SITE_RE = r"^([A-Za-z0-9][A-Za-z0-9.\- ]{0,38}?(?:com|net|org))\s*[-–]"
PERF_RE = re.compile(r"^([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,2})\s*(?:[.,]\s|\s+[-–]\s+)")
VIDEO_TITLE_RE = re.compile(r"\b(mp4|avi|mkv|mov|wmv|m4v)\b|\d{3,4}p\b|xxx\[xc\]|video feed", re.I)
VIDEO_FORUM_RE = re.compile(r"video|movies|feed|filesmonster", re.I)


def _split_date(t):
    """(title without its "(Feb 27, 2024)", "2024-02-27" or '')."""
    m = DATE_RE.search(t)
    if not m:
        return t, ""
    mon, d, year = (g for g in m.groups() if g)
    return (t[:m.start()] + " " + t[m.end():]).strip(), f"{year}-{MONTHS.split('|').index(mon) + 1:02d}-{int(d):02d}"


def extract_performer(title):
    """Leading star name: 'Ava - ...', 'Ava Example. ...', 'Ava Example POV, ...'."""
    m = PERF_RE.match(unescape(title or "").strip())
    words = m.group(1).split() if m else []
    if len(words) > 1 and words[-1].isupper() and len(words[-1]) > 2:       # "POV" is not a name
        words.pop()
    return " ".join(words)


def parse_title(raw):
    """{title, studio, performer, brand, date} of "Studio.com - Series ... Ava Example (Feb 27, 2024)"."""
    t, studio = unescape(raw).strip(), ""
    rest, date = _split_date(t)
    site, brand = re.match(SITE_RE + r"\s*(.*)$", rest), re.match(SITE_RE, t)
    dash = re.match(r"^([A-Za-z0-9.]{1,30})\s+-\s+(.*)$", rest)
    if site:                                                # "Something.com - ..."
        studio, rest = site.group(1).replace("-", "."), site.group(2)
    elif dash:                                              # "StudioName - ..."
        studio, rest = dash.groups()
    performer = extract_performer(t)
    last = re.search(r"\(([^)]{3,60})\)\s*$", rest)         # a trailing "(Name)" that isn't a date
    if not performer and last and not re.match(rf"({MONTHS})|\d", last.group(1)):
        performer = last.group(1).strip()
    return {"title": t, "studio": studio.strip(" -"), "performer": performer, "date": date,
            "brand": brand.group(1).replace("-", ".").strip() if brand else ""}


# Titles read "Studio - Name - ...", and sets without the forum's studio tag used to get the studio stored as the
# model, a one-word model as the studio, or no model at all. NameBook puts that right.
_SEG = re.compile(r"\s+[-–|]\s+|\s*[-–|]\s+|\s+[-–|]\s*")
_LEAD_DATE = re.compile(r"^\s*[\[(]?(?:\d{2,4}[-./]\d{1,2}[-./]\d{1,4}|\d{4,})[\])]?[\s:,-]*")
# Tainster titles name one of its sister sites before the model: "Tainster SisterSite Ava Example ..."
SISTER_SITES = {"tainster": ("cumsquad", "fcs", "fullycloathedsex", "leonyaprill", "madsexparty", "orgasmatics", "pah",
                             "pornostarsathome")}


def _drop_sister(title, studio):
    """The title without the sister site's name behind the studio."""
    names = SISTER_SITES.get(_studio_key(studio))
    return title if not names else re.sub(
        rf"(?i)^(\W*{re.escape(studio.strip())}\W+)(?:{'|'.join(map(re.escape, names))})\b\W*", r"\1", title or "")


def tally(d, k, n=1):
    d[k] = d.get(k, 0) + n


class NameBook:
    """What the library itself says about each name: how often it's a studio, how often a model."""

    def __init__(self, rows):                               # rows: (title, studio, performer)
        self.st, self.pf, spelled, studios, low, up = {}, {}, {}, {}, {}, {}
        for title, studio, perf in rows:
            for w in set(re.findall(r"[A-Za-z]+", title or "")):
                tally(low if w.islower() else up, w.lower())
            a, b = _studio_key(studio), _studio_key(perf)
            if a == b:                                      # the same word in both says nothing about which it is
                continue
            if a:
                tally(self.st, a)
            if b:
                tally(self.pf, b)
                w = " ".join(perf.split())
                if 2 <= len(w.split()) <= 3:
                    tally(spelled.setdefault(w.lower(), {}), w)
                    studios.setdefault(w.lower(), set()).add(a)

        def reads_as_name(k):                               # "Summer Dreams" is a series, not a person
            words = k.split()
            plain = sum(low.get(w, 0) >= 5 and low.get(w, 0) > 0.02 * up.get(w, 0) for w in words)
            return plain == 0 or (plain < len(words) and len(studios[k]) >= 2)

        # full names on 2+ sets that aren't studios: safe to recognise anywhere in a title
        self.full = {k: max(v, key=v.get) for k, v in spelled.items()
                     if sum(v.values()) >= 2 and not self.is_studio(k) and reads_as_name(k)}

    def _mostly(self, s, this, other):
        k = _studio_key(s)
        return bool(k) and this.get(k, 0) >= 3 and this.get(k, 0) > 3 * other.get(k, 0)

    def is_studio(self, s):
        return self._mostly(s, self.st, self.pf)

    def is_model(self, s):
        return self._mostly(s, self.pf, self.st)

    def body(self, title, *studios):
        """The title without the studio in front ("Studio - Studio - Name - ..." -> "Name - ...")."""
        t = unescape(title or "").strip()
        keys = {_studio_key(s) for s in studios if s} - {""}
        for _ in range(3):
            parts = _SEG.split(t, maxsplit=1)
            if len(parts) < 2 or not parts[1].strip() or not (_studio_key(parts[0]) in keys or self.is_studio(parts[0])):
                break
            t = parts[1].strip()
        return t

    def model_in(self, body):
        """The first known full name in the title, else ''."""
        w = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?|\d+|[^\w\s]", body)
        for i in range(len(w) - 1):
            for size in (3, 2):
                part = w[i:i + size]
                hit = self.full.get(" ".join(part).lower()) if len(part) == size else None
                if hit and all(x[:1].isupper() for x in part):
                    return hit
        return ""

    def sort_out(self, title, studio, perf, brand=""):
        """(studio, performer) with mix-ups put right; anything unclear stays as it was."""
        sk, pk = _studio_key(studio), _studio_key(perf)
        title = _drop_sister(title, studio)
        if pk in SISTER_SITES.get(sk, ()):                  # a sister site stored as the model
            perf = pk = ""
        if studio and self.is_model(studio) and (not perf or sk == pk or self.is_studio(perf)):     # swapped
            return (perf if perf and sk != pk else brand if not self.is_model(brand) else ""), studio
        if perf and (sk == pk or self.is_studio(perf)):     # the studio stored as the model
            studio, perf = studio or perf, ""
        elif perf and studio and len(sk) >= 4 and pk.startswith(sk) and " " in perf:    # "Studio First Last"
            w = perf.split()
            n = next((n for n in range(1, len(w)) if _studio_key(" ".join(w[:n])) == sk), 0)
            perf = " ".join(w[n:]) if n else perf
        return studio, perf or self.model_in(_LEAD_DATE.sub("", self.body(title, studio, brand)))


# "Browse by word": every meaningful word in the titles, except filler; clicks push a word up
KW_STOP = set("""the and for with you your his her she hers him out from into this that some all one two three its are was
    were been being have has had not but off over very just like more most what when where who why how any only own same such
    than then there here too also get got gets give take see look watch part parts series episode vol volume new latest first
    last next full hd sd xxx mp4 avi mkv mov wmv video videos feed thread threads post posts pics pic photos photo pictures
    picture set sets gallery galleries images image www com net org http https html php jan feb mar apr may jun jul aug sep
    oct nov dec january february march april june july august september october november december""".split())


def extract_keywords(title):
    """The meaningful words of a title, without its site, date and leading star name."""
    t, _date = _split_date(unescape(title or "").strip())
    site = re.match(SITE_RE + r"\s*(.*)$", t)
    rest = site.group(2) if site else t
    for w in extract_performer(t).lower().split():
        i = rest.lower().find(w)
        if i >= 0:
            rest = rest[:i] + " " + rest[i + len(w):]
    words = (w.strip("'-") for w in re.findall(r"[a-z][a-z'\-]{2,}", rest.lower()))
    return list(dict.fromkeys(w for w in words if len(w) >= 3 and w not in KW_STOP))


# ---- the library (SQLite + FTS5) -----------------------------------------------------------------

FIELDS = ("tid", "url", "forum_id", "kind", "title", "studio", "brand", "performer", "date",
          "previews", "body", "views", "replies", "last_img", "user", "lastpost")
COLS = ",".join(FIELDS)
SETS = f"SELECT {COLS} FROM threads "
STUDIO = "COALESCE(NULLIF(studio,''), brand, '')"
PHOTO = "COALESCE(kind,'photo') != 'video'"
SORT_SQL = {"date": "date", "views": "views", "replies": "replies", "forum": "forum_id", "title": "title COLLATE NOCASE",
            "lastpost": "lastpost COLLATE NOCASE", "user": "user COLLATE NOCASE"}
_FTS_OLD = "INSERT INTO threads_fts(threads_fts, rowid, title, studio, performer, body) " \
           "VALUES ('delete', old.tid, old.title, old.studio, old.performer, old.body);"
_FTS_NEW = "INSERT INTO threads_fts(rowid, title, studio, performer, body) " \
           "VALUES (new.tid, new.title, new.studio, new.performer, new.body);"
SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS threads(tid INTEGER PRIMARY KEY, url TEXT DEFAULT '', forum_id INT,
        kind TEXT DEFAULT 'photo', title TEXT DEFAULT '', studio TEXT DEFAULT '', performer TEXT DEFAULT '',
        date TEXT DEFAULT '', previews TEXT DEFAULT '', body TEXT DEFAULT '', views INT DEFAULT 0, replies INT DEFAULT 0,
        brand TEXT DEFAULT '', last_img TEXT DEFAULT '', user TEXT DEFAULT '', lastpost TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_forum ON threads(forum_id);
    CREATE INDEX IF NOT EXISTS idx_kind ON threads(kind);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS history(tid INTEGER PRIMARY KEY, n INT DEFAULT 1, at REAL);
    CREATE TABLE IF NOT EXISTS favs(tid INTEGER PRIMARY KEY, at REAL);
    -- favourite pictures, keyed "i:<imx id>" / "p:<page>" / "u:<url>" (same as the page)
    CREATE TABLE IF NOT EXISTS img_favs(k TEXT PRIMARY KEY, tid INT DEFAULT 0, thumb TEXT DEFAULT '', at REAL);
    -- names as they were before tidy_names() / models worked out for sets whose title was unclear (how = by which means)
    CREATE TABLE IF NOT EXISTS names_before(tid INTEGER PRIMARY KEY, studio TEXT, performer TEXT);
    CREATE TABLE IF NOT EXISTS names_found(tid INTEGER PRIMARY KEY, performer TEXT, how TEXT);
    -- everyone in a set with several models: "Ava Example, Bea Sample"
    CREATE TABLE IF NOT EXISTS casts(tid INTEGER PRIMARY KEY, names TEXT, how TEXT);
    -- crop point ("62% 31%") per photo ever served, same keys as img_favs / better photos for "Most wanted"
    CREATE TABLE IF NOT EXISTS focals(k TEXT PRIMARY KEY, focal TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS star_pics(name TEXT PRIMARY KEY, url TEXT DEFAULT '', at REAL);
    CREATE TABLE IF NOT EXISTS searches(q TEXT PRIMARY KEY, n INT DEFAULT 1, at REAL);
    CREATE TABLE IF NOT EXISTS kw_clicks(w TEXT PRIMARY KEY, n INT DEFAULT 0);
    CREATE VIRTUAL TABLE IF NOT EXISTS threads_fts USING fts5(
        title, studio, performer, body, content='threads', content_rowid='tid');
    CREATE TRIGGER IF NOT EXISTS threads_ai AFTER INSERT ON threads BEGIN {_FTS_NEW} END;
    CREATE TRIGGER IF NOT EXISTS threads_ad AFTER DELETE ON threads BEGIN {_FTS_OLD} END;
    CREATE TRIGGER IF NOT EXISTS threads_au AFTER UPDATE OF title, studio, performer, body ON threads
        BEGIN {_FTS_OLD} {_FTS_NEW} END;"""


def _row_to_entry(r):
    e = {k: (v or "") for k, v in zip(FIELDS, r)}
    e.update(forum_id=r[2], views=r[11], replies=r[12], kind=r[3] or "photo", previews=json.loads(r[9]) if r[9] else [])
    return e


def _fold(rows):
    """[(name, count)] -> [{name, count}], biggest first, with case variants merged (biggest spelling names it)."""
    best = {}
    for name, n in rows:
        if n > best.get(name.strip().lower(), ("", 0))[1]:
            best[name.strip().lower()] = (name.strip(), n)
    return [{"name": v[0], "count": v[1]} for v in sorted(best.values(), key=lambda v: -v[1])]


def _show_picture(th, url):
    """Put the picture that matched the search on the set's card."""
    th["last_img"], th["previews"] = url, [url] + [p for p in th["previews"] if p != url]


def _phrase(words):
    """The words as one exact phrase for the full-text search."""
    return '"' + words.replace('"', " ") + '"'


def _in_cast(name):
    """SQL + value: sets with this full name in their cast."""
    like = re.sub(r"([\\%_])", r"\\\1", name.lower())
    return "', '||LOWER(names)||',' LIKE ? ESCAPE '\\'", f"%, {like},%"


def fav_backups():
    """The saved copies of the favourites, oldest first (the date is in the name)."""
    return sorted(os.path.join(FAV_BACKUPS, f) for f in attempt(os.listdir, FAV_BACKUPS, default=())
                  if f.startswith("favourites ") and f.endswith(".json"))


class _Rows(list):
    """The rows of a finished SELECT, read like a cursor."""
    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


class _SharedConn:
    """The one library connection, safe to use from every thread: a lookup is run AND read to the end under the
    lock. Two searches at once (phone + PC) used to break each other's reads."""
    def __init__(self, conn, lock):
        self._conn, self._lock = conn, lock

    def execute(self, sql, params=()):
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur if cur.description is None else _Rows(cur.fetchall())


def kept(seconds):
    """A DbIndex method whose answer is kept this long (drop_caches() forgets them all)."""
    def wrap(fn):
        def run(self):
            hit = self.cache.get(fn.__name__)
            if not hit or time.time() - hit[0] >= seconds:
                hit = self.cache[fn.__name__] = (time.time(), fn(self))
            return hit[1]
        return run
    return wrap


class DbIndex:
    book = finder = None                    # NameBook and NameFinder, once tidy_names() has run
    # the home page's studio rows: the user's own picks first, then the average place on four "best studio" lists
    # (Dec 2026), then whoever has been busiest lately
    PINNED = ["blacked", "blackedraw", "vixen", "vixenraw", "tushy", "tushyraw", "deeper"]
    RANKED = {"evilangel": 1.75, "roccosiffredi": 2, "vixen": 2, "realitykings": 3, "devilsfilm": 3, "xempire": 4,
              "julesjordanvideo": 14 / 3, "julesjordan": 14 / 3, "lethalhardcore": 4, "naughtyamerica": 5, "adamandeve": 5,
              "zerotolerance": 5, "brazzers": 5.5, "bangbros": 6, "newsensations": 7, "wicked": 8, "girlfriendsfilms": 8,
              "buttman": 8, "deeper": 9, "blacked": 9, "blackedraw": 9, "mofos": 9, "elegantangel": 7.5,
              "digitalplayground": 10, "adulttime": 11.5, "tushy": 12, "tushyraw": 12}

    def __init__(self, path):
        self.lock = threading.RLock()
        self.cache, self.name_cache = {}, {}
        self._home, self._home_busy = None, threading.Lock()    # (time, home page) / one renewal at a time
        raw = sqlite3.connect(path, check_same_thread=False)
        for sql in ("busy_timeout=30000", "journal_mode=WAL", "synchronous=NORMAL"):
            raw.execute("PRAGMA " + sql)
        raw.executescript(SCHEMA)
        self.raw, self.conn = raw, _SharedConn(raw, self.lock)
        self.removed = {r[0] for r in attempt(self.all, "SELECT tid FROM threads_removed", default=())}    # dead sets stay out
        self.forums = attempt(json.loads, self.meta_get("forums", "[]"), default=[])    # [{id, name}]

    # -- reading and writing --
    def all(self, sql, *params):
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql, *params):
        """The first value of the first row, or None."""
        r = self.conn.execute(sql, params).fetchone()
        return r[0] if r else None

    def write(self, sql, rows):
        """Run sql for each row; returns how many library rows changed."""
        with self.lock:
            n = self.raw.executemany(sql, rows).rowcount
            self.raw.commit()
            return n

    def meta_get(self, k, default=None):
        v = self.one("SELECT v FROM meta WHERE k=?", k)
        return default if v is None else v

    def meta_set(self, k, v):
        self.write("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", [(k, str(v))])

    def count(self):
        return self.one("SELECT COUNT(*) FROM threads")

    def has(self, tid):
        return self.one("SELECT 1 FROM threads WHERE tid=?", tid) is not None

    def get(self, tid):
        return self.by_tids([tid]).get(tid)

    def by_tids(self, tids, where="1", params=()):
        """{thread number: set}, in the order asked; those that don't fit `where` are left out."""
        tids, got = list(tids), {}
        for i in range(0, len(tids), 500):
            part = tids[i:i + 500]
            got.update((r[0], r) for r in self.all(f"{SETS} WHERE tid IN ({marks(part)}) AND {where}", *part, *params))
        return {t: _row_to_entry(got[t]) for t in tids if t in got}

    def drop_caches(self):
        self.cache.clear()
        self.name_cache.clear()
        self.home_stale()

    # -- names --
    def missing_name(self, tid, title, studio, brand):
        """The model of a set without one, read from its title; '' when that isn't clear."""
        name, how = self.finder.find(_drop_sister(title, studio), studio, brand) if self.finder else ("", "")
        if not name or self.book.is_studio(name) or how in ("known name", "first name alone, more after"):
            return ""               # (the first is often a second person, the other often misses a last name)
        self.write("INSERT OR IGNORE INTO names_found(tid,performer,how) VALUES(?,?,?)", [(tid, name, "title: " + how)])
        return name

    def cast(self, tid):
        """Everyone in a set with several models, as a list of names; [] for the other sets."""
        return [n for n in (self.one("SELECT names FROM casts WHERE tid=?", tid) or "").split(", ") if n]

    def cast_tids(self, name):
        where, like = _in_cast(name)
        return {r[0] for r in self.all(f"SELECT tid FROM casts WHERE {where}", like)}

    def add_entries(self, entries):
        for e in entries if self.book else ():              # new sets: model and studio the right way round
            e["studio"], e["performer"] = self.book.sort_out(e["title"], e["studio"], e["performer"], e["brand"])
            found = self.one("SELECT performer FROM names_found WHERE tid=?", e["tid"])
            if found is not None:                           # settled before ("" = nobody, or a cast)
                e["performer"] = found
            elif not e["performer"] and e["kind"] == "photo":
                e["performer"] = self.missing_name(e["tid"], e["title"], e["studio"], e["brand"])
            cast = self.cast(e["tid"])                      # a set read again keeps its cast findable
            if cast:
                e["body"] = "\nCast: " + ", ".join(cast)
        self.write(f"INSERT OR REPLACE INTO threads({COLS}) VALUES({marks(FIELDS)})",
                   [[json.dumps(e[k]) if k == "previews" else e[k] for k in FIELDS] for e in entries])

    def tidy_names(self):
        """Put mixed-up models and studios right across the library; what was there before stays in names_before."""
        rows = self.all("SELECT tid,title,COALESCE(studio,''),COALESCE(performer,''),COALESCE(brand,''),"
                        "COALESCE(kind,'photo') FROM threads")
        self.book = NameBook((t, st, pf) for _tid, t, st, pf, _b, _k in rows)
        self.finder = name_finder.NameFinder([(t, st, b, pf) for _tid, t, st, pf, b, _k in rows], WORDS.real)
        found, changed = dict(self.all("SELECT tid, performer FROM names_found")), []
        for tid, title, st, pf, brand, kind in rows:
            new = (st, found[tid]) if tid in found else self.book.sort_out(title, st, pf, brand)
            if tid not in found and not new[1] and kind == "photo":
                new = (new[0], self.missing_name(tid, title, new[0], brand))
            if new != (st, pf):
                changed.append((tid, st, pf, *new))
        if changed:
            self.write("INSERT OR IGNORE INTO names_before(tid,studio,performer) VALUES(?,?,?)", [c[:3] for c in changed])
            for i in range(0, len(changed), 2000):          # in pieces: searches get their turn in between
                self.write("UPDATE threads SET studio=?, performer=? WHERE tid=?",
                           [(c[3], c[4], c[0]) for c in changed[i:i + 2000]])
            self.drop_caches()

    @kept(600)
    def _names(self):
        """(sets per full name, sets per beginning of a name: "ava", "ava example")."""
        full, start = {}, {}
        casts = [(n, 1) for (names,) in self.all("SELECT LOWER(names) FROM casts") for n in names.split(", ")]
        for name, c in self.all("SELECT LOWER(performer), COUNT(*) FROM threads WHERE performer<>'' "
                                "GROUP BY LOWER(performer)") + casts:
            w = name.split()
            tally(full, " ".join(w), c)
            for k in range(1, len(w) + 1):
                tally(start, " ".join(w[:k]), c)
        return full, start

    def _match(self, words, sql="SELECT rowid FROM threads_fts WHERE threads_fts MATCH ?", *params):
        """Rows of a full-text search; none when the words can't be searched for."""
        try:
            return self.all(sql, words, *params)
        except sqlite3.OperationalError:
            return []

    def _mentions(self, words):
        """How many sets mention exactly these words, in this order."""
        n = self._match(_phrase(words), "SELECT COUNT(*) FROM threads_fts WHERE threads_fts MATCH ?")
        return n[0][0] if n else 0

    def is_person(self, words):
        """True when these words are a model's name. A full name counts even with a single set, unless the words
        mostly turn up in other people's titles; a first name alone needs 3 sets and has to be mostly used as a name."""
        full, start = self._names()
        words = " ".join((words or "").lower().split())
        n = (" " in words and full.get(words, 0)) or start.get(words, 0)
        if " " in words:
            return n >= 1 and n >= 0.1 * self._mentions(words)
        return len(words) >= 3 and n >= 3 and n >= 0.5 * self._mentions(words)

    def is_name(self, q):
        """True when the words are just a name or a studio (then picture matching would be noise): most sets that
        mention them are that person's / studio's. "Ava Example", "Ava", but not "blonde"."""
        q = " ".join((q or "").lower().split())
        if len(q) < 3:
            return True
        if q not in self.name_cache:
            named = self.one("SELECT COUNT(*) FROM threads WHERE LOWER(performer)=? OR LOWER(performer) LIKE ? "
                             "OR LOWER(studio)=? OR LOWER(brand)=?", q, q + " %", q, q)
            named += self.one("SELECT COUNT(*) FROM casts WHERE ', '||LOWER(names)||',' LIKE ? OR ', '||LOWER(names) LIKE ?",
                              f"%, {q},%", f"%, {q} %")
            self.name_cache[q] = named >= 3 and named >= 0.5 * self._mentions(q)
        return self.name_cache[q]

    def person_in(self, q, look_phrases=()):
        """'Ava Example smiling' -> ('ava example', 'smiling'); None when no part of q is a model's name, nothing is
        left to look for, or the rest is a name too. The longest name wins, wherever it stands. look_phrases = what
        the picture search understood ("red dress"): those words aren't taken for a name."""
        w = (q or "").lower().replace(",", " ").split()
        phrases = {p.lower() for p in look_phrases}
        look_words = {x for p in phrases for x in p.split()}
        for size in range(min(len(w) - 1, 5), 0, -1) if len(w) <= 14 else ():
            for i in range(len(w) - size + 1):
                name, look = " ".join(w[i:i + size]), " ".join(w[:i] + w[i + size:])
                if name not in phrases and not (size == 1 and name in look_words) and re.search(r"\w", look) \
                        and self.is_person(name):
                    return None if self.is_person(look) else (name, look)
        return None

    def person_tids(self, name):
        """Their photo sets, newest first: listed under their name, then as one of a cast, then (full names) sets
        with the name in the title."""
        name = " ".join(name.lower().split())
        like = re.sub(r"([\\%_])", r"\\\1", name) + " %"
        tids = self.all(f"SELECT tid FROM threads WHERE (LOWER(performer)=? OR LOWER(performer) LIKE ? ESCAPE '\\') "
                        f"AND {PHOTO} ORDER BY tid DESC", name, like)
        tids += [(t,) for t in sorted(self.cast_tids(name), reverse=True)]
        if " " in name:
            tids += self._match("title : " + _phrase(name), "SELECT t.tid FROM threads_fts f JOIN threads t ON t.tid=f.rowid "
                                f"WHERE threads_fts MATCH ? AND {PHOTO} ORDER BY t.tid DESC")
        return list(dict.fromkeys(t for (t,) in tids))

    def performer_named(self, q):
        """The performer whose name is exactly these words (any case), or None."""
        q = " ".join((q or "").split())
        if len(q) < 3:
            return None
        where, like = _in_cast(q)
        cast = self.one(f"SELECT names FROM casts WHERE {where} LIMIT 1", like) or ""
        return self.one("SELECT performer FROM threads WHERE LOWER(performer)=LOWER(?) LIMIT 1", q) or \
            next((n for n in cast.split(", ") if n.lower() == q.lower()), None)

    # -- studios and categories --
    @kept(600)
    def studio_groups(self):
        """studio key -> (name as most often written, sets, every spelling in lower case)."""
        out = {}
        for n, c in self.all(f"SELECT {STUDIO} nm, COUNT(*) FROM threads WHERE nm != '' GROUP BY nm"):
            out.setdefault(_studio_key(n), []).append((n, c))
        return {k: (max(v, key=lambda x: x[1])[0].strip(), sum(c for _n, c in v), {n.lower() for n, _c in v})
                for k, v in out.items()}

    def by_studio(self, name):
        """SQL + values: this studio's sets, in all its spellings."""
        g = self.studio_groups().get(_studio_key(name))
        names = sorted(g[2]) if g else [name.strip().lower()]
        return f"LOWER({STUDIO}) IN ({marks(names)})", names

    def all_studios(self):
        """Every studio with 2+ sets, A to Z, with its logo file ('' if there is none)."""
        return sorted(({"name": n, "count": c, "logo": local_logo(n)} for k, (n, c, _sp) in self.studio_groups().items()
                       if k and c >= 2 and not (self.book and self.book.is_model(n))), key=lambda s: s["name"].lower())

    @kept(600)
    def top_studios(self):
        return _fold(self.all("SELECT studio, COUNT(*) c FROM threads WHERE studio != '' GROUP BY studio ORDER BY c DESC"))[:24]

    @kept(3600)
    def forum_list(self):
        """The categories that have sets."""
        n = dict(self.all("SELECT forum_id, COUNT(*) FROM threads GROUP BY forum_id"))
        return [dict(f, count=n[f["id"]]) for f in self.forums if n.get(f["id"])]

    # -- search --
    def search(self, q, f, limit=60, offset=0, looks=None, person=None, leave=()):
        """f = filters: forum, studio, nm (a clicked studio), perf (a clicked name), since, until, sort, sdir.
        looks = picture matches, best first: [(tid, picture url)]. When given, they are mixed with the title matches
        into one list, each set tagged why it's there ("title", "pictures", "both").
        person = (their matching sets [(tid, picture url)], all their set numbers): a search like "<name> smiling".
        Their matches come first, then their other sets, then everyone else's.
        leave = words from "without ...": sets with one of them in the title stay out."""
        tokens = search_words.tokens(q)
        if len(tokens) > 1 and not (self.is_person(q) or _studio_key(q) in self.studio_groups()):
            tokens = search_words.telling(q)                # "with", "on", "the" say nothing about a set
        where, params = [PHOTO], []
        for name in filter(None, (f.get("studio"), f.get("nm"))):
            cond, names = self.by_studio(name)
            where.append(cond)
            params += names
        for k, cond, value in (("forum", "forum_id=?", attempt(int, f.get("forum"))), ("perf", "LOWER(performer)=LOWER(?)", f.get("perf")),
                               ("since", "date != '' AND date >= ?", f.get("since")), ("until", "date != '' AND date <= ?", f.get("until"))):
            if value:
                where.append(cond)
                params.append(value)
        where, sort, desc = " AND ".join(where), f.get("sort"), f.get("sdir") != "asc"

        if not tokens and looks is None:                    # just browsing: straight from the library, newest first
            order = f"{SORT_SQL[sort]} {'DESC' if desc else 'ASC'}, tid DESC" if sort in SORT_SQL else "tid DESC"
            rows = self.all(f"{SETS} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", *params, limit, offset)
            return {"results": [_row_to_entry(r) for r in rows], "studios": self.top_studios(),
                    "total_matched": self.one(f"SELECT COUNT(*) FROM threads WHERE {where}", *params)}

        if person:
            out = self._person_first(person, looks or [], where, params)
        else:
            out = self._by_title(tokens, looks, leave, where, params)
            if looks:
                out = self._mix(out, looks, where, params)
        keys = {"title": lambda t: t["title"].lower(), "views": lambda t: t["views"] or 0, "replies": lambda t: t["replies"] or 0,
                "date": lambda t: t["date"], "lastpost": lambda t: t["lastpost"],
                "user": lambda t: (t["user"].lower(), t["tid"]), "forum": lambda t: (t["forum_id"] or 0, t["tid"])}
        if sort in keys:
            out.sort(key=lambda x: keys[sort](x[1]), reverse=desc)
            if person:                                      # inside each group; the person stays first
                out.sort(key=lambda x: -x[0])
        res = {"results": [th for _, th in out[offset:offset + limit]], "studios": self.top_studios(), "total_matched": len(out)}
        if looks is not None:
            why = [th.get("why") for _, th in out]
            res["mixed"] = {k: why.count(k) for k in ("title", "pictures", "both")}
        return res

    def _by_title(self, tokens, looks, leave, where, params):
        """[(score, set)]: the sets whose title, studio, name or post text has the words, best first."""
        tids = [r[0] for r in self._match(" OR ".join(t + "*" for t in tokens), "SELECT rowid FROM threads_fts "
                                          "WHERE threads_fts MATCH ? ORDER BY rank LIMIT 8000")] if tokens else []
        # sets with several models: a full name in the cast counts almost like the set's own model
        in_cast = self.cast_tids(" ".join(tokens)) if len(tokens) > 1 else set()
        # a word of up to 4 letters must be the whole word ("hat", not "hate"), longer ones may go on ("kitchens")
        whole = [re.compile(r"\b" + re.escape(t) + (r"(?:e?s)?\b" if len(t) <= 4 else "")) for t in tokens]
        starts = [re.compile(r"\b" + re.escape(t)) for t in tokens]
        unwanted = [re.compile(r"\b" + re.escape(w)) for w in leave]
        out, missing = [], {}
        for tid, th in self.by_tids(in_cast.union(tids), where, params).items():
            title, st, pf, body = (th[k].lower() for k in ("title", "studio", "performer", "body"))
            if any(w.search(title) for w in unwanted):
                continue
            score = 0
            for tok, start in zip(tokens, starts):
                in_title = 3 if start.search(title) else 2 if tok in title else 0
                named = 3 if tok in pf else 1 if not in_title and tok not in st and tok in body else 0
                got = in_title + (4 if tok in st else 0) + named
                score += got or -1                          # partial matches still show, lower down
            if tid in in_cast:
                score = max(score, 5 * len(tokens))
            if score > 0:
                out.append((score, th))
                if looks is not None and len(tokens) > 1:
                    missing[tid] = sum(not w.search(f"{title} {st} {pf} {body}") for w in whole)
        out.sort(key=lambda x: (-x[0], x[1]["tid"]))
        if missing:                 # a description: its pictures are matched too, so titles need all the words
            out = [x for x in out if not missing[x[1]["tid"]]] or \
                  ([] if len(looks) >= 20 else [x for x in out if missing[x[1]["tid"]] < len(tokens)])
        return out

    def _mix(self, out, looks, where, params, k=60):
        """Title matches [(score, set)] + picture matches [(tid, url)] -> one list, each set's place =
        1/(k + its title rank) + 1/(k + its picture rank). The filters apply to both."""
        fused = {th["tid"]: [1 / (k + i), dict(th, why="title")] for i, (_, th) in enumerate(out)}
        best = dict(looks)
        for j, (tid, th) in enumerate(self.by_tids(best, where, params).items()):
            have = fused.setdefault(tid, [0, dict(th, why="pictures")])
            if have[0]:
                have[1]["why"] = "both"
            have[0] += 1 / (k + j)
            _show_picture(have[1], best[tid])
        return sorted(fused.values(), key=lambda x: (-x[0], x[1]["tid"]))

    def _person_first(self, person, looks, where, params):
        """[(group, set)]: 3 = the person's sets with a matching picture, 2 = their other sets, 1 = everyone else's."""
        matches, own = person
        own_set, best, group = set(own), {}, {}
        for tid, url, g in [(t, u, 3) for t, u in matches] + [(t, None, 2) for t in own] + \
                           [(t, u, 1) for t, u in looks if t not in own_set]:
            group.setdefault(tid, g)
            if url:
                best.setdefault(tid, url)
        out = []
        for tid, th in self.by_tids(group, where, params).items():
            th["why"] = {3: "both", 2: "title", 1: "pictures"}[group[tid]]
            if tid in best:
                _show_picture(th, best[tid])
            out.append((group[tid], th))
        return out

    def related_keywords(self, word, limit=12):
        """Other words that show up in the titles alongside this one."""
        word = (word or "").strip().lower()
        tids = [r[0] for r in self._match(word + "*" if re.fullmatch(r"[a-z]{3,}", word) else _phrase(word) + "*",
                                          "SELECT rowid FROM threads_fts WHERE threads_fts MATCH ? LIMIT 400")]
        near = {}
        for (title,) in self.all(f"SELECT title FROM threads WHERE tid IN ({marks(tids)})", *tids):
            for w in extract_keywords(title):
                tally(near, w)
        near.pop(word, None)
        return [{"word": w, "count": c} for w, c in sorted(near.items(), key=lambda x: -x[1])[:limit] if c >= 3]

    # -- home page --
    def _renew_home(self):
        try:
            attempt(self.make_home)                         # on an error the old one stays; the next visit tries again
        finally:
            self._home_busy.release()

    def home_stale(self):
        """New sets or star pictures: the next visit still opens at once, and starts a renewal."""
        if self._home:
            self._home = (0, self._home[1])

    def home(self):
        """What the home page shows. Takes ~2 s to make, so after 5 minutes it's renewed behind the scenes."""
        if not self._home:
            return self.make_home()
        if time.time() - self._home[0] >= 300 and self._home_busy.acquire(blocking=False):
            in_background(self._renew_home)
        return dict(self._home[1], top_queries=self.top_queries())      # what was just searched for, or cleared, shows at once

    def make_home(self):
        tops = [[_row_to_entry(r) for r in self.all(
            f"{SETS} WHERE COALESCE(kind,'photo')='photo' AND views > 0 AND previews NOT IN ('[]','') AND date >= ? "
            "ORDER BY views DESC, tid DESC LIMIT 22", since)] for since in (day(7), day(31), "")]
        for t in sum(tops, []):
            t["logo"] = local_logo(t["studio"] or t["brand"])
        _ready_hero(next((t[:5] for t in tops if t), []))   # the big banner shows the first window that has sets
        stars = _fold(self.all("SELECT performer, COUNT(*) c FROM threads WHERE performer != '' "
                               "GROUP BY LOWER(performer) ORDER BY c DESC LIMIT 72"))
        page = {"trending_week": tops[0], "trending_month": tops[1], "trending_all": tops[2],
                "hot_week": self.hot_week_stars(), "studio_sections": self.studio_sections(),
                "stars_wall": [s for s in stars if s["count"] >= 6][:24],
                "keywords": self.top_keywords(), "top_queries": self.top_queries()}
        self._home = (time.time(), page)
        return page

    def hot_week_stars(self, limit=10):
        """The performers whose sets from the last 7 days drew the most views."""
        stars = {}
        for name, prev, views in self.all("SELECT performer, previews, views FROM threads WHERE date >= ? "
                                          "AND COALESCE(performer,'') != ''", day(7)):
            s = stars.setdefault(_norm_name(name), {"name": name.strip(), "sets": 0, "views": 0, "pics": {}})
            s["sets"] += 1
            s["views"] += int(views or 0)
            s["pics"].update(dict.fromkeys([u for u in json.loads(prev or "[]") if u and u != "null"][:3]))
        have = {n: (u, at) for n, u, at in self.all("SELECT name, url, at FROM star_pics")}
        out = []
        for i, s in enumerate(sorted(stars.values(), key=lambda s: (-s["views"], -s["sets"]))[:limit], 1):
            url, at = have.get(s["name"].lower(), ("", 0))
            if time.time() - at > 7 * 86400:
                STAR_PICS.put(s["name"].lower(), None)      # look for a better photo in the background
            out.append({"rank": i, "name": s["name"], "views": _fmt_count(s["views"]), "sets": s["sets"],
                        "image": url or _pick_picture(list(s["pics"])[:8])})
        return out

    def studio_sections(self, limit=25):
        """One row per top studio: pinned, then web-list rank, then how busy (each set counts exp(-age/60 days))."""
        now, heat, order, called = time.time(), {}, [], {}
        for n, date in self.all(f"SELECT {STUDIO} nm, date FROM threads WHERE nm != ''"):
            age = attempt(lambda: max(0.0, (now - time.mktime(time.strptime(date[:10], "%Y-%m-%d"))) / 86400), default=3650.0)
            tally(heat, _studio_key(n), math.exp(-age / 60))
            called.setdefault(_studio_key(n), n.strip())
        for k, (_name, count, _sp) in self.studio_groups().items():
            if count >= 2 and k in called:
                place = (0, self.PINNED.index(k)) if k in self.PINNED else (1, self.RANKED[k]) if k in self.RANKED else (2, 0)
                order.append((*place, -heat[k], -count, k, called[k]))
        out = []
        for *_place, count, _k, name in sorted(order)[:limit]:
            cond, names = self.by_studio(name)
            rows = self.all(f"{SETS} WHERE {cond} AND previews NOT IN ('[]','') ORDER BY tid DESC LIMIT 12", *names)
            out.append({"name": name, "count": -count, "logo": local_logo(name), "threads": [_row_to_entry(r) for r in rows]})
        return out

    @kept(600)
    def _keywords(self):
        counts = {}
        for (title,) in self.all("SELECT title FROM threads WHERE COALESCE(kind,'photo')='photo'"):
            for w in extract_keywords(title):
                tally(counts, w)
        clicks, most = dict(self.all("SELECT w, n FROM kw_clicks")), max(1, self.count()) * 0.4
        # a word needs 8 sets, but one in over 40% of all titles is filler; a click counts as much as 100 sets
        return sorted(({"word": w, "count": c} for w, c in counts.items() if 8 <= c <= most),
                      key=lambda t: (-(clicks.get(t["word"], 0) * 100 + t["count"]), -t["count"]))

    def top_keywords(self, limit=36):
        return self._keywords()[:limit]

    def top_queries(self, limit=14):
        """What was searched for: the most typed, then the latest. Rouge up to 1.2 also saved words that were still being typed:
        those are passed over (they end inside a word of a longer search, or came less than half a minute before it)."""
        rows, whole = self.all("SELECT q, n, at FROM searches ORDER BY q"), []
        for i, (q, n, at) in enumerate(rows):
            for longer, _, later in islice(rows, i + 1, None):
                if not longer.startswith(q):
                    whole.append((q, n, at))
                    break
                if longer[len(q)] != " " or 0 <= (later or 0) - (at or 0) < 30:
                    break
            else:
                whole.append((q, n, at))
        latest = sorted(whole, key=lambda r: -(r[2] or 0))
        most = sorted(latest, key=lambda r: -r[1])[:8]
        return [{"q": q, "n": n} for q, n, _ in list(dict.fromkeys(most + latest[:30]))[:limit]]

    def log_query(self, q):
        if (q or "").strip():
            self.write("INSERT INTO searches(q,n,at) VALUES(?,1,?) ON CONFLICT(q) DO UPDATE SET n=n+1, at=excluded.at",
                       [(q.strip().lower()[:80], time.time())])

    def kw_click(self, w):
        self.write("INSERT INTO kw_clicks(w,n) VALUES(?,1) ON CONFLICT(w) DO UPDATE SET n=n+1", [((w or "").strip().lower(),)])

    # -- history + favourites --
    def cards(self, table, limit=200):
        """History or starred sets, newest first."""
        opens = "h.n" if table == "history" else "1"
        out = []
        for tid, at, n, url, title, studio, perf, date, views, prev, last in self.all(
                f"SELECT h.tid,h.at,{opens},t.url,t.title,t.studio,t.performer,t.date,t.views,t.previews,t.last_img "
                f"FROM {table} h LEFT JOIN threads t ON t.tid=h.tid ORDER BY h.at DESC LIMIT ?", limit):
            out.append({"tid": tid, "at": at or 0, "opens": n or 1, "url": url or f"{BASE}/threads/{tid}",
                        "title": title or f"Thread #{tid}", "studio": studio or "", "performer": perf or "", "date": date or "",
                        "views": views or 0, "cover": next(iter(json.loads(prev or "[]")), "") or last or ""})
        return out

    def img_fav_list(self, limit=200):
        return [{"k": k, "tid": tid or 0, "thumb": thumb or "", "at": at or 0,
                 "title": title or (f"Thread #{tid}" if tid else "Picture")} for k, tid, thumb, at, title in self.all(
                     "SELECT f.k,f.tid,f.thumb,f.at,t.title FROM img_favs f LEFT JOIN threads t ON t.tid=f.tid "
                     "ORDER BY f.at DESC LIMIT ?", limit)]

    def log_open(self, tid):
        """Remember an opened set for the History page (last 500 kept)."""
        self.write("INSERT INTO history(tid,n,at) VALUES(?,1,?) ON CONFLICT(tid) DO UPDATE SET n=n+1, at=excluded.at",
                   [(tid, time.time())])
        self.write("DELETE FROM history WHERE tid NOT IN (SELECT tid FROM history ORDER BY at DESC LIMIT ?)", [(500,)])

    def toggle(self, table, key, *extra):
        """Star or un-star a set (favs) or picture (img_favs: tid, thumb). True when now starred."""
        col = "tid" if table == "favs" else "k"
        if self.write(f"DELETE FROM {table} WHERE {col}=?", [(key,)]):
            return False
        self.write(f"INSERT INTO {table} VALUES({marks((key, *extra, 0))})", [(key, *extra, time.time())])
        return True

    def save_favs(self):
        """A small copy of what's starred (numbers and addresses only) in "Favourites backup"; restore_favs() puts it
        back. Nothing starred, or nothing new: no new copy. Keeps the last 12."""
        d = {"favs": [list(r) for r in self.all("SELECT tid,at FROM favs ORDER BY tid")],
             "img_favs": [list(r) for r in self.all("SELECT k,tid,thumb,at FROM img_favs ORDER BY k")]}
        if not d["favs"] and not d["img_favs"]:
            return
        with self.lock:
            os.makedirs(FAV_BACKUPS, exist_ok=True)
            old = fav_backups()
            last = attempt(lambda: json.loads(read_file(old[-1])), default={})
            if all(last.get(k) == d[k] for k in d):
                os.utime(old[-1])                           # still up to date: note that it was checked
                return
            write_file(os.path.join(FAV_BACKUPS, time.strftime("favourites %Y-%m-%d %H%M%S.json")),
                       json.dumps(dict(d, saved=time.time())).encode())
            for f in fav_backups()[:-12]:
                os.remove(f)

    def restore_favs(self, name):
        """Put back what one saved copy holds. Only adds what's missing: nothing is un-starred."""
        d = json.loads(read_file(next(f for f in fav_backups() if os.path.basename(f) == name)))
        return {"favs": self.write("INSERT OR IGNORE INTO favs(tid,at) VALUES(?,?)", d["favs"]),
                "img_favs": self.write("INSERT OR IGNORE INTO img_favs(k,tid,thumb,at) VALUES(?,?,?,?)", d["img_favs"])}

    def clear(self, table):
        """Empty the favourite sets or pictures (saved first), or the searches. The history takes the searches with it."""
        if table in ("favs", "img_favs"):
            self.save_favs()                                # if this fails, nothing is cleared
        for t in ("history", "searches") if table == "history" else (table,):
            self.write(f"DELETE FROM {t} WHERE ?", [(1,)])


def fav_copies():
    """The saved copies for the page's Restore button, newest first."""
    out = []
    for f in reversed(fav_backups()):
        d = attempt(lambda: json.loads(read_file(f)), default={})
        if "saved" in d:
            out.append({"name": os.path.basename(f), "saved": d["saved"], "favs": len(d["favs"]), "img_favs": len(d["img_favs"])})
    return out


def weekly_fav_copy():
    b = fav_backups()
    if not b or time.time() - os.path.getmtime(b[-1]) >= 7 * 86400:
        DB.save_favs()


# ---- crop points: where the person sits in a photo, so banners and tiles keep faces --------------

class _PendingQueue:
    """A work queue that holds each key at most once until its worker takes it."""

    def __init__(self, size):
        self.q, self.pending = queue.Queue(maxsize=size), set()

    def put(self, key, item):
        if key and key not in self.pending and not self.q.full():       # full: the next request asks again
            self.pending.add(key)
            self.q.put((key, item))

    def get(self):
        key, item = self.q.get()
        self.pending.discard(key)
        return key, item


STAR_PICS = _PendingQueue(64)       # star names waiting for a better card photo
FOCUS_Q = _PendingQueue(2000)       # photos waiting for their crop point
_focus = {}                         # photo key -> "X% Y%" ("" = just centre it)


def _focal_from_data(data):
    """Object-position ("62% 31%") anchored on the upper half of the skin-tone mass (weighted toward sharp edges like
    faces), so crops cut legs and sheets, not heads. "" when it doesn't look like a photo of a person."""
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((64, 64))
    (w, h), px, pts = im.size, im.load(), []                # pts: (x, y, weight) of skin-ish pixels
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            if r > 60 and g > 30 and b > 15 and r >= g >= b and (r - b) > 25:
                sharp = ((x + 1 < w and abs(r - px[x + 1, y][0]) > 24) or (y + 1 < h and abs(g - px[x, y + 1][1]) > 24))
                pts.append((x, y, 3.0 if sharp else 1.0))
    if len(pts) * 20 <= w * h:                              # under 5% skin
        return ""

    def middle(points, axis):
        return sum(p[axis] * p[2] for p in points) / sum(p[2] for p in points)
    cy = middle(pts, 1)
    fx, fy = middle(pts, 0) / w, middle([p for p in pts if p[1] < cy] or pts, 1) / h
    return f"{min(78, max(22, round(100 * fx)))}% {min(60, max(14, round(100 * fy)))}%"


def focus_next(key=None, data=None):
    """Work out one photo's crop point (the next one waiting) and keep it for good."""
    if not key:
        key, data = FOCUS_Q.get()
    _focus[key] = attempt(_focal_from_data, data, default="")
    DB.write("INSERT OR REPLACE INTO focals(k,focal) VALUES(?,?)", [(key, _focus[key])])
    return _focus[key]


def _skin_focal(url):
    """A banner photo's crop point; a failed download is tried again next time."""
    key = "u:" + url
    if not url or key in _focus:
        return _focus.get(key, "")
    data, _ct = attempt(serve_image, None, url, default=(None, ""))
    return focus_next(key, data) if data else ""


def _ready_hero(entries):
    """Crop point of each banner set's first picture; the sharp copies are fetched ahead in the background."""
    with ThreadPoolExecutor(4) as ex:
        for e, f in zip(entries, ex.map(lambda e: _skin_focal((e["previews"] or [""])[0]), entries)):
            e["focus"] = f
    in_background(lambda: [cover_picture(e["tid"], "big") for e in entries])


# ---- the feed: one XML reply per thread (forum, title, prefix, dates, views, every picture) -------

class FeedMissing(Exception):
    """The feed answered, but has no such thread."""


# Each worker keeps its own connection open (a new one cost 2/3 of every request); all together stay under
# FEED_MAX_PER_SEC.
_feed_local, _feed_rate_lock, _feed_next_slot = threading.local(), threading.Lock(), [0.0]


def _feed_drop():
    conn, _feed_local.conn = getattr(_feed_local, "conn", None), None
    if conn:
        attempt(conn.close)


def _feed_get(path, timeout):
    """GET a feed path. HTTP errors raise urllib's HTTPError so the throttle reads them; a stale connection is
    retried once."""
    for _ in range(2):
        with _feed_rate_lock:
            wait = max(0, _feed_next_slot[0] - time.monotonic())
            _feed_next_slot[0] = time.monotonic() + wait + 1.0 / FEED_MAX_PER_SEC
        time.sleep(wait)
        conn = getattr(_feed_local, "conn", None)
        reused = conn is not None
        if not reused:
            conn = _feed_local.conn = http.client.HTTPSConnection(FEED_HOST, timeout=timeout)
        elif conn.sock is not None:
            conn.sock.settimeout(timeout)
        try:
            conn.request("GET", path, headers=_headers({"Accept": "application/xml", "Connection": "keep-alive"}))
            r = conn.getresponse()
            data = r.read()
        except Exception as e:  # noqa: BLE001
            _feed_drop()                                    # never reuse a half-used connection
            if reused and isinstance(e, (http.client.RemoteDisconnected, http.client.CannotSendRequest,
                                         http.client.ResponseNotReady, ConnectionError)):
                continue
            raise
        if (r.getheader("Connection") or "").lower() == "close":
            _feed_drop()
        if r.status >= 300:
            raise urllib.error.HTTPError(f"https://{FEED_HOST}{path}", r.status, r.reason, r.headers, None)
        return data
    raise ConnectionResetError("feed connection kept closing")


def fetch_feed(tid, timeout=25, after=None):
    """The feed's XML for a thread; FeedMissing when it has no such thread."""
    root = ET.fromstring(_unzip(_feed_get(f"/vr.php?t={int(tid)}" + (f"&after={int(after)}" if after else ""), timeout)))
    err = root.find("error")
    if err is not None or root.find("thread") is None:
        raise FeedMissing("no thread" if err is None else err.get("type") or "error")
    return root


PIXHOST_THUMB = r"https://t(\d+)\.(pixhost\.(?:cc|to))/thumbs/(.+)$"


def _pixhost_full(thumb):
    """pixhost's full-size address of a thumbnail (skipping its show page), or None for other hosts."""
    m = re.match(PIXHOST_THUMB, thumb or "")
    return m and "https://img{}.{}/images/{}".format(*m.groups())


def _feed_images(roots):
    """Every picture in the feed replies as [{imx|page|url, thumb}]."""
    found = {}
    for im in (im for root in roots for im in root.iter("image") if im.get("duplicate") != "1"):
        thumb = re.sub(r"^https?://imx\.to/u/", "https://image.imx.to/u/", (im.get("thumb_url") or "").strip())
        main = (im.get("main_url") or "").strip()
        imx = re.match(r"https?://(?:www\.)?imx\.to/i/([A-Za-z0-9]+)", main)
        if imx:
            kind, val, thumb = "imx", imx.group(1), thumb or None
        elif _pixhost_full(thumb):
            kind, val = "url", _pixhost_full(thumb)
        elif re.match(r"https?://(?:www\.)?imx\.to/img-[A-Za-z0-9]+\.html", main) or _host_of(main) in PAGE_HOSTS:
            kind, val, thumb = "page", main, thumb or None  # the photo is only behind a "show page"
        elif re.search(r"\.(?:jpe?g|png|gif|webp)(?:\?|$)", main, re.I):
            kind, val, thumb = "url", main, thumb or main
        elif main.startswith("http") and thumb:             # an unknown host's show page: try it, thumb as backup
            kind, val = "page", main
        else:
            kind, val = "url", thumb or main
            thumb = val
        if val:
            found.setdefault((kind, val), {kind: val, "thumb": thumb})
    return list(found.values())[:1000]


_forum_lock = threading.Lock()


def _remember_forum(root):
    """(id, name) of the thread's forum; a new one is added to the category list."""
    fo = root.find("forum")
    fid = attempt(lambda: int(fo.get("id")))
    name = unescape(attempt(lambda: fo.get("title")) or "").strip()
    with _forum_lock:
        if DB and fid is not None and name and all(f["id"] != fid for f in DB.forums):
            DB.forums = sorted(DB.forums + [{"id": fid, "name": name}], key=lambda f: f["id"])
            DB.meta_set("forums", json.dumps(DB.forums))
    return fid, name


def _number(el, k):
    v = el.get(k) or ""
    return int(v) if v.isdigit() else 0


def _parse_feed(tid, root):
    """Turn a feed reply into a library entry, or None without a usable title."""
    th, (forum_id, forum_name) = root.find("thread"), _remember_forum(root)
    prefix = unescape(th.get("prefixid") or "").strip()
    raw = re.sub(r"\s+", " ", unescape(th.get("title") or "")).strip()
    # the feed glues the prefix to the title; write it the way thread pages do
    bare = raw[len(prefix):].strip() if prefix and raw.startswith(prefix + " ") else raw
    title = f"{prefix} - {bare}" if prefix and bare else raw
    if len(title) < 6:
        return None
    info = parse_title(title)
    if prefix:
        KNOWN_STUDIOS.add(prefix)
        info["studio"] = info["studio"] or _studio_from_prefix(prefix)
        info["performer"] = extract_performer(bare)         # the leading name is the studio here
    created = re.match(r"\d{4}-\d\d-\d\d", th.get("created") or "")
    info["date"] = info["date"] or (created.group() if created else "")
    # pictures on sites that are gone come last: the preview has to be one that still loads
    pics = [im.get("thumb") or im.get("url") or "" for im in _feed_images([root])]
    alive = [u for u in pics if _site_of(u) not in DEAD_HOSTS]
    video = VIDEO_FORUM_RE.search(forum_name) or VIDEO_TITLE_RE.search(title)
    return {"tid": tid, "url": f"{BASE}/threads/{tid}", "forum_id": forum_id, "kind": "video" if video else "photo",
            "user": (th.get("starter") or "").strip(), "lastpost": th.get("lastpost") or "", "body": "",
            "previews": [u for u in (alive + [u for u in pics if u not in alive])[:4] if u],
            "last_img": (alive or pics or [""])[-1], "replies": _number(th, "replycount"), "views": _number(th, "views"), **info}


_feed_cache = {}                    # tid -> (time, gallery pictures)


def feed_gallery_images(tid, timeout=25):
    """All pictures of a thread, following the feed's paging (kept 30 min). Raises on failure."""
    hit = _feed_cache.get(tid)
    if hit and time.time() - hit[0] < THREAD_TTL:
        return hit[1]
    roots, after = [], None
    for _ in range(5):
        roots.append(fetch_feed(tid, timeout, after))
        pg = roots[-1].find("pager")
        after = pg.get("next_after") if pg is not None and pg.get("more") == "1" else None
        if not after:
            break
    for old in sorted(_feed_cache, key=lambda t: _feed_cache[t][0])[:50] if len(_feed_cache) >= 200 else ():
        _feed_cache.pop(old, None)
    _feed_cache[tid] = (time.time(), _feed_images(roots))
    return _feed_cache[tid][1]


def index_thread(tid):
    """The library's entry of a thread, added if missing; raises if the feed doesn't have it."""
    if not DB.has(tid):
        entry = _parse_feed(tid, fetch_feed(tid))
        if entry is None:
            raise RuntimeError(f"thread {tid} has no usable title in the feed")
        DB.add_entries([entry])
    return DB.get(tid)


def thread_gallery(tid):
    entry = DB.get(tid)
    res = {"tid": tid, "thread": entry, "cast": DB.cast(tid)}
    try:                                                    # while the feed is known to be down, don't wait 25 s
        images = feed_gallery_images(tid, 6 if THROTTLE.offline else 25)
    except Exception as e:  # noqa: BLE001
        saved, gone = dict.fromkeys(u for u in ((entry["previews"] + [entry["last_img"]]) if entry else ()) if u), isinstance(e, FeedMissing)
        return dict(res, images=[{"url": u, "thumb": u} for u in saved], gone=gone, partial=(
            "The forum no longer has this set, so only its saved preview pictures are left." if gone else
            "The forum's gallery feed isn't answering right now, so only the saved preview pictures are shown. "
            "Open the set again later for all of them."))
    for im in images:                                       # crop points let grid tiles keep faces in frame
        focus = next(filter(None, (_focus.get(k) for k in (f"u:{im.get('url')}", f"u:{im.get('thumb')}",
                                                          f"i:{im.get('imx')}", f"p:{im.get('page')}"))), "")
        if focus:
            im["focus"] = focus
    return dict(res, images=images)


# ---- keeping up with the forum -------------------------------------------------------------------

class Throttle:
    """Slows the crawl down by itself when the feed pushes back. Every request goes through acquire()/release(kind):
      "block"  - HTTP 403/429: slow down at once, honour Retry-After, rest 2 min.
      "strain" - 5xx, refused/reset connections: 5 in the last 100 = slow down.
      "slow"   - timeouts: normal now and then, so 20 in the last 100 = slow down.
    Slowing down halves the parallel requests and doubles a pause (max 16 s); 150 clean requests in a row step back
    up. If the last 20 ALL failed, the feed is out of reach ("offline"): no penalty, just one test request a minute."""

    def __init__(self, workers):
        self.max = self.allowed = workers
        self.delay, self.active, self.offline, self.pause_until, self.note = 0.0, 0, False, 0.0, ""
        self._recent, self._ok_streak, self._last_cut, self.done_total = [], 0, 0.0, 0     # recent: (kind, detail)
        self._cv = threading.Condition()

    def limit(self, workers):
        with self._cv:
            self.max, self.allowed = min(self.max, workers), min(self.allowed, workers)

    def acquire(self):
        """Wait for a free slot. False = offline and another request is already testing."""
        with self._cv:
            while True:
                if self.offline and self.active:
                    return False
                wait = self.pause_until - time.time()
                if wait <= 0 and self.active < (1 if self.offline else self.allowed):
                    break
                self._cv.wait(max(0.2, min(5.0, wait if wait > 0 else 5.0)))
            self.active += 1
        time.sleep(self.delay * random.uniform(0.7, 1.3))
        return True

    def release(self, kind, retry_after=None, detail=""):
        """kind: "ok" | "block" | "strain" | "slow". Returns True while offline."""
        now = time.time()
        with self._cv:
            self.active -= 1
            self.done_total += 1
            self._recent = (self._recent + [(kind, detail)])[-100:]
            kinds = [k for k, _ in self._recent]
            if kind == "ok":
                self._ok_streak += 1
                if self.offline:
                    self.offline = False
                    self._say(self._level(), "back online")
                if self._ok_streak >= 150 and (self.delay or self.allowed < self.max):
                    self._step_up()
            else:
                self._ok_streak = 0
                may_cut = now - self._last_cut > 30
                if kind == "block":
                    self.pause_until = max(self.pause_until, now + (min(int(retry_after or 0), 900) or 120))
                    if may_cut:
                        self._step_down(now, "the site refused requests")
                elif len(kinds) >= 20 and "ok" not in kinds[-20:]:
                    self.pause_until = max(self.pause_until, now + 60)
                    if not self.offline:
                        self.offline = True
                        self._say("can't reach the thread feed (viper.click), retrying every minute")
                elif may_cut and (kinds.count("strain") >= 5 or kinds.count("slow") >= 20):
                    self._step_down(now, "the site is struggling")
            self._cv.notify_all()
            return self.offline

    def _step_down(self, now, why):
        self.allowed, self.delay = max(1, self.allowed // 2), min(16.0, max(1.0, self.delay * 2))
        self.pause_until, self._last_cut = max(self.pause_until, now + 60), now
        self._say(f"slowed down ({why}): {self._level()}")
        self._recent = []

    def _step_up(self):
        if self.delay:
            self.delay = 0.0 if self.delay <= 0.5 else self.delay / 2
        else:
            self.allowed = min(self.max, self.allowed + 2)
        self._ok_streak = 0
        level = self._level()
        self._say(level and f"speeding back up: {level}", "back to full speed")

    def _level(self):
        if not self.delay and self.allowed >= self.max:
            return ""
        return f"{self.allowed} at a time" + (f", {self.delay:.1f}s pause" if self.delay else "")

    def _say(self, note, log=""):
        why = {}
        for k, detail in self._recent:
            if k != "ok":
                tally(why, detail or k)
        self.note = note
        log_line(f"{note or log}  [recent errors: {', '.join(f'{k} x{v}' for k, v in why.items()) or 'none'}]")

    def stats(self):
        kinds = [k for k, _ in self._recent]
        return {**{k: kinds.count(k) for k in ("ok", "slow", "strain", "block")}, "active": self.active,
                "allowed": self.allowed, "delay": self.delay, "offline": self.offline, "done_total": self.done_total,
                "paused_for": max(0, round(self.pause_until - time.time()))}


THROTTLE = Throttle(PROBE_WORKERS)
_ERR, _OFF, _ELSEWHERE = object(), object(), object()   # failed / feed out of reach / exists but isn't for this library
_miss_lock = threading.Lock()
_miss_run, _requeue = [], set()     # numbers answered "missing" in a row / those whose "missing" was a refusal


def _feed_still_serves_known():
    """True when the feed still returns threads we know exist (the newest and a random one)."""
    rows = DB.all("SELECT tid FROM threads WHERE tid IN ((SELECT MAX(tid) FROM threads),"
                  " (SELECT tid FROM threads ORDER BY random() LIMIT 1))")
    for (known,) in rows:
        try:
            fetch_feed(known)
            return True
        except FeedMissing:
            continue
        except Exception:  # noqa: BLE001  network trouble is the throttle's job
            return True
    return not rows


def _refused(tid):
    """Real gaps are rare (never more than 2 in a row), so a long run of "missing" means checking threads we KNOW
    exist; if those are missing too, the feed was refusing us and the run is asked again later."""
    with _miss_lock:
        _miss_run.append(tid)
        run = list(_miss_run) if len(_miss_run) >= MISS_RUN_CHECK else None
        if run:
            _miss_run.clear()
    if not run or _feed_still_serves_known():
        return False
    with _miss_lock:
        _requeue.update(run)
    return True


def _probe(tid):
    """Ask for one thread number, through the throttle. Returns an entry, None (no such thread), _ERR, _OFF or _ELSEWHERE."""
    if not THROTTLE.acquire():
        return _OFF
    root, kind, retry_after, detail = None, "ok", None, ""
    try:
        root = fetch_feed(tid)
        _miss_run.clear()
    except Exception as e:  # noqa: BLE001
        code, reason = e.code if isinstance(e, urllib.error.HTTPError) else 0, getattr(e, "reason", e)
        if isinstance(e, FeedMissing) or code == 404:
            if _refused(tid):
                kind, detail = "block", "feed hid threads that exist"
        elif code:
            kind, detail = "block" if code in (403, 429) else "strain", f"HTTP {code}"
            retry_after = attempt(int, (e.headers or {}).get("Retry-After"))
        elif isinstance(reason, TimeoutError) or "timed out" in str(reason):
            kind, detail = "slow", "timeout"
        else:
            kind, detail = "strain", "bad feed reply" if isinstance(e, ET.ParseError) else type(reason).__name__
    offline = THROTTLE.release(kind, retry_after, detail)
    if kind != "ok":
        return _OFF if offline else _ERR
    if root is None:
        return None
    if _remember_forum(root)[0] not in SCOPE:
        return _ELSEWHERE
    return attempt(_parse_feed, tid, root) or _ELSEWHERE


class Prober:
    """Checks every thread number once, newest first, then keeps looking for new ones.

    Checked so far = [0, low) and (down, top]: low = where an old bottom-up sweep stopped, down = next number going
    down, top = when the site grows past it, the new stretch goes first. Kept both in the library (meta probe_*) and in
    crawl_position.json; at start-up the further-along copy wins. To crawl everything again, clear both."""
    POS_FILE = os.path.join(HERE, "crawl_position.json")

    def __init__(self):
        self.low = self.down = self.top = self.target = self.found = self.edge = 0
        self.progress, self.workers = "", PROBE_WORKERS
        self.retry, self.gaveup, self.tries = [], [], {}    # to ask again / failed 5 times / how often each failed

    @staticmethod
    def _checked(low, down, top):
        return low + max(0, top - down)

    @property
    def done(self):
        return min(self.target, self._checked(self.low, self.down, self.top))

    def newest(self):
        return DB.one("SELECT COALESCE(MAX(tid), ?) FROM threads", START_AT)

    def _load(self):
        self.target = self.newest() + FRONTIER_MARGIN
        top = int(DB.meta_get("probe_top") or self.target)
        spots = [(int(DB.meta_get("probe_pos") or 0), int(DB.meta_get("probe_down") or top), top)]
        file = attempt(lambda: json.loads(read_file(self.POS_FILE)))
        spots += [tuple(int(file[k]) for k in ("low", "down", "top"))] if file else []
        self.low, self.down, self.top = max(spots, key=lambda s: self._checked(*s))
        if self.down > self.target:                         # numbers above the newest thread are empty
            self.down = self.top = self.target

    def _save(self):
        spot = {"low": self.low, "down": self.down, "top": self.top}
        for k, v in zip(("probe_pos", "probe_down", "probe_top"), spot.values()):
            DB.meta_set(k, v)
        attempt(write_file, self.POS_FILE, json.dumps(dict(spot, saved=time.strftime("%Y-%m-%d %H:%M:%S"))).encode())

    def check(self, lo, hi):
        """One parallel pass over lo..hi and what failed before: add what's there, keep what's worth another go."""
        tids = list(dict.fromkeys(self.retry + [t for t in range(lo, hi + 1) if not DB.has(t)]))
        with ThreadPoolExecutor(self.workers) as ex:
            results = list(zip(tids, ex.map(_probe, tids)))
        again = []
        for t, r in results:
            if r is _ERR:
                tally(self.tries, t)
                if self.tries[t] == 5:
                    self.gaveup.append(t)
            if r is _OFF or (r is _ERR and self.tries[t] < 5):
                again.append(t)
            else:
                self.tries.pop(t, None)
            if isinstance(r, dict) or r is _ELSEWHERE:
                self.edge = max(self.edge, t)               # the highest number known to exist (any forum)
        with _miss_lock:
            again += [t for t in tids if t in _requeue and t not in again]
            _requeue.difference_update(tids)
        new = [r for t, r in results if isinstance(r, dict) and t not in DB.removed]
        DB.add_entries(new)
        self.found += len(new)
        self.retry = again
        DB.meta_set("probe_retry", json.dumps(again))
        DB.meta_set("probe_gaveup", json.dumps(self.gaveup))

    def run(self):
        """The full crawl (whatever is left of it), then watching for ever."""
        self._load()
        self.retry, self.gaveup = (json.loads(DB.meta_get(k) or "[]") for k in ("probe_retry", "probe_gaveup"))
        while True:
            if THROTTLE.offline:                            # one test request a minute
                self.progress = "waiting for the thread feed (viper.click) to answer: internet down?"
                _probe(max(self.low, self.down))
                continue
            self.target = max(self.target, self.newest() + FRONTIER_MARGIN)
            if self.top < self.target:                      # the site grew: the newest stretch first
                lo, hi = self.top + 1, min(self.top + PROBE_CHUNK, self.target)
                self.top = hi
            elif self.down >= self.low:
                lo, hi = max(self.low, self.down - PROBE_CHUNK + 1), self.down
                self.down = lo - 1
            elif self.retry:                                   # every number done: finish the stragglers
                lo, hi = 1, 0
                time.sleep(5)
            elif self.gaveup and not DB.meta_get("probe_gaveup_round"):     # one last go for the 5x failures
                DB.meta_set("probe_gaveup_round", 1)
                self.retry, self.gaveup, self.tries, lo, hi = self.gaveup, [], {}, 1, 0
            else:
                break
            self.check(lo, hi)
            self._save()
            self.progress = (f"probing hidden threads, newest first: at #{self.down:,} "
                             f"({100 * self.done // max(1, self.target)}% checked), {self.found:,} newly indexed"
                             + (f" ({THROTTLE.note})" if THROTTLE.note else ""))
            time.sleep(random.uniform(0.25, 0.8))
        self.workers = WATCH_WORKERS                        # keeping up needs no hurry
        THROTTLE.limit(WATCH_WORKERS)
        while True:
            self.watch()
            time.sleep(WATCH_EVERY)

    def watch(self):
        """Walk forward from the newest number known to exist until a whole batch is empty. (Numbers past the newest
        thread don't exist YET, so checking them once is never enough.)"""
        self.edge = max(self.edge, int(DB.meta_get("feed_edge") or 0), self.newest())
        before = -1
        while before != self.edge:
            if THROTTLE.offline and _probe(self.edge + 1) is _OFF:
                break                                       # still out of reach: next time
            before = self.edge
            self.check(before + 1, before + WATCH_STEP)
            DB.meta_set("feed_edge", self.edge)
        left = f", {len(self.gaveup):,} pages never loaded" if self.gaveup else ""
        self.progress = (f"all thread numbers checked, watching for new threads "
                         f"(newest #{self.edge:,}, {self.found:,} newly indexed{left})")


PROBER = Prober()


def ask_feed(tids, read):
    """[(read(thread's XML), tid)] for these sets, 2 at a time with a pause after each; failures are left out."""
    def one(t):
        got = attempt(lambda: read(fetch_feed(t).find("thread")))
        time.sleep(random.uniform(0.25, 0.8))
        return got, t
    with ThreadPoolExecutor(2) as ex:
        return [x for x in ex.map(one, tids) if x[0]]


def fill_studios():
    """The studio of sets without one: the forum's tag, or a known studio in front of the title."""
    def read(th):
        prefix, title = unescape(th.get("prefixid") or "").strip(), unescape(th.get("title") or "").strip()
        return _studio_from_prefix(prefix or next((s for s in KNOWN_STUDIOS if title.startswith((s + " ", s + "\xa0"))), ""))
    if DB.write("UPDATE threads SET studio=? WHERE tid=?",
                ask_feed([t for (t,) in DB.all("SELECT tid FROM threads WHERE COALESCE(studio,'')=''")], read)) > 0:
        DB.drop_caches()


def refresh_views():
    """View and reply counts of the newest 1,500 sets ("trending" uses them): a trickle of about 10 minutes."""
    got = ask_feed([t for (t,) in DB.all("SELECT tid FROM threads ORDER BY tid DESC LIMIT 1500")],
                   lambda th: (_number(th, "views"), _number(th, "replycount")))
    DB.write("UPDATE threads SET views=MAX(views,?), replies=MAX(replies,?) WHERE tid=?", [(*v, t) for v, t in got])


# ---- picture hosts -------------------------------------------------------------------------------
# Many hosts put the photo behind a "show page". host -> (which <img> holds it: attribute, text it contains; Referer).
# Rules follow VRipper's host handlers (github.com/dev-claw/vripper-project).
PAGE_HOSTS = {"vipr.im": (("class", "img"), "https://vipr.im/"), "imagebam.com": (("class", "main-image"), None),
              "imgbox.com": (("id", "img"), None), "imagetwist.com": (("class", "img"), "https://imagetwist.com/"),
              "imagevenue.com": (("id", "main-image"), None),
              **dict.fromkeys(("acidimg.cc", "picz.site", "imgtaxi.com", "imgproof.net", "imgspice.com", "imagezilla.net"))}
# for hosts without a rule: the usual places, most specific first
_GUESSES = (("id", "imgpreview"), ("class", "main-image"), ("id", "main-image"), ("id", "img"),
            ("class", "centred"), ("id", "photo"), ("class", "pic"), ("class", "img"))
# hosts that are gone (checked 2026-12-18 through a VPN, and 12-21): their pages aren't tried at all
DEAD_HOSTS = {"acidimg.cc", "imgtaxi.com", "picz.site", "imgproof.net", "imgspice.com", "imgclick.net", "imgbabes.com",
              "imagezilla.net", "imgrock.net", "pixroute.com", "ironimg.net", "imgflare.com", "picsee.net"}
# hosts' own "removed" pictures (sha1 prefixes), each confirmed 12-19 by asking for a made-up address: imagevenue,
# imagebam, imgbox, vipr, imagetwist, pixhost, turboimg, filesor, imgur, postimg
STAND_INS = ("6a9e076e", "a79c472b", "9a238bfd", "bf52db1e", "db6a8398", "11f1e594", "945177fe", "e5f985d2", "20002faf", "34da5fd9")
_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_TAG_ATTR = re.compile(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))')
_page_fail = {}                     # show page -> until when not to retry it (it had no photo)


def _is_svg(data):
    head = data[:200].lstrip().lower()
    return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head)


def _looks_like_html(data):
    """True for a web page (or nothing) where a picture should be."""
    return not data or (not _is_svg(data) and data[:200].lstrip().lower().startswith((b"<!doctype", b"<html", b"<?xml")))


def _is_removed_placeholder(data):
    """imx.to's tiny "Image removed" drawing: often just pushback."""
    return bool(data) and len(data) < 2000 and b"<svg" in data[:300].lower()


def _no_photo(data):
    """Nothing, or a host's "this picture is gone" stand-in."""
    return not data or _is_removed_placeholder(data) or (
        len(data) < 400000 and hashlib.sha1(data).hexdigest()[:8] in STAND_INS)


def sniff_type(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((t for sig, t in ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n", "image/png"), (b"GIF8", "image/gif"))
                 if data.startswith(sig)), "image/svg+xml" if _is_svg(data) else "application/octet-stream")


def _imx_continue_flow(page_url):
    """Walk imx.to's page ("Continue to your image") to the photo."""
    page = fetch(page_url)
    form = {k: m.group(1) for k, m in (("imgToken", re.search(r'name="imgToken"\s+value="([^"]*)"', page)),
                                       ("imgContinue", re.search(r'<button[^>]+name="imgContinue"[^>]*value="([^"]*)"', page))) if m}
    m = re.search(r'(https://image\.imx\.to/u/i/[^"\']+)', fetch(page_url, retries=0, form={"imgToken": "", **form}))
    time.sleep(random.uniform(0.2, 0.7))
    return fetch(m.group(1), binary=True) if m else None


def fetch_imx_image(imx_id, mode):
    """imx.to picture by id: thumbs try the direct address first, full size walks the page."""
    return (mode == "thumb" and attempt(fetch_picture, f"https://image.imx.to/u/t/{imx_id}.jpg")) or \
        attempt(_imx_continue_flow, f"https://imx.to/i/{imx_id}")


def _pick_img(page, where, base):
    """Address of the first <img> whose attribute contains the text, where = (attribute, text)."""
    for tag in _IMG_TAG.findall(page):
        a = {m.group(1).lower(): unescape(m.group(2) or m.group(3) or m.group(4) or "") for m in _TAG_ATTR.finditer(tag)}
        src = urljoin(base, a.get("src", "").strip())
        if where[1] in a.get(where[0], "") and a.get("src", "").strip() and src.startswith("http"):
            return src
    return None


def _behind_page(page_url, thumb):
    """The photo a show page holds, or None."""
    host = _host_of(page_url)
    where, referer = PAGE_HOSTS.get(host) or (None, None)
    headers = {"Referer": "https://vipergirls.to/"}
    if host == "imagebam.com":                              # its "over 18" notice, already accepted
        headers["Cookie"] = "nsfw_inter=1; sfw_inter=1"
    page = fetch(page_url, headers=headers, retries=1, timeout=25)
    if host == "imagevenue.com" and "Continue to ImageVenue" in page and not _pick_img(page, where, page_url):
        page = fetch(page_url, headers=headers, retries=1, timeout=25)      # the second load shows it
    spots = (_pick_img(page, w, page_url) for w in ([where] if where else _GUESSES))
    src = next((s for s in spots if s and (where or s != thumb)), None)
    data = src and fetch(src, binary=True, retries=1, timeout=30, headers={"Referer": referer or page_url})
    return data if where or len(data or b"") >= 30_000 else None    # a guess that small is a logo or icon


def page_picture(page_url, thumb=None):
    """The full-size photo behind a show page (bytes), or None so the caller shows the thumb."""
    if re.match(r"https?://(?:www\.)?imx\.to/", page_url):
        return _imx_continue_flow(re.sub(r"^http://", "https://", page_url))
    if _host_of(page_url) in DEAD_HOSTS or time.time() < _page_fail.get(page_url, 0):
        return None
    data = attempt(_behind_page, page_url, thumb)
    if _looks_like_html(data):
        _page_fail[page_url] = time.time() + RETRY_LATER
        return None
    return data


# ---- pictures, through the disk cache ------------------------------------------------------------

_img_sem = threading.Semaphore(16)  # parallel downloads (fewer made big galleries crawl)
_wait_until = {}                    # cache file -> until when a stopgap in it is good enough
CACHE_MAX = 3_000_000_000           # bytes of pictures kept on disk: past this, those not looked at for longest go


def _cache_file(name):
    return os.path.join(CACHE_DIR, hashlib.sha1(name.encode()).hexdigest()[:24] + ".bin")


def _cached(p):
    """What the cache has under this name, or None. The file's date says when it was last looked at."""
    data = attempt(read_file, p)
    if data and time.time() - attempt(os.path.getmtime, p, default=0) > 86400:
        attempt(os.utime, p)
    return data


def _starred_files():
    """The cache files of favourite pictures, and of the covers of favourite sets: those stay."""
    names = []
    for k, thumb in DB.all("SELECT k, thumb FROM img_favs"):
        kind, val = k[:1], k[2:]
        names += [f"full:{val}", f"thumb:{val}"] if kind == "i" else [f"page:{val}"] if kind == "p" else [val, _pixhost_full(val)]
        names += [thumb, _pixhost_full(thumb)]
    for tid, prev in DB.all("SELECT f.tid, t.previews FROM favs f JOIN threads t ON t.tid=f.tid"):
        first = next(iter(json.loads(prev or "[]")), "")
        names += [f"cover:{tid}:big", f"cover:{tid}:card", first, _pixhost_full(first)]
    return {_cache_file(n) for n in names if n}


def trim_cache():
    """Keep the picture cache under CACHE_MAX. What goes is fetched again when it's looked at."""
    files = []
    for e in os.scandir(CACHE_DIR):
        st = attempt(e.stat)
        if st:
            files.append((st.st_mtime, st.st_size, e.path))
    size = sum(f[1] for f in files)
    if size <= CACHE_MAX:
        return
    stays = _starred_files()
    for _, n, path in sorted(files):
        if size <= CACHE_MAX * .9:
            break
        if path not in stays and attempt(lambda: os.remove(path) or True):     # one being read right now: next time
            size -= n


def _thumb_sized(data):
    """True for a picture no bigger than the hosts' thumbnails."""
    return attempt(lambda: max(Image.open(io.BytesIO(data)).size) <= 500, default=False)


def small_instead(data, url, mode, page):
    """True for a thumbnail that came where the full-size picture was asked for."""
    return bool(page or (mode == "full" and _pixhost_full(url))) and _thumb_sized(data)


def _download(imx_id, addresses, mode, page, fallback_url):
    """(bytes or None, True when only the thumbnail came where the full picture was asked for)."""
    if page:
        data = attempt(page_picture, page, fallback_url)
        if (data is None or _is_removed_placeholder(data)) and fallback_url:
            thumb = attempt(fetch_picture, fallback_url)    # better the grid's copy than an empty viewer
            if not _looks_like_html(thumb):
                return thumb, True
        return data, False
    if imx_id:
        return fetch_imx_image(imx_id, mode) or _try_fetch(
            f"https://image.imx.to/u/{'t' if mode == 'thumb' else 'i'}/{imx_id}.jpg"), False
    data, stopgap = None, False
    for i, url in enumerate(addresses):
        data = fetch_picture(url)
        if data is not None:
            stopgap = i > 0
            break
    if data and _looks_like_html(data):                     # a pixhost show page: follow its picture link
        im = re.search(rb'https://img\d+\.pixhost\.(?:cc|to)/images/[^"\'<> ]+\.(?:jpg|jpeg|png|gif|webp)', data, re.I)
        data = (im and _try_fetch(im.group(0).decode())) or data
    if _looks_like_html(data):                              # an expired imx thumb: find it by its id
        im = re.search(r'image\.imx\.to/u/[ti]/[^/]+/([A-Za-z0-9]+)\.(?:jpg|jpeg|png|gif|webp)', addresses[-1])
        data = fetch_imx_image(im.group(1), "full") if im else data
    return data, stopgap


def serve_image(imx_id=None, url=None, mode="full", page=None, fallback_url=None, keep=True):
    """(bytes, content type) of a picture, from the disk cache or fetched once (keep=False: not stored)."""
    plain = bool(url) and not page and not imx_id
    big = _pixhost_full(url) if plain else None             # pixhost thumbs are ~300 px: full size comes from its twin
    twin = big if mode == "full" else None
    p = _cache_file(f"page:{page}" if page else f"{mode}:{imx_id}" if imx_id else twin or url or "")
    if mode == "thumb" and big and not os.path.exists(p) and os.path.exists(_cache_file(big)):
        p = _cache_file(big)                                # the full-size one is here already: use that
    data = _cached(p)
    if data:
        # a web page, an "Image removed", or a thumbnail kept in a full picture's place is tried again after a while
        if not _looks_like_html(data) and (time.time() < _wait_until.get(p, 0) or not (
                _is_removed_placeholder(data) or small_instead(data, url, mode, page))):
            return data, sniff_type(data)
    addresses = [a for a in (twin, url) if a]
    if plain and all(map(not_coming, addresses)):
        return None, "image/jpeg"                           # say so at once, without waiting for a free slot
    with _img_sem:
        data, stopgap = _download(imx_id, addresses, mode, page, fallback_url) if imx_id or url or page else (None, False)
    if _looks_like_html(data):
        return None, "image/jpeg"
    if _is_removed_placeholder(data):
        _wait_until[p] = time.time() + 900
    elif small_instead(data, url, mode, page):
        _wait_until[p] = time.time() + RETRY_LATER
    if keep and not stopgap:
        write_file(p, data)
    return data, sniff_type(data)


# ---- sharp covers: a set's first picture from its full-size original, sized for the page ---------

COVER_BOX = {"big": (1200, 1600), "card": (500, 670)}      # the picture always fills this many pixels
_cover_sem = threading.Semaphore(3)                         # covers never crowd out an open gallery
_cover_locks, _cover_fail = {}, {}                          # cache file -> its lock / until when not to try again


def _pic_name(u):
    return (u or "").rsplit("/", 1)[-1].split("?")[0].lower()


def _cover_images(tid, whole):
    hit = _feed_cache.get(tid)
    if hit or THROTTLE.offline:
        return hit[1] if hit else []
    return feed_gallery_images(tid, 12) if whole else _feed_images([fetch_feed(tid, 12)])


def _cover_record(tid, first, whole):
    """The feed's record of the picture whose thumbnail is `first` ({imx|page|url, thumb}). whole = it can sit
    anywhere in the set (a search match), not just at the start."""
    ims = attempt(_cover_images, tid, whole, default=[])    # feed busy: work it out from the thumbnail's address
    for im in ims if whole else ims[:8]:
        if first and _pic_name(first) in (_pic_name(im.get("thumb")), _pic_name(im.get("url"))):
            return im
    if ims and not whole:
        return ims[0]
    m = re.search(r"imx\.to/(?:u/)?t/(?:[^/?#]+/)*([^/?#]+)\.(?:jpe?g|png|gif|webp)", first, re.I)
    return {"imx" if m else "url": m.group(1) if m else first}


def _make_cover(tid, first, whole, box):
    im = _cover_record(tid, first, whole)
    with _cover_sem:
        data, _ct = serve_image(im.get("imx"), im.get("url"), "full", im.get("page"), keep=False)
    if _no_photo(data) or _thumb_sized(data):
        return None
    pic, out = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB"), io.BytesIO()
    k = max(box[0] / pic.width, box[1] / pic.height)
    if k < 1:
        pic = pic.resize((round(pic.width * k), round(pic.height * k)), Image.LANCZOS)
    pic.save(out, "JPEG", quality=90)
    return out.getvalue()


def cover_picture(tid, size, shown=""):
    """JPEG of the set's first picture, sharp enough for the banner ("big") or a card; None if there's only a
    thumbnail (the page keeps showing that). shown = the thumbnail on the card: a search match shows another picture
    of the set, and then that one is sharpened."""
    first = next(iter((DB.get(tid) or {}).get("previews") or ()), "")
    match = bool(shown) and _pic_name(shown) != _pic_name(first)
    p = _cache_file(f"cover:{tid}:{size}" + (f":{_pic_name(shown)}" if match else ""))
    with _cover_locks.setdefault(p, threading.Lock()):      # each cover is made once
        data = _cached(p)
        if data:
            return data
        if time.time() < _cover_fail.get(p, 0) or size not in COVER_BOX:
            return None
        data = attempt(_make_cover, tid, shown if match else first, match, COVER_BOX[size])
        if data:
            write_file(p, data)
        else:
            _cover_fail[p] = time.time() + RETRY_LATER
        return data


# ---- photos for "Most wanted" --------------------------------------------------------------------

def _fmt_count(n):
    """25800 -> "25.8K"."""
    for div, suf in ((1_000_000, "M"), (1000, "K")):
        if n >= div:
            return f"{n / div:.1f}".removesuffix(".0") + suf
    return str(n)


def _best_portrait(urls):
    """The photo that fits a tall card best: standing portraits (1.3-2.2x taller than wide) count 4x their area,
    landscapes half. '' when none loads."""
    def score(url):
        data, _ct = serve_image(url=url)                    # disk-cached: each address is fetched once, ever
        if _is_removed_placeholder(data):
            return 0
        w, h = Image.open(io.BytesIO(data)).size
        return w * h * (4 if 1.3 <= h / w <= 2.2 else 0.5 if h / w < 1.05 else 1)
    scores = {u: attempt(score, u, default=0) for u in urls}
    best = max(scores, key=scores.get, default="")
    return best if scores.get(best) else ""


def _pick_picture(urls):
    """Card photo from a star's new sets, preferring bigger copies where the host has one."""
    cands = []
    for u in urls[:4]:
        cands += [_pixhost_full(u) or (u[:-6] + "_l.jpg" if u.endswith("_s.jpg") else u), u]
    cands = list(dict.fromkeys(cands))
    return _best_portrait(cands[:6]) or (cands[0] if cands else "")


def star_photo_next():
    """The next waiting name: the best standing portrait from their 20 most viewed OLDER sets."""
    name, _ = STAR_PICS.get()
    cands = []
    for prev, last in DB.all("SELECT previews, last_img FROM threads WHERE LOWER(performer) = ? "
                             "AND date < date('now','-7 days') ORDER BY views DESC LIMIT 20", name):
        cands += [u for u in [last, *json.loads(prev or "[]")[:3]] if (u or "").startswith("http")]
    url = _best_portrait(list(dict.fromkeys(cands[:30]))[:20])
    if url:
        DB.write("INSERT OR REPLACE INTO star_pics(name,url,at) VALUES(?,?,?)", [(name, url, time.time())])
        DB.home_stale()                                     # shows after the next renewal


# ---- picture search: the Looks helper, a program of its own on this PC ---------------------------

LOOKS_URL = "http://127.0.0.1:8643"
EVERYONE = "1girl"                  # the picture tag nearly every photo has: where "without glasses" starts from
_looks_kept = {}                    # question -> (when, answer): "show more" asks again


def ask_looks(key, path, body=None):
    """The helper's answer, kept 10 minutes; None when it isn't running."""
    hit = _looks_kept.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    req = urllib.request.Request(LOOKS_URL + path, body and json.dumps(body).encode(), {"Content-Type": "application/json"})

    def get():
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    ans = attempt(get)
    reading = (ans or {}).get("read") or {}                 # still reading these pictures: ask again next time
    if ans is not None and reading.get("done", 0) >= reading.get("total", 0):
        if len(_looks_kept) > 60:
            _looks_kept.clear()
        _looks_kept[key] = (time.time(), ans)
    return ans


def looks_search(q, strict):
    """Which sets and pictures of the whole library look like `q`, best first."""
    return ask_looks((q.lower(), strict), f"/search?q={quote(q)}&strict={strict}&limit=2000")


def looks_in(q, tids, strict, **more):
    """The same for just these sets."""
    return ask_looks((q.lower(), strict, hash(tuple(tids)), *more), "/search",
                     {"q": q, "tids": tids, "limit": 5000, "strict": strict, **more})


def _pic_key(p):
    return p["tid"], _pic_name(p["url"])


def looks_leave(found, leave):
    """Picture matches without the ones that show any of `leave` ("without glasses")."""
    sets, pics, gone = found.get("sets", []), found.get("pictures", []), set()
    tids = list(dict.fromkeys(x["tid"] for x in sets + pics))
    for w in leave:
        for i in range(0, len(tids), 700):                  # the helper answers with 5,000 pictures at most
            gone.update(map(_pic_key, (looks_in(w, tids[i:i + 700], 1) or {}).get("pictures", [])))
    pics, other = [p for p in pics if _pic_key(p) not in gone], {}
    for p in pics:
        other.setdefault(p["tid"], p)
    # a set stays when it has another matching picture
    return dict(found, pictures=pics, sets=[x for x in (s if _pic_key(s) not in gone else other.get(s["tid"]) for s in sets) if x])


def match_pictures(q, leave, strict):
    """The picture half of a search: (note, matches or None, person for DB.search(), what the page says about them)."""
    named = bool(q) and (DB.is_name(q) or (" " in q and DB.is_person(q)))
    if named and not (leave and DB.is_person(q)):
        return "name", None, None, None                     # just a name: pictures would be noise
    found = looks_search(EVERYONE if named or not q else q, strict)     # only "without glasses": everyone, minus those
    if found is None:
        return "helper off" if WINDOWS or Helper.here() else "", None, None, None      # not a word about it where it can't be had
    person = says = None
    # "<name> smiling": that person's smiling pictures first, then everyone else's
    who = (q.lower(), EVERYONE) if named else DB.person_in(q, (found.get("tag_words") or []) + (found.get("face_words") or []))
    if who:
        name, look = who
        own = DB.person_tids(name)
        mine = looks_in(look, own, int(strict), read=True)  # have every picture of these sets read, not just the previews
        rest = looks_search(look, strict)
        if mine is not None and rest is not None:
            skip = set(own)
            found = {k: mine.get(k, []) + [x for x in rest.get(k, []) if x["tid"] not in skip] for k in ("sets", "pictures")}
            person = (mine.get("sets", []), own)
            look = " ".join(([] if look == EVERYONE and leave else [look]) + [f"without {w}" for w in leave])
            says = {"name": name, "look": look, "read": mine.get("read")}
    if leave:
        found = looks_leave(found, leave)
        if person:
            person = ([x for x in found["sets"] if x["tid"] in skip], own)
    return "", found, person and ([(x["tid"], x["url"]) for x in person[0]], own), says


# ---- "Single pictures" ---------------------------------------------------------------------------

def _wall_pic(im, th):
    """A wall picture; "im" is the way to its full size."""
    return {"u": im.get("thumb") or im.get("url"), "tid": th["tid"], "t": th["title"],
            "im": {k: im[k] for k in ("url", "thumb", "page", "imx") if im.get(k)}}


def name_pictures(rows):
    """Every picture of these sets, in order; a set the feed can't give right now shows its saved previews instead."""
    with ThreadPoolExecutor(4) as ex:
        galleries = ex.map(lambda th: attempt(feed_gallery_images, th["tid"], 6 if THROTTLE.offline else 25), rows)
        pics = [p for th, ims in zip(rows, galleries)
                for p in ([_wall_pic(im, th) for im in ims] if ims else
                          [{"u": u, "tid": th["tid"], "t": th["title"]} for u in th["previews"]])]
    return [p for p in pics if p["u"] and p["u"] != "null"]


def single_pictures(found, q, f, person=None):
    """Pictures that show the words, best first, at most 6 per set and 240 in all. Titles play no part. person: all of
    that person's matches come first (marked own), then up to 240 from everyone else."""
    allowed, own = None, set(person[1]) if person else set()
    if any(v for k, v in f.items() if k not in ("sort", "sdir")):       # category, studio or dates chosen: honour them
        wide = DB.search(q, dict(f, sort=""), 100000 if person else 1000, 0, [(p["tid"], p["url"]) for p in found["sets"]], person)
        allowed = {th["tid"] for th in wide["results"] if th["why"] in ("pictures", "both")}
    per, chosen, others = {}, [], 0
    for p in found.get("pictures", []):
        tid = p["tid"]
        if (allowed is None or tid in allowed) and (tid in own or per.get(tid, 0) < 6):
            tally(per, tid)
            chosen.append(p)
            others += tid not in own
            if others >= 240:
                break
    sets = DB.by_tids(per)
    return [{"u": p["url"], "tid": p["tid"], "t": sets[p["tid"]]["title"] if p["tid"] in sets else "",
             **({"im": p["im"]} if p.get("im") else {}), **({"own": 1} if p["tid"] in own else {})} for p in chosen]


# ---- what the page asks for ----------------------------------------------------------------------

def api_search(arg, _rest):
    f = {k: arg(k).strip() for k in ("forum", "studio", "perf", "nm", "since", "until", "sort", "sdir")}
    q = typed = arg("q").strip()
    clicked, fixed, leave = f["perf"] or f["nm"], None, []
    mix = arg("mix") == "1" and not clicked                 # picture matches join the title matches
    if typed and not clicked:                               # typing mistakes and "without ..." first
        try:
            fixed = None if arg("exact") == "1" else WORDS.fix(typed)
            q, leave = WORDS.split_not(fixed or typed) if mix else (fixed or typed, [])
        except Exception as e:  # noqa: BLE001
            log_line(f"search words: {type(e).__name__}")
            fixed = None
    note, found, person, says = match_pictures(q, leave, arg("strict", "2")) if mix and (q or leave) else ("", None, None, None)
    looks = None if found is None else [(s["tid"], s["url"]) for s in found.get("sets", [])]
    res = DB.search(q, f, int(arg("limit", "60")), max(0, int(arg("offset", "0"))), looks, person, leave)
    if re.fullmatch(r"[A-Za-z'\-]{3,}", q):                 # a single word: suggest its neighbours
        res["related"] = DB.related_keywords(q)
    res.update({k: v for k, v in (("looks_note", note), ("person", says),
                                  ("fixed", fixed and {"typed": typed, "to": fixed})) if v})
    if arg("pics") != "1":
        return res
    if note != "name" and not clicked:
        return dict(res, pictures=single_pictures(found, q, f, person) if found else [])
    # a name (typed, or clicked on the home page): EVERY picture of every one of their sets, 10 sets at a time
    before, own = max(0, int(arg("poff", "0") or 0)), None
    who = f["perf"] or (DB.performer_named(q) if note == "name" else "")
    if who and DB.is_person(who):                           # sets listed under them, then sets with their name in the title
        q, f, own = who, dict(f, perf=""), ([], DB.person_tids(who))
    elif who:
        q, f = "", dict(f, perf=who)
    page = DB.search(q, f, 10, before, looks, own, leave)
    rows, done, total = page["results"], before + len(page["results"]), page["total_matched"]
    return dict(res, pictures=name_pictures(rows), pics_sets=rows, pics_done=done, pics_total=total,
                pics_next=done if rows and done < total else None)


def api_add(arg, _rest):
    """A pasted link to a set: add it if it's new, and open it."""
    m = re.search(r"threads/(\d+)|[?&]t=(\d+)", arg("url"))
    if not m:
        raise ValueError("no thread number found in that link")
    return {"ok": True, "entry": index_thread(int(m.group(1) or m.group(2)))}


def api_thread(_arg, tid):
    DB.log_open(int(tid))
    attempt(index_thread, int(tid))
    return thread_gallery(int(tid))


def api_picture(arg, _rest):
    """One wall picture's way to its full size."""
    u, tid = arg("u"), int(arg("tid", "0"))
    ims = attempt(feed_gallery_images, tid, 6 if THROTTLE.offline else 25, default=[])
    im = next((im for same in (str, _pic_name) for im in ims if same(u) in (same(im.get("thumb") or ""), same(im.get("url") or ""))), None)
    return _wall_pic(im, {"tid": tid, "title": ""}) if im else {}


UPDATE = ""                         # the number of a newer Rouge, once GitHub says there is one


def look_for_update():
    """Ask GitHub which version is the newest. Nothing is downloaded or installed: the page and the tray menu just say so."""
    global UPDATE
    ask = urllib.request.Request(os.environ.get("ROUGE_UPDATES") or "https://api.github.com/repos/n000ra-crypt/rouge/releases/latest",
                                 headers={"User-Agent": "Rouge", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(ask, timeout=20) as r:
        release = json.load(r)
    newest = re.fullmatch(r"v?(\d+(?:\.\d+){1,3})", release["tag_name"])[1]
    ours = "" if WINDOWS else ".dmg" if MAC else ".AppImage"      # a version without a file for this system is no news here
    if ours and not any(f["name"].endswith(ours) for f in release.get("assets", [])):
        newest = VERSION

    def parts(v):
        return ([int(n) for n in v.split(".")] + [0, 0])[:4 if v.count(".") == 3 else 3]
    UPDATE = newest if parts(newest) > parts(VERSION) else ""


ICON = None                         # tray.py, tray_mac.py or tray_linux.py, once Rouge runs


def api_quit(_arg, _rest):
    """"Close Rouge" on the page, for desktops that have no place for the icon."""
    if ICON.visible():
        raise ValueError("close Rouge with its icon")
    threading.Timer(.5, os.kill, (os.getpid(), signal.SIGTERM)).start()       # after this answer; tray_linux.py closes everything
    return {"ok": True}


SEARCH_SETUP = None                 # Mac and Linux: search_setup.py, which works for the page there. On Windows it is a program of its own


def api_picture_search(_arg, what):
    """Setting up picture search on the page: how far it is, after starting or ending something (what: get, read, stop or nothing)."""
    if not SEARCH_SETUP:
        return {"can": False}
    if what in ("get", "read"):
        SEARCH_SETUP.begin(what, BUILT and sys._MEIPASS, lambda: (HELPER.stop(), HELPER.start()))      # it sees what is new when it starts
    elif what == "stop":
        SEARCH_SETUP.stop()
    return SEARCH_SETUP.now()


def api_status(_arg, _rest):
    """`update`: the number of a newer Rouge, or "". `no_icon`: the page has to offer what the icon's menu does.
    `news`: nobody has seen what's new in this version yet."""
    return {"version": VERSION, "news": DB.meta_get("news_seen") != VERSION, "no_icon": bool(ICON) and not ICON.visible(),
            "threads": DB.count(), "update": UPDATE, "update_page": RELEASES, "probe_pos": PROBER.done, "probe_target": PROBER.target, "probe_progress": PROBER.progress,
            "slowdown": THROTTLE.note, "probe_stats": THROTTLE.stats()}


def done(fn, *args):
    fn(*args)
    return {"ok": True}


API = {"search": api_search, "add": api_add, "thread": api_thread, "picture": api_picture, "status": api_status,
       "home": lambda a, r: DB.home(), "studios": lambda a, r: DB.all_studios(), "forums": lambda a, r: DB.forum_list(),
       "history": lambda a, r: DB.cards("history"), "favs": lambda a, r: DB.cards("favs"), "img_favs": lambda a, r: DB.img_fav_list(),
       "kwclick": lambda a, r: done(DB.kw_click, a("w")), "logsearch": lambda a, r: done(DB.log_query, a("q")),
       "history_clear": lambda a, r: done(DB.clear, "history"), "favs_clear": lambda a, r: done(DB.clear, "favs"),
       "img_favs_clear": lambda a, r: done(DB.clear, "img_favs"), "searches_clear": lambda a, r: done(DB.clear, "searches"),
       "fav_copies": lambda a, r: fav_copies(), "favs_restore": lambda a, r: DB.restore_favs(r), "fav_toggle": lambda a, r: {"fav": DB.toggle("favs", int(r))},
       "news_seen": lambda a, r: done(DB.meta_set, "news_seen", VERSION), "quit": api_quit, "picture_search": api_picture_search, "img_fav_toggle": lambda a, r: {"fav": DB.toggle("img_favs", r, int(a("tid", "0")), a("src"))}}
# Only Rouge's own page may use these: it sends the X-Rouge header, which a browser never lets another website add. Without
# this, any site open in the same browser could quietly empty the favourites or put sets in the history. OPEN: these may be asked without.
OPEN = {"status"}
_HUNG_UP = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)      # the browser closed the page meanwhile


def _own_name(host):
    """True for an address (127.0.0.1, 192.168...), localhost or a home-network name: not a website's name pointed at
    this PC."""
    h = (host or "").strip().lower()
    h = h[1:].split("]")[0] if h.startswith("[") else h.rsplit(":", 1)[0]
    return ":" in h or "." not in h or bool(re.fullmatch(r"[\d.]+", h)) or h.endswith((".localhost", ".local", ".lan", ".home", ".ts.net"))


# ---- password for other devices ------------------------------------------------------------------
# This PC opens Rouge as it is. Every other device needs the password chosen at /password on this PC; until there is one
# they stay out. The file holds a scrypt hash, never the password, and the key behind the "remember me" cookie.
LOCK_FILE = os.path.join(HERE, "password.json")
_one_try = threading.Lock()


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


def door_lock():
    """{salt, hash, key}, or None while no password is chosen."""
    return attempt(lambda: json.loads(read_file(LOCK_FILE)))


def set_password(password):
    salt = secrets.token_hex(16)
    write_file(LOCK_FILE, json.dumps({"salt": salt, "hash": _hash(password, salt), "key": secrets.token_hex(32)}).encode())


def door_ticket(lock):
    """What a signed-in device keeps as its cookie. A new password makes the old ones worthless."""
    return hmac.new(bytes.fromhex(lock["key"]), b"rouge", "sha256").hexdigest()


def right_password(lock, password):
    """One try at a time, and a second's wait after a wrong one, so guessing gets nowhere."""
    if not _one_try.acquire(timeout=5):
        return False
    try:
        right = hmac.compare_digest(_hash(password, lock["salt"]), lock["hash"])
        if not right:
            time.sleep(1)
        return right
    finally:
        _one_try.release()


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """Without looking up this computer's own name first: on a Mac that can take half a minute."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", keep=86400, **headers):
        """keep: for how many seconds the browser may show a picture again without asking."""
        text = ctype.startswith(("text/", "application/json"))
        gz = text and len(body) > 512 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        body = gzip.compress(body, 6) if gz else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if text or code >= 400 else f"public, max-age={keep}")   # never keep a "missing"
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode())

    def _file(self, name, ctype):
        """A file next to the exe, else the copy inside it."""
        data = next((read_file(p) for p in (os.path.join(f, name) for f in FOLDERS) if os.path.isfile(p)), None)
        self._send(404 if data is None else 200, (data or b"").replace(b"__ROUGE_RUN__", RUN_ID) if name == "ui.html" else data or b"", ctype)

    def _on_this_pc(self):
        """Asked from this PC itself, not through something that passes requests on (Tailscale, a tunnel, a proxy)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        return self.client_address[0].startswith("127.") and host in ("localhost", "127.0.0.1") \
            and not any(k.lower().startswith(("x-forwarded", "forwarded", "tailscale", "cf-")) for k in self.headers)

    def _other_website(self, path):
        """Another website, open in the same browser, asks for a picture or anything else. It may only link to the page itself."""
        return self.headers.get("Sec-Fetch-Site") == "cross-site" and path not in ("/", "/index.html", "/login", "/password")

    def _signed_in(self):
        lock, sent = door_lock(), re.search(r"(?:^|;\s*)rouge=([0-9a-f]{64})(?:;|$)", self.headers.get("Cookie") or "")
        return bool(lock and sent) and hmac.compare_digest(sent[1], door_ticket(lock))

    def _form(self):
        size = min(int(self.headers.get("Content-Length") or 0), 4000)
        return {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode("utf-8", "replace")).items()}

    def _door(self, mode, note="", code=200):
        page = next(read_file(p) for p in (os.path.join(f, "password.html") for f in FOLDERS) if os.path.isfile(p))
        self._send(code, page.replace(b"__MODE__", mode.encode()).replace(b"__NOTE__", note.encode()), "text/html; charset=utf-8",
                   X_Frame_Options="DENY")

    def _knock(self, path):
        """Another device without a ticket: the password page, and nothing else."""
        lock = door_lock()
        if self.command == "POST" and path == "/login" and lock:
            if not right_password(lock, self._form().get("password", "")):
                return self._door("enter", "That's not the password.", 401)
            return self._send(303, b"", "text/html", Location="/",
                              Set_Cookie=f"rouge={door_ticket(lock)}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")
        if self.command == "GET" and path in ("/", "/index.html", "/login", "/password"):
            return self._door("enter" if lock else "closed", code=401)
        self._json({"error": "password needed: refresh the page"}, 401)

    def _choose_password(self):
        """/password, on this PC only. The Origin check keeps other websites open in the same browser from sending it."""
        if self.command == "GET":
            return self._door("choose")
        form = self._form()
        password = form.get("password", "")
        if self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self._json({"error": "not allowed: refresh the page"}, 403)
        if len(password) < 8 or password != form.get("again"):
            return self._door("choose", "Too short: at least 8 characters." if len(password) < 8 else "Those two weren't the same.", 400)
        set_password(password)
        self._door("saved")

    def _looks(self, body=None):
        """/looks/... -> the Looks helper, so pages opened from other machines reach it through Rouge's own address."""
        sub = self.path.removeprefix("/looks")
        if not sub.startswith(("/status", "/setfaces", "/reading")):
            return self._json({"error": "not found"}, 404)
        try:
            with urllib.request.urlopen(urllib.request.Request(LOOKS_URL + sub, body, {"Content-Type": "text/plain"}), timeout=30) as r:
                code, data = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, data = e.code, e.read()
        except Exception:  # noqa: BLE001
            return self._json({"error": "looks helper not running"}, 503)
        self._send(code, data)

    def _picture(self, arg):
        imx_id, url, page = arg("id"), arg("u"), arg("p")
        data, ctype = serve_image(imx_id, url, arg("mode", "full"), page, url if page else None)
        if _no_photo(data):                                 # the page shows its placeholder
            return self._send(404, b"", "image/svg+xml")
        key = f"i:{imx_id}" if imx_id else f"p:{page}" if page else f"u:{url}"      # same as the page's imgKeyOf()
        if key not in _focus:
            FOCUS_Q.put(key, data)
        # a small copy in a full-size picture's place: the browser asks again soon, as the real one may come next time
        self._send(200, data, ctype, keep=60 if small_instead(data, url, arg("mode", "full"), page) else 86400)

    def _answer(self, path, arg):
        name, _, rest = path.removeprefix("/api/").partition("/")
        if not _own_name(self.headers.get("Host")) or self._other_website(path) or (
                path.startswith("/api/") and name not in OPEN and self.headers.get("X-Rouge") != "1"):
            self._json({"error": "not allowed: refresh the page"}, 403)
        elif not self._on_this_pc() and not self._signed_in():
            self._knock(path)
        elif name in ("quit", "picture_search") and not self._on_this_pc():
            self._json({"error": "only on the computer Rouge runs on"}, 403)
        elif path == "/password" and self._on_this_pc():
            self._choose_password()
        elif path in ("/login", "/password"):               # signed in already
            self._send(303, b"", "text/html", Location="/")
        elif path.startswith("/looks/"):
            size = int(self.headers.get("Content-Length") or 0)
            if size > 20_000_000:
                return self._json({"error": "too big"}, 413)
            self._looks(self.rfile.read(size) if self.command == "POST" else None)
        elif self.command == "POST":
            self._send(404, b"not found", "text/plain")
        elif path.startswith("/api/") and name in API:
            self._json(API[name](arg, unquote(rest)))
        elif path in ("/", "/index.html"):
            self._file("ui.html", "text/html; charset=utf-8")
        elif path == "/favicon.ico":
            self._file(os.path.join("icons", "rouge.ico"), "image/x-icon")
        elif path.startswith("/logos/"):                    # basename: never anything outside logos/
            kind = {".svg": "image/svg+xml", ".mp4": "video/mp4"}.get(path[-4:].lower(), "image/png")
            self._file(os.path.join("logos", os.path.basename(path)), kind)
        elif path == "/cover":                              # a set's cover, sharp (404: only a thumbnail exists)
            data = cover_picture(int(arg("tid", "0")), arg("s", "card"), arg("u"))
            self._send(200 if data else 404, data or b"", "image/jpeg")
        elif path == "/img" and (arg("id") or arg("u") or arg("p")):
            self._picture(arg)
        else:
            self._send(404, b"not found", "text/plain")

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        try:
            self._answer(u.path, lambda k, d="": qs.get(k, [d])[0])
        except _HUNG_UP:
            pass
        except Exception as e:  # noqa: BLE001
            attempt(self._json, {"error": str(e)}, 500)

    do_POST = do_GET


# ---- start-up ------------------------------------------------------------------------------------

class Helper:
    """The picture-search helper (looks folder, optional; ~5 GB of memory): runs for as long as Rouge does."""
    folder, program = os.path.join(HERE, "looks"), None

    @classmethod
    def here(cls):
        """Its files are there. On a Mac and on Linux they come first
        and the rest is fetched after them, so there python.txt says it is complete."""
        return os.path.exists(os.path.join(cls.folder, "looks_server.py" if WINDOWS else "python.txt"))

    def start(self):
        """With the Python named in looks/python.txt, else the normal one."""
        script = os.path.join(self.folder, "looks_server.py")
        if not self.here() or answers(urlsplit(LOOKS_URL).port):
            return
        named = attempt(lambda: read_file(os.path.join(self.folder, "python.txt")).decode("utf-8-sig").splitlines()[0].strip())
        self.program = subprocess.Popen([named or ("pythonw.exe" if WINDOWS else "python3"), "-I", script, "--with-rouge"],
                                        cwd=self.folder, close_fds=True,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=0x08000000 if WINDOWS else 0,       # no window
                                        env=SEARCH_SETUP.surroundings() if SEARCH_SETUP else None)

    def ready(self):
        """It has loaded, or it isn't part of this copy of Rouge."""
        if self.program is None and not answers(urlsplit(LOOKS_URL).port):
            return True
        return bool((attempt(lambda: json.load(urllib.request.urlopen(LOOKS_URL + "/status", timeout=2))) or {}).get("ready"))

    def stop(self):
        if self.program:
            self.program.terminate()
            attempt(self.program.wait, 5)       # its port is free again before Rouge can be opened anew
            self.program = None


HELPER = Helper()


def answers(port):
    """Is something listening on this port of this PC?"""
    return attempt(lambda: socket.create_connection(("127.0.0.1", port), 1).close() or True, default=False)


def upkeep():
    """Everything that goes on behind the page, started one after the other."""
    _focus.update((k, f) for k, f in DB.all("SELECT k,focal FROM focals") if f is not None)
    every(0, focus_next)
    attempt(DB.tidy_names)
    every(6 * 3600, DB.tidy_names, first=6 * 3600)          # names learnt from new sets can settle older ones
    every(20 * 60, DB.home, first=20 * 60)                  # keep the home page fresh even when nobody opens it
    every(24 * 3600, lambda: attempt(look_for_update), first=5)      # offline or refused: tomorrow is soon enough
    every(3600, weekly_fav_copy)                            # looked at every hour, as the PC isn't always on
    every(3600, trim_cache, first=120)
    if DB.write(f"DELETE FROM threads WHERE forum_id IS NULL OR forum_id NOT IN ({marks(SCOPE)})", [SCOPE]):
        DB.drop_caches()
    if not NO_FEED:
        every(0, PROBER.run)
        every(6 * 3600, fill_studios)
        every(12 * 3600, refresh_views, first=600)
        every(0, star_photo_next)
    attempt(DB.make_home)                                   # so the first visit doesn't wait ~2 s


def main():
    """One program: the engine, the icon by the clock, and the page in the browser."""
    global ICON, SEARCH_SETUP
    if WINDOWS:                             # here, as the picture-search programs import this file without it
        import tray
    elif MAC:
        import tray_mac as tray
    else:
        import tray_linux as tray
    if not WINDOWS:
        import search_setup as SEARCH_SETUP
        SEARCH_SETUP.use(HERE)
    ICON = tray
    if WINDOWS and ("--get-picture-search" in sys.argv or "--read-new-pictures" in sys.argv):    # a job of its own, with its own window
        import search_setup
        search_setup.use(HERE)
        return search_setup.main(tray.first_copy, os.path.join(tray.ICON_DIR, "rouge.ico"))
    url = f"http://localhost:{PORT}"
    show = (lambda: None) if BACKGROUND else (lambda: webbrowser.open(url))
    if BUILT and WINDOWS:                   # programs started from the exe look for their own DLLs, not in its unpack folder
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    elif BUILT and not MAC:                 # the same for Linux: the browser must not load Rouge's libraries
        before = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        if before:
            os.environ["LD_LIBRARY_PATH"] = before
        elif sys._MEIPASS in os.environ.get("LD_LIBRARY_PATH", ""):
            del os.environ["LD_LIBRARY_PATH"]
    if not tray.first_copy(f"Rouge-{PORT}") or answers(PORT):   # never let two copies write index.db at once
        print(f"Rouge is already running at {url}")
        for _ in range(90):                                     # the other one may still be starting
            if answers(PORT):
                return show()
            time.sleep(1)
        return

    def start():
        global DB, WORDS
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            srv = Server(("", PORT), Handler)      # all addresses: phones on the wifi too
            db = DbIndex(os.path.join(HERE, "index.db"))
            WORDS = search_words.Words(db, FOLDERS[::-1], os.path.join(HERE, "looks", "looks.db"))
            DB = db
        except Exception as e:  # noqa: BLE001  there is no window to read this in
            log_line(f"start: {type(e).__name__}: {e}")
            tray.warn(f"Rouge couldn't start.\n\n{e}")
            os._exit(1)
        in_background(upkeep)
        if SEARCH_SETUP and SEARCH_SETUP.ready() and BUILT:     # this version's programs, if Rouge is newer than they are
            attempt(SEARCH_SETUP.unpack, sys._MEIPASS)
        attempt(HELPER.start)
        print(f"Rouge is running at {url}")
        show()
        srv.serve_forever()

    def close():
        if SEARCH_SETUP:
            SEARCH_SETUP.stop()
        HELPER.stop()

    in_background(start)
    tray.run(url, lambda: (DB.count(), HELPER.ready(), UPDATE) if DB else (None, False, ""), RELEASES, close)
    os._exit(0)                             # the background jobs never end by themselves


if __name__ == "__main__":
    main()
