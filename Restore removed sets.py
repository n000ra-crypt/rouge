"""Puts the sets that were moved out as "dead" (table threads_removed) back into Rouge's library.
Close Rouge first (tray icon -> Close Rouge), then double-click this, then start Rouge again.
Prints counts only."""
import os, sqlite3
db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.db")
c = sqlite3.connect(db, timeout=60)
try:
    cols = [r[1] for r in c.execute("PRAGMA table_info(threads)")]
    n = c.execute("SELECT COUNT(*) FROM threads_removed").fetchone()[0]
except sqlite3.OperationalError:
    input("Nothing was removed - nothing to restore. Press Enter."); raise SystemExit
with c:
    cl = ",".join(cols)
    c.execute(f"INSERT OR IGNORE INTO threads({cl}) SELECT {cl} FROM threads_removed")
    c.execute("DELETE FROM threads_removed")
input(f"{n:,} sets are back in the library. Start Rouge again. Press Enter to close.")
