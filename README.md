# Rouge

A personal, local web app: a fast search and a good-looking picture viewer on top of a forum's public thread feed.
It runs on your own computer (Windows, Mac or Linux) and opens in the browser. Adults only.

![The home page](screenshots/home.jpg)

This repository holds the code only: no library, no studio logo files, no intro film. The pictures, names and logos in the
screenshots belong to their owners and are only there to show the app.

## Install

Click the file for your computer to download it:

| Your computer | Download | How to install it |
| --- | --- | --- |
| Windows with an NVIDIA graphics card (picture search included) | [**Rouge-Deluxe.exe**](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.exe) | [Windows steps](#windows) |
| Windows without an NVIDIA card, or if you don't want precise picture search | [**Rouge.exe**](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge.exe) | [Windows steps](#windows) |
| Any Mac (picture search needs Apple's own chip) | [**Rouge-Deluxe.dmg**](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.dmg) | [Mac steps](#mac) |
| Linux, any graphics card (picture search needs NVIDIA) | [**Rouge-Deluxe.AppImage**](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.AppImage) | [Linux steps](#linux) |

These links always give you the [newest version](https://github.com/n000ra-crypt/rouge/releases/latest). Once Rouge runs, its page
opens in your browser. The library starts empty and fills up by itself, newest sets first.

### Windows

- **[Rouge-Deluxe.exe](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.exe)**: Rouge with picture search, as an installer. Picture search runs entirely on your own PC, so Setup fetches
  its models once, a download about the size of a PC game (7.5 GB; have 14 GB free, library included). You can finish that part
  later. It needs an NVIDIA graphics card with an up-to-date [NVIDIA driver](https://www.nvidia.com/en-us/drivers/).
- **[Rouge.exe](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge.exe)**: just the program, without picture search. Put it in a folder of its own and double-click it.

Rouge's icon appears by the clock: click it to open [Rouge's page](http://localhost:8642) again or to close Rouge. The library is kept in Rouge's folder. For
picture search, choose "Read new pictures" in the Start menu once Rouge has found some sets, and again now and then.
Neither file is signed, so Windows may warn about them.

### Mac

**[Rouge-Deluxe.dmg](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.dmg)**, for every Mac with macOS 11 or newer, Apple and Intel
([which macOS do I have?](https://support.apple.com/en-us/109033)). Open it, drag Rouge onto Applications and open it there.

Rouge isn't registered with Apple, so the first time your Mac says it can't be opened. Close that message, open System Settings,
choose Privacy & Security, scroll down to the line about Rouge and click "Open Anyway" ([Apple's own explanation](https://support.apple.com/en-us/102445)). Each new version needs this once.

Rouge's icon appears in the menu bar at the top and in the Dock. Click the one in the menu bar to open
[Rouge's page](http://localhost:8642) again or to close Rouge. The library is kept in `Library/Application Support/Rouge` in your home folder.

On a Mac with Apple's own chip (M1 or newer, [is mine one?](https://support.apple.com/en-us/116943)) and macOS 14 or newer you can add picture search: at the bottom of the home page, under
"Search by look", click "Set it up". Rouge fetches it once (about 5 GB; have 12 GB free) and shows how far it is. Then click
"Read new pictures" there, and again now and then. It all runs on your own Mac.

### Linux

**[Rouge-Deluxe.AppImage](https://github.com/n000ra-crypt/rouge/releases/latest/download/Rouge-Deluxe.AppImage)**, for 64-bit Intel and AMD PCs with Ubuntu 22.04, Debian 12 or anything newer. Right-click it, open Properties,
allow it to run as a program, then double-click it ([more about AppImage files](https://docs.appimage.org/introduction/quickstart.html)).

Rouge's icon appears in the panel: click it to open [Rouge's page](http://localhost:8642) again or to close Rouge. On desktops without a place for such icons, "Close Rouge" is at the bottom of the home page
instead. The library is kept in `.local/share/Rouge` in your home folder.

With an NVIDIA graphics card and [its driver](https://www.nvidia.com/en-us/drivers/) you can add picture search: at the bottom of the home page, under "Search by look", click "Set it up".
Rouge fetches it once (about 8 GB; have 20 GB free) and shows how far it is. Then click "Read new pictures" there, and again now and then.
It all runs on your own PC.

### New versions

Once a day Rouge asks GitHub for the number of the newest version. When there is a newer one, the page and the icon's menu say so,
with a link; nothing is installed by itself. To update, close Rouge, [download the new file](#install),
then run the new installer over the old one, or replace `Rouge.exe`, the app or the AppImage: the library stays.

### From the code

With [Python 3.14](https://www.python.org/downloads/), on any of the three:

    pip install -r requirements.txt
    python viper_app.py

`Rebuild.bat` makes `Rouge.exe`, and `Rouge.iss` makes the installer ([Inno Setup](https://jrsoftware.org/isinfo.php) 6).
`packaging/mac.sh` and `packaging/linux.sh` make the other two; GitHub runs them, and `packaging/check_build.py` starts every
build once to see that it works. `--background` starts Rouge without opening the page.

### On a phone

The computer Rouge runs on opens it straight away. Other devices on the same network need a password: click Rouge's icon, choose
"Password for other devices" (or open <http://localhost:8642/password> on that computer), then open
`http://<the computer's address>:8642` on the phone. Until a password is chosen, only that computer gets in. Forgotten it? Just choose a new one.

Rouge speaks plain http, so keep it on your own network and don't open its port to the internet.

## What it does

- Search by name, studio or title, with typing mistakes put right and "without ..." understood.
- Search by look ("red dress") and by face expression, when the optional picture search is set up (see [looks](looks/README.md)).
- Home page with trending sets, the week's most wanted, newest sets, studios and names.
- Full-size viewer, history, favourite sets and favourite pictures (with a weekly saved copy, and a button to restore it).
- Works on a phone.

![Most wanted, the names seen most in the last 7 days](screenshots/most-wanted.jpg)

![Trending now: the sets opened most this week, this month or ever](screenshots/trending.jpg)

![The newest sets of each studio](screenshots/studios.jpg)

## How the search works

One box takes everything: a name, a studio, a title, or what you want to see. It all runs on your own computer; what you type is
never sent anywhere.

![Searching for "red dress"](screenshots/search-red-dress.jpg)

**1. Understanding the words.** Typing mistakes are put right by finding the closest name, studio or common title word, at
most one or two letters away. A list of 58,000 real words keeps correct words from being "corrected". Words after "without"
are set aside for step 5. If you typed just a name, you get that person's sets and the picture steps are skipped.

**2. Titles.** Every set's title, studio, name and post text is in a full-text index (SQLite FTS5). A match in the title,
studio or name counts for more than one in the post text.

![Searching for a name: that person's photo sets](screenshots/search-photo-sets.jpg)

**3. Pictures.** This is the optional part in [looks](looks/README.md). The preview pictures are read once, beforehand, and only
the results are kept:

- *A fingerprint of the whole picture* (SigLIP 2). Your words get a fingerprint from the same model, so the two can be
  compared directly. That is how "red dress" finds red dresses that no title mentions.
- *Tags* (WD EVA02 tagger): about 8,100 words for clothes, colours, hair, poses and places. They catch small things a
  whole-picture fingerprint misses, like sunglasses. Rare tags count for more than common ones.
- *Faces* (MediaPipe and HSEmotion): smiling, eyes closed, looking at the camera and so on. Faces are never used to work out
  who someone is; names only come from titles.

Pictures with the right tags come first, then those that match by fingerprint. "Loose", "Normal" and "Strict" set how sure
the match must be.

![Searching for "sunglasses"](screenshots/search-sunglasses.jpg)

**4. One list.** Titles and pictures each give a ranked list. A set's place in the final list comes from its place in both
(1 / (60 + place), added up), so sets found both ways rise to the top. The "Single pictures" tab uses the picture matches
alone, at most 6 per set, so that one set can't fill the page.

**5. "Without ...".** Pictures that show the unwanted thing are taken out, and so are sets with that word in the title. A set
stays if another of its pictures still fits.

**A name and a look together**, like "&lt;name&gt; red dress", puts that person's matching sets first, then their other sets,
then everyone else's. Every picture in that person's sets is read in the background, not just the previews, so more matches
appear as it goes.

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
| `ui.html`, `password.html` | The whole page, and the one that asks other devices for the password |
| `tray.py`, `tray_mac.py`, `tray_linux.py` | The icon by the clock on each system; `tray_state.py` is what they share |
| `packaging/` | Makes and checks the Mac and Linux files |
| `search_setup.py` | Sets up picture search and reads new pictures, with a progress bar |
| `make_icons.py`, `icons/` | The icons, and what draws them |
| `looks/` | The optional picture search |
| `Restore favourites.py`, `Restore removed sets.py` | Bring back saved favourites without the page (it has a Restore button), or sets that were taken out |

`real_words.txt.gz` was taken from the vocabulary of `google/siglip2-large-patch16-384` (Apache 2.0).

`AGENTS.md` lists what must keep working when the code is changed.
