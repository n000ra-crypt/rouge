# Rules for editing this project

Rouge is one program: `Rouge.exe`, `Rouge.app` (Mac) and `Rouge.AppImage` (Linux), all from `viper_app.py` + an icon. Don't break that:

- Double-click starts everything and opens the page; a second double-click only opens the page. "Close Rouge" in the tray
  menu ends everything, the picture-search helper included. Rouge doesn't start at Windows sign-in (the user's choice).
- New version: change `VERSION` in `viper_app.py`, write what's new under that number in `NEWS` in `ui.html` (everyone sees it once), build, then publish a GitHub release tagged `v<VERSION>` with `Rouge.exe`,
  `Rouge-Deluxe.exe`, `Rouge-Deluxe.dmg` and `Rouge-Deluxe.AppImage` (the last two are built as `Rouge.dmg` and `Rouge.AppImage` and renamed for the release;
  they come from the "Build" run on GitHub of that same commit). Every Rouge looks at that tag once a day (`look_for_update`), so a tag must never be ahead of its files.
- Rouge is for ordinary people: no command window may ever show. Programs it starts get no window (`0x08000000`), and long jobs
  show a progress bar (`search_setup.py`; `Rouge.iss` shows the same one inside the installer).
- Keep the `--background` flag in `viper_app.py`: with it, the app must never
  call `webbrowser.open`. Keep the port default 8642.
- Never put `logos/` or the intro film in a build: it is public, and they aren't ours. Rouge reads them next to the exe.
- Everything comes from the forum's thread feed,
  `https://viper.click/vr.php?t=<thread number>` (`fetch_feed`, `_parse_feed`).
  viper.to itself is blocked on this connection; the app no longer uses it
  (post-text backfill, forum listing crawl and the site's own search were
  removed 2026-12-15). Don't add anything that waits on viper.to.
- Every prober request must go through `THROTTLE.acquire()/release()` (see
  `_probe`): it backs off automatically when the feed pushes back.
  Don't raise `PROBE_WORKERS` above 12 or bypass the throttle. Feed requests
  reuse kept-open connections and are capped at `FEED_MAX_PER_SEC = 20` (the
  user's choice) — don't raise it without asking. Keep the
  "long run of missing threads" check (`MISS_RUN_CHECK`): it catches a feed
  that quietly refuses by pretending threads don't exist.
- Keep `Prober.watch()`: after the full crawl it looks for brand-new threads
  every `WATCH_EVERY` s. Never let the prober just stop once all numbers are
  checked — new threads appear above the newest known one every day.
- After changing a `.py` file, rebuild with `Rebuild.bat`. `ui.html` and
  `logos/` changes need no rebuild.
- `ui.html` contains `__ROUGE_RUN__`; the engine swaps in the time it was started (`RUN_ID`). The intro plays once per start, per browser. Keep both.

## Windows, Mac and Linux (2026-12-22)
- `WINDOWS` / `MAC` in `viper_app.py` say where it runs. What differs: `own_folder()` (where the library lives), the icon (`tray.py`,
  `tray_mac.py`, `tray_linux.py`; menu and state are shared in `tray_state.py`), picture search (`search_setup.py`).
- Picture search on a Mac (Apple's chip, macOS 14+) and on Linux: the app carries the programs in `looks/` and the engine files they borrow as plain files (`Rouge.spec`), and
  copies them to the library folder, where they run with a Python of their own. The home page has the button and the bar
  (`/api/picture_search/get|read|stop`, only from the PC itself), shown only where it can work. `looks/python.txt` = it is complete.
- `CARD` in `looks/deep_store.py` is what the models run on (`cuda` or `mps`). Apple's takes one model at a time: use it inside `with D.TURN:`.
  It also gets some sums wrong without any error (12-23: every picture got the same fingerprint), so `card_check.py` compares it with the
  processor during the setup and writes what to use into `looks/card.txt`.
- `packaging/check_search.py` tries all of it with three public pictures: on Google Colab for Linux (`linux_card.ipynb`), on Codemagic for the Mac.
- Opening the Mac app a second time starts nothing: the Mac tells the running one (`applicationShouldHandleReopen`), which opens the page.
- Some Linux desktops show no icons. Then `/api/status` says `no_icon` and the home page offers "Close Rouge" (`/api/quit`).
- `packaging/check_build.py` must pass on all three before a release (`.github/workflows/build.yml` runs it). It sets `ROUGE_NO_FEED`,
  so GitHub's machines never ask the forum for anything. Never let a test run without it.
- A Mac or Linux Rouge only mentions a new version when the release has a `.dmg` / `.AppImage`.

## Search words and model names (2026-12-21)
- `search_words.py`: typing mistakes, names written together, "without ...", small words. `/api/search` answers
  `fixed: {typed, to}` when it corrected something; `exact=1` searches just what was typed. A word that exists
  (name, studio, `real_words.txt.gz`, picture tag, or 8+ titles) must never be "corrected".
- `name_finder.py`: reads the model from titles the NameBook can't place. Table `names_found` (tid, performer, how)
  keeps every worked-out name so re-reading a set can't lose it; `names_before` holds what was there before.
- `SISTER_SITES`: Tainster titles name a sister site before the model; those words are never a model.
- `names_found` is final: a set listed there keeps that name ("" = nobody, or a cast) when re-read and at start-up.
- Table `casts` (tid, names "A, B, C", how): everyone in a set with several models (parties). `performer` stays empty for casts of 3+.
 The names are also added to the post text (`\nCast: ...`) so the word search finds them; `add_entries` puts them back when a set is re-read.
 `search()` ranks a full name found in a cast just below the model's own sets; `/api/thread/<tid>` returns `cast`, shown under the facts.
- `real_words.txt.gz` must be in the `.spec` datas.

## Slimmed down (2026-12-22)
- Engine, page and tray were rewritten shorter; what they do is the same. The version before: `_backup-20261222-before-half`.
- `looks/model_reader.py` (and the local `faces_full.py`) import a copy of `viper_app.py`. Keep these names and what they take:
  `DEAD_HOSTS`, `PIXHOST_THUMB`, `STAND_INS`, `FeedMissing`, `_headers`, `_host_of`, `_is_removed_placeholder`, `_looks_like_html`,
  `_try_fetch`, `feed_gallery_images`, `fetch_imx_image`, `page_picture`. Importing it must start nothing (`DB` is opened in `main()`).
- Sharp thumbnails (`sharpen()` in `ui.html`): every wall shows the hosts' small copy first, then asks `/cover?...&s=card` for a sharp one
  when the small one is stretched on this screen. Only for pictures in view, at most two at a time: each is a full-size download.
- `/api/add` opens just the pasted set (it no longer checks the 150 numbers around it).
- Password (`password.html`, `password.json`): this PC (`_on_this_pc()`) gets in freely, other devices need the ticket cookie. Keep that check
  in front of every address in `_answer()`. `password.json`, the library and everything else private must never be committed:
  `.gitignore` lets in only what it names.
- The picture-search helper lives in `looks/`; `looks/python.txt` names the Python it runs with.
- The README explains how the search works: keep it true when the search changes.

## Eight fixes (2026-12-26)
- Pictures take turns (`loadPic()` in `ui.html`, `LINES` = 4): a browser asks Rouge for six things at once at most, and slow picture
  sites used to hold them all while a search waited. A new wall uses `<img data-pic="...">` (or `tileEl`/`picHtml`), never `src` or `loading="lazy"`.
- "You searched" counts what was meant (`countSearch()`): Enter, a click, an opened result, or six seconds of standing still. `top_queries()`
  passes over the half-typed ones older versions saved; nothing is deleted for that.
- `trim_cache()` keeps `cache/` under `CACHE_MAX` (3 GB), oldest use first; pictures and covers of favourites stay.
- A thumbnail standing in for a full-size picture (`small_instead()`) is kept by the browser for a minute, not a day.
- Everything under `/api/` but `status` needs the `X-Rouge` header, and `/img`, `/cover`, `/looks`, `/logos` refuse other websites (`Sec-Fetch-Site`).
