"""Fetches thumbnails for model_reader.py over kept-open connections.

imx.to forwards every picture request to another of its servers, so a fresh connection each time
meant 2-3 set-ups per picture: 16 pictures/s with 10 connections. Kept open, the same 10 connections
reach the cap below (measured 12-21: 37/s, no refusals). Limits per site: connections at once, and
pictures a second; a site that says "too many requests" is left alone for 1 -> 10 minutes.
"""
import hashlib
import io
import re
import threading
import time
import urllib.parse

import urllib3
from PIL import Image

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
AT_ONCE = {"imx.to": 10, "vipr.im": 6, "pixhost.to": 5}      # anything else: 4
A_SECOND = {"imx.to": 40, "vipr.im": 15, "pixhost.to": 12}   # anything else: 8
STARTS = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF")     # jpeg, png, gif, webp
TRY_AGAIN = "try again"      # failed for a passing reason (busy, timeout); None = gone for good
log = print

_pool = urllib3.PoolManager(num_pools=40, maxsize=10, retries=False,
                            timeout=urllib3.Timeout(connect=6, read=8), headers={"User-Agent": UA})
_lock = threading.Lock()
_sites = {}


class _Site:
    def __init__(self, name):
        self.name = name
        self.gate = threading.BoundedSemaphore(AT_ONCE.get(name, 4))
        self.gap, self.next, self.rest, self.rest_len = 1 / A_SECOND.get(name, 8), 0.0, 0.0, 60.0


def site_of(url):
    name = ".".join((urllib.parse.urlsplit(url).hostname or "").lower().split(".")[-2:])
    return "pixhost.to" if name == "pixhost.cc" else name


def _get(url, referer):
    """The answer after following the site's forwarding."""
    for _ in range(6):
        r = _pool.request("GET", url, headers={"User-Agent": UA, "Referer": referer}, redirect=False)
        body = r.data
        if r.status not in (301, 302, 303, 307, 308) or not r.headers.get("Location"):
            return r.status, body
        url = urllib.parse.urljoin(url, r.headers["Location"])
    return 404, b""


def download(url, dead_sites=(), stand_ins=()):
    """PIL picture, None (gone for good) or TRY_AGAIN."""
    name = site_of(url)
    if name in dead_sites:
        return None
    if name == "imx.to":
        url = re.sub(r"^http://", "https://", url)           # saves one forwarding
    with _lock:
        site = _sites.setdefault(name, None) or _sites.__setitem__(name, _Site(name)) or _sites[name]
    with site.gate:
        while time.time() < site.rest:
            time.sleep(min(5.0, max(0.1, site.rest - time.time())))
        with _lock:
            at = max(time.time(), site.next)
            site.next = at + site.gap
        time.sleep(max(0.0, at - time.time()))
        try:
            status, body = _get(url, f"https://{name}/")
        except Exception:  # noqa: BLE001 - timeouts, dropped connections
            return TRY_AGAIN
        if status in (429, 503, 509):
            with _lock:
                if time.time() >= site.rest:
                    site.rest = time.time() + site.rest_len
                    log(f"{name} asked us to slow down - resting it {site.rest_len:.0f} s")
                    site.rest_len = min(600.0, site.rest_len * 2)
                    site.gap = min(site.gap * 1.5, 1.0)       # and go slower afterwards
            return TRY_AGAIN
        if status != 200:
            return None if status in (403, 404, 410) else TRY_AGAIN
        site.rest_len = 60.0
    if len(body) < 2000 or not body.startswith(STARTS):
        return None
    if len(body) < 400000 and hashlib.sha1(body).hexdigest()[:8] in stand_ins:
        return None
    try:
        return Image.open(io.BytesIO(body)).convert("RGB")
    except Exception:  # noqa: BLE001 - broken file
        return None
