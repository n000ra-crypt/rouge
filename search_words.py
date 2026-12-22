"""What the typed words mean, before anything is searched: typing mistakes, names written together,
"without ...", and the small words that say nothing. Nothing here reads or changes the library itself.

real_words.txt.gz = 58,000 real words, so a rare but correct word ("gazebo") is never "corrected"."""
import gzip
import os
import re
import sqlite3
import time

SMALL = {"a", "an", "the", "with", "and", "or", "in", "on", "at", "of", "to", "for", "by", "from", "is", "are",
         "her", "his", "their", "while", "wearing", "who", "has", "having", "some"}
SLIPS = {"teh": "the", "hte": "the", "wiht": "with", "wih": "with", "wtih": "with", "adn": "and", "nad": "and",
         "whitout": "without", "witout": "without", "withot": "without", "wihtout": "without", "withou": "without"}
_NOT = r"(?:without|no|not|minus|except)"
_LONG = ("looking at camera", "looking at the camera", "looking at viewer", "eyes closed", "closed eyes", "mouth open")


def key(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def tokens(q):
    return [t for t in re.split(r"[^\w]+", (q or "").strip().lower()) if t]


def telling(q):
    """The words worth matching in titles: 'hat on the beach' -> hat, beach. A lone last letter is an initial."""
    t = tokens(q)
    return [w for i, w in enumerate(t) if w not in SMALL or (len(w) == 1 and i and i == len(t) - 1)] or t


def distance(a, b, most):
    """Mistakes between two words (a letter wrong, missing, extra, or two swapped); most + 1 when there are more."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        old, row2 = row, [i]
        for j, y in enumerate(b, 1):
            v = min(old[j] + 1, row2[j - 1] + 1, old[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                v = min(v, before[j - 2] + 1)
            row2.append(v)
        if min(row2) > most:
            return most + 1
        before, row = old, row2
    return row[-1]


def _mask(s):
    m = 0
    for ch in s:
        o = ord(ch)
        m |= 1 << (o - 97 if 97 <= o <= 122 else 26 + o % 10)
    return m


def _single(s):
    """'glasses' and 'glases' alike: a doubled letter is the easiest one to get wrong."""
    return re.sub(r"(.)\1+", r"\1", s)


class Near:
    """Finds the closest of many known words fast: most are ruled out by their length and letters alone."""

    def __init__(self, known):              # known: {key: (weight, what to write)}
        self.by_len = {}
        for k, (w, say) in known.items():
            self.by_len.setdefault(len(k), []).append((_mask(k), k, w, say))

    def find(self, k, most, least=0):
        m, best = _mask(k), None
        for n in range(len(k) - most, len(k) + most + 1):
            for mk, kk, w, say in self.by_len.get(n, ()):
                if w < least or (m ^ mk).bit_count() > 2 * most:
                    continue
                d = distance(k, kk, most)
                if d <= most:
                    r = (d, kk[0] != k[0], _single(kk) != _single(k), -w)
                    if best is None or r < best[0]:
                        best = (r, say)
        return None if best is None else (best[0][0], best[1], -best[0][3])


class Words:
    def __init__(self, db, folders, looks_db):
        self.db, self.looks_db, self.at = db, looks_db, 0
        self.real = set()
        for f in folders:
            p = os.path.join(f or "", "real_words.txt.gz")
            if f and os.path.isfile(p):
                self.real = set(gzip.open(p, "rt", encoding="utf-8").read().split())
        self.tags, self.tag_words = set(), set()

    def _learn(self):
        """Names, studios and title words, renewed every 30 minutes."""
        if time.time() - self.at < 1800:
            return
        db = self.db
        if not self.tags and os.path.isfile(self.looks_db):
            try:
                c = sqlite3.connect("file:" + self.looks_db.replace("\\", "/") + "?mode=ro", uri=True, timeout=3)
                self.tags = {r[0].replace("_", " ").lower() for r in c.execute("SELECT name FROM tag_names")}
                c.close()
            except sqlite3.Error:
                pass
            self.tag_words = {w for t in self.tags for w in re.findall(r"[a-z]{3,}", t)}
        full, _start = db._names()
        people = {}
        for n, c in full.items():
            k = key(n)
            if len(k) >= 5 and " " in n and (k not in people or c > people[k][0]):
                people[k] = (c, n)
        self.all_studios = set(db.studio_groups())
        self.studios = {k: (c, n) for k, (n, c, _sp) in db.studio_groups().items() if k and c >= 2}
        self.people = people
        self.name_words = {w for n in full for w in n.split()}
        db.conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.title_words USING fts5vocab('main','threads_fts','row')")
        self.count = dict(db.conn.execute("SELECT term, doc FROM temp.title_words WHERE doc >= 2").fetchall())
        words = {w: (c, w) for w, c in self.count.items() if c >= 25 and re.fullmatch(r"[a-z]{3,}", w)
                 and (w in self.real or w in self.tag_words or w in self.name_words or c >= 400)}
        for w in self.tag_words:
            words.setdefault(w, (25, w))
        self.near_words = Near(words)
        # a person's name wins over a studio with as many sets
        both = {k: (c, n) for k, (c, n) in self.studios.items() if len(k) >= 5}
        for k, (c, n) in people.items():
            if k not in both or c >= both[k][0]:
                both[k] = (c, n)
        self.near_names = Near(both)
        self.at = time.time()

    def _plain(self, w):
        """An everyday word, not (part of) a name."""
        return w in SMALL or w in self.tag_words or (w in self.real and w not in self.name_words)

    def _known(self, w):
        return w in SMALL or w in self.real or w in self.tag_words or w in self.name_words or self.count.get(w, 0) >= 8 \
            or not re.fullmatch(r"[a-z]{4,}", w) or key(w) in self.studios

    def _unfinished(self, part, least=1):
        """True when this many sets hold these words, or words that begin like them ("ava exam")."""
        try:
            return len(self.db.conn.execute("SELECT 1 FROM threads_fts WHERE threads_fts MATCH ? LIMIT ?",
                                            ('"' + " ".join(part).replace('"', " ") + '" *', least)).fetchall()) >= least
        except sqlite3.OperationalError:
            return False

    def _name(self, part):
        """The name or studio meant by these words, when they are nearly but not quite one."""
        k = key(" ".join(part))
        if len(k) < 5 or k.isdigit() or all(self._plain(w) for w in part):
            return None
        if len(part) == 1 and k in self.people and self.count.get(k, 0) < 5:
            return self.people[k][1]                # written together
        if k in self.people or k in self.studios or self.db._mentions(" ".join(part)):
            return None                             # it exists the way it's typed
        if len(part) == 1 and self._known(part[0]):
            return None
        if self._unfinished(part):
            return None                             # the start of a name: the search finds those by itself
        got = self.near_names.find(k, 1 if len(k) < 12 else 2)
        return got[1] if got else None

    def fix(self, q):
        """The words that were probably meant, or None when the typed ones are fine."""
        self._learn()
        w = [x for x in re.sub(r"[,;]+", " ", (q or "").lower()).split() if x]
        if not w or len(w) > 12 or len(key(q)) < 4 or self.db.is_person(" ".join(w)) or key(q) in self.all_studios \
                or (len(w) > 1 and self._unfinished(w, 1 if len(w) > 2 else 5)):
            return None
        typed, w = w, [SLIPS.get(x, x) for x in w]
        got = self._name(w) if len(w) <= 4 else None
        if got:
            return got
        out, i = [], 0
        while i < len(w):
            for size in range(min(3, len(w) - i), 0, -1):      # a name with a mistake inside a longer search
                part = w[i:i + size]
                if part == w or part[0] in SMALL or part[-1] in SMALL:
                    continue
                if size > 1 and (self.db.is_person(" ".join(part)) or key(" ".join(part)) in self.studios):
                    out += part
                    break
                if size > 1 and all(self._known(x) for x in part):
                    continue                        # real words side by side aren't a name with a mistake
                got = self._name(part)
                if got:
                    out += got.split()
                    break
            else:
                x, size = w[i], 1
                if not self._known(x):
                    got = self.near_words.find(x, 1 if len(x) < 8 else 2, 25)
                    if got and got[2] >= 8 * self.count.get(x, 0):
                        x = got[1]
                out.append(x)
            i += size
        for i in range(len(out) - 1):                          # "reed dress": two real words, one letter from a look
            a, b = out[i], out[i + 1]
            if a in SMALL or b in SMALL or f"{a} {b}" in self.tags or b not in self.tag_words or len(a) < 3 \
                    or self.db._mentions(f"{a} {b}"):
                continue
            near = [t for t in self.tags if t.endswith(" " + b) and t.count(" ") == 1 and distance(a, t.split()[0], 1) == 1]
            if near:
                out[i] = max(near, key=lambda t: self.count.get(t.split()[0], 0)).split()[0]
        return " ".join(out) if out != typed else None

    def split_not(self, q):
        """'blonde without glasses on the beach' -> ('blonde on the beach', ['glasses']). "no bra" and the like
        stay as they are: the picture tags have their own word for those."""
        self._learn()
        s, leave = " " + " ".join((q or "").lower().replace(",", " , ").split()) + " ", []
        if self.db.is_person(s.strip()) or key(s) in self.studios:
            return q, []
        s = re.sub(r" -(?=[a-z])", " without ", s)
        pos = 0
        while True:
            m = re.compile(rf" {_NOT} (?:any |a |an |the |wearing )*").search(s, pos)
            if not m:
                break
            rest = s[m.end():].split()
            take = next((len(p.split()) for p in _LONG if " ".join(rest).startswith(p)), 0)
            if not take and len(rest) > 1 and " ".join(rest[:2]) in self.tags:
                take = 2
            if not take and rest and rest[0] not in SMALL and rest[0].isalpha() and not re.fullmatch(_NOT, rest[0]):
                take = 1
            what = " ".join(rest[:take])
            plain = m.group(0).split()[0] in ("no", "not")
            if not take or (plain and (f"no {what}" in self.tags or not all(self._plain(x) or x in SMALL for x in rest[:take]))):
                pos = m.start() + 1
                continue
            leave.append(what)
            s = s[:m.start()] + " " + " ".join(rest[take:]) + " "
        s = " ".join(s.replace(" , ", " ").split())
        w = s.split()                                           # nothing dangling: "blonde with" -> "blonde"
        while w and w[-1] in SMALL and leave:
            w.pop()
        while w and w[0] in SMALL and leave:
            w.pop(0)
        return (" ".join(w), leave) if leave else (q, [])
