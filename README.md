# Rouge

A personal, local web app: a fast search and a good-looking picture viewer on top of a forum's public thread feed.
It runs on your own Windows PC and opens in the browser. Adults only.

This repository holds the code and nothing else: no pictures, no library, no studio logos, no intro film.

## Run

Needs Python 3.14 (the version it is made and tested with).

    pip install -r requirements.txt
    python viper_app.py

Then open <http://localhost:8642>. The library starts empty and fills up by itself, newest sets first.

For everyday use, `Rebuild.bat` builds `Rouge Engine.exe` (the server) and `Rouge Tray.exe` (the icon by the clock,
with Open / Start / Close). `Start Rouge hidden.vbs` starts both without a window, for example at sign-in.

**Rouge has no password.** Anyone on the same network can open it at the PC's address, so don't put it on the internet.

## What it does

- Search by name, studio or title, with typing mistakes put right and "without ..." understood.
- Search by look ("red dress") and by face expression, when the separate picture-search helper is installed. Not included here;
  Rouge works without it.
- Home page with trending sets, the week's most wanted, newest sets, studios and names.
- Full-size viewer, history, favourite sets and favourite pictures (with a weekly saved copy).
- Works on a phone.

## How it collects the library

It asks the feed for one thread number after another. If the feed refuses, slows down or starts denying threads that
exist, Rouge halves its speed and climbs back after a clean stretch. Once everything is checked it looks for new sets every
3 hours, and refreshes the view counts of the newest 1,500 sets every 12 hours. Pictures come from their own hosts and are
kept in `cache/`.

## Files

| File | What it is |
| --- | --- |
| `viper_app.py` | The engine: library, search, picture fetching, web server |
| `search_words.py` | What the typed words mean: mistakes, names, "without ..." |
| `name_finder.py` | Works out who a set shows when its title is unclear |
| `real_words.txt.gz` | Everyday words, so a correct word is never "corrected" |
| `ui.html` | The whole page |
| `viper_status.pyw` | The tray icon |
| `make_icons.py`, `icons/` | The icons, and what draws them |
| `Restore favourites.py`, `Restore removed sets.py` | Bring back saved favourites, or sets that were taken out |

`AGENTS.md` lists what must keep working when the code is changed.
