"""Whole-set readings of the models people search for ("<name> smiling"), kept in deep.db.

looks.db knows the ~4 preview pictures of every set. deep.db knows EVERY picture of the sets that
belong to a model somebody searched for together with a look. The Looks helper queues those sets
(table todo) and starts model_reader.py, which reads them; next time the answer is instant.
"""
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEEP_DB = os.environ.get("ROUGE_DEEP_DB") or os.path.join(HERE, "deep.db")
RETRY_AFTER = 6 * 3600          # a set that wouldn't load is tried again after this long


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
