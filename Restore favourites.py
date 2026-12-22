"""Puts starred sets and pictures back from a saved copy (folder "Favourites backup").
Double-click it. Rouge can stay open. It only adds back what's missing: nothing is un-starred.
Prints counts and dates only."""
import glob, json, os, sqlite3, sys, time

here = os.path.dirname(os.path.abspath(__file__))


def restore(path, db):
    d = json.load(open(path, encoding="utf-8"))
    c = sqlite3.connect(db, timeout=60)
    with c:
        a = sum(c.execute("INSERT OR IGNORE INTO favs(tid,at) VALUES(?,?)", r).rowcount for r in d["favs"])
        b = sum(c.execute("INSERT OR IGNORE INTO img_favs(k,tid,thumb,at) VALUES(?,?,?,?)", r).rowcount for r in d["img_favs"])
    c.close()
    return a, b


def main():
    files = sorted(glob.glob(os.path.join(here, "Favourites backup", "favourites *.json")), reverse=True)
    if not files:
        return input("There is no saved copy yet. Press Enter to close.")
    print("Saved copies, newest first:\n")
    for i, f in enumerate(files, 1):
        d = json.load(open(f, encoding="utf-8"))
        print(f"  {i}.  {time.strftime('%d %b %Y, %H:%M', time.localtime(d['saved']))}   {len(d['favs'])} sets, {len(d['img_favs'])} pictures")
    n = input("\nWhich one? Type its number and press Enter (just Enter = cancel): ").strip()
    if not n.isdigit() or not 1 <= int(n) <= len(files):
        return input("Nothing changed. Press Enter to close.")
    a, b = restore(files[int(n) - 1], os.path.join(here, "index.db"))
    input(f"\nPut back: {a} sets and {b} pictures. Refresh the Rouge page to see them. Press Enter to close.")


if __name__ == "__main__":
    main()
