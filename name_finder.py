"""Works out who a set shows from its title, for sets the usual reading ("Studio - Name - ...") can't place.
It learns from the library: which words are first and last names, and which are just title words."""
import re

SMALL = {"a", "an", "the", "with", "and", "or", "in", "on", "at", "of", "to", "for", "by", "from", "is", "her", "his",
         "set", "photoset", "part", "vol", "pt", "no", "my", "your", "i", "it", "she", "he", "we", "you", "this", "that"}
_TOK = re.compile(r"[^\W\d_][\w’']*(?:\.[^\W\d_]\w*)*\.?|\d+|[&,+:!?/.]")
_PARTS = re.compile(r"\s+[-–—|:~]\s+|\s*[–—|]\s*|\s+-|-\s+")


def key(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class NameFinder:
    def __init__(self, rows, real):
        """rows: (title, studio, brand, performer) of the whole library; real = everyday words."""
        self.real = real
        self.first, self.last, self.alone, self.full = {}, {}, {}, {}   # word -> how many different names / sets
        self.who, self.word = {}, {}                                    # uses in names, uses elsewhere in titles
        self.st, self.pf = {}, {}
        firsts, lasts = {}, {}
        for title, studio, brand, perf in rows:
            sk = key(studio or brand)
            if sk:
                self.st[sk] = self.st.get(sk, 0) + 1
            if not perf:
                continue
            self.pf[key(perf)] = self.pf.get(key(perf), 0) + 1
            p = perf.lower().split()
            if len(p) in (2, 3):
                firsts.setdefault(p[0], set()).add(p[-1])
                lasts.setdefault(p[-1], set()).add(p[0])
                self.full[" ".join(p)] = self.full.get(" ".join(p), 0) + 1
            elif len(p) == 1:
                self.alone[p[0]] = self.alone.get(p[0], 0) + 1
            for x in p:
                self.who[x] = self.who.get(x, 0) + 1
            t = (title or "").lower()
            if perf.lower() in t:
                rest = t.replace(perf.lower(), " ", 1).split(" - ", 1)[-1] if sk else t.replace(perf.lower(), " ", 1)
                for x in set(re.findall(r"[^\W\d_]+", rest)):
                    self.word[x] = self.word.get(x, 0) + 1
        self.first = {x: len(v) for x, v in firsts.items()}
        self.last = {x: len(v) for x, v in lasts.items()}

    def share(self, x):
        """How often this word is part of a name, of all the times it's used."""
        a, b = self.who.get(x, 0), self.word.get(x, 0)
        return a / (a + b) if a + b else 0.0

    def is_first(self, w, sure=0.7):
        x = w.lower()
        return w[:1].isupper() and x not in SMALL and (self.first.get(x, 0) >= 3 or self.alone.get(x, 0) >= 5) and self.share(x) >= sure

    def is_last(self, w):
        x = w.lower()
        if not w[:1].isupper() or x in SMALL or (len(x) > 3 and w.isupper()):
            return False
        if self.last.get(x, 0) >= 2:
            return self.share(x) >= 0.6
        return len(x) >= 3 and x not in self.real and self.word.get(x, 0) <= 1 + self.who.get(x, 0)

    def parts(self, title, studio, brand):
        t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")
        g = [x.strip() for x in _PARTS.split(t) if key(x)]
        own = {key(studio), key(brand)}
        while g:
            k = key(g[0])
            if k in own or not re.search(r"[A-Za-z]", g[0]) or (self.st.get(k, 0) >= 3 and self.st[k] > 3 * self.pf.get(k, 0)):
                g.pop(0)
            else:
                break
        return g

    def find(self, title, studio="", brand=""):
        """(name, how) or ('', '')."""
        for n, part in enumerate(self.parts(title, studio, brand)[:4]):
            w = [x if len(x) == 1 else re.sub(r"(?:['’]s|\.)$", "", x) for x in _TOK.findall(part)]
            while w and (w[0].isdigit() or not w[0][0].isalpha()):
                w.pop(0)
            if not w:
                continue
            for i in range(len(w) - 1):                                  # a full name the library knows already
                for size in (3, 2):
                    p = w[i:i + size]
                    if len(p) == size and all(x[:1].isupper() for x in p) and self.full.get(" ".join(p).lower(), 0) >= 1 \
                            and (self.share(p[0].lower()) >= 0.6 or i == 0 and n == 0) and self.share(p[-1].lower()) >= 0.5:
                        return " ".join(p), "known name" if i or n else "known name in front"
            f, two = self.is_first(w[0]), len(w) > 1 and self.is_last(w[1])
            if f and two:
                if len(w) == 3 and self.is_last(w[2]) and not self.is_last(w[1]):
                    return " ".join(w[:3]), "three words"
                return " ".join(w[:2]), "first + last" + ("" if len(w) == 2 else ", more after") + (", later part" if n else "")
            if n == 0 and self.is_first(w[0], 0.85) and (len(w) == 1 or not w[1][:1].isalpha() or w[1].islower()
                                                         or w[1].lower() in self.real and not self.is_last(w[1])):
                return w[0], "first name alone" + ("" if len(w) == 1 else ", more after")
        return "", ""
