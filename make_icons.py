r"""Draws Rouge's icons into icons\ (run again after changing a colour or the font).

    python make_icons.py            -> icons\rouge.ico (+ tray state icons) and rouge_512.png

The mark: a bone "R" in Clash Display Semibold with the lipstick-red dot from the
wordmark, on the warm black of the After Dark pages. The tray versions only change
the dot (and dim the R when the app is off), so the icon still says "Rouge".
"""

import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "icons")
FONT_NAMES = ["ClashDisplay-Semibold.otf"]
FONT_DIRS = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]

BLACK = (12, 9, 8)          # #0c0908  page background
BONE = (242, 233, 223)      # #f2e9df  text
RED = (224, 33, 63)         # #e0213f  lipstick red (bright)
AMBER = (226, 160, 40)      # feed not answering
DIM = (118, 106, 98)        # app off

# name -> (letter colour, dot colour or None)
VARIANTS = {
    "rouge": (BONE, RED),               # running fine (also the exe + page icon)
    "rouge_feed": (BONE, AMBER),        # running, thread feed not answering
    "rouge_nodot": (BONE, None),        # the other half of the blink while it starts or closes
    "rouge_off": (DIM, None),           # not running
}
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
M = 1024                                # master size; every size is drawn from it


def font_path():
    for d in FONT_DIRS:
        for n in FONT_NAMES:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    raise SystemExit("Clash Display Semibold isn't installed on this PC")


def master(letter_col, dot_col, small):
    """One 1024px drawing. `small` = sizes up to 24px: bigger letter, tighter corners."""
    im = Image.new("RGBA", (M, M), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    radius = 0.16 * M if small else 0.22 * M
    d.rounded_rectangle((0, 0, M - 1, M - 1), radius=radius, fill=BLACK + (255,))

    cap = (0.66 if small else 0.56) * M                 # height of the R
    f = ImageFont.truetype(font_path(), 100)
    l, t, r, b = f.getbbox("R")
    f = ImageFont.truetype(font_path(), round(100 * cap / (b - t)))
    l, t, r, b = f.getbbox("R")
    dot = (0.17 if small else 0.15) * M
    gap = (0.03 if small else 0.035) * M
    total = (r - l) + gap + dot
    x0 = (M - total) / 2 - l
    y0 = (M - (b - t)) / 2 - t
    d.text((x0, y0), "R", font=f, fill=letter_col + (255,))
    if dot_col:
        dx = x0 + r + gap
        dy = y0 + b - dot                                # sits on the baseline, like the wordmark
        d.ellipse((dx, dy, dx + dot, dy + dot), fill=dot_col + (255,))
    return im


def build():
    os.makedirs(OUT, exist_ok=True)
    for name, (lc, dc) in VARIANTS.items():
        big, small = master(lc, dc, False), master(lc, dc, True)
        frames = [(small if s <= 24 else big).resize((s, s), Image.LANCZOS) for s in SIZES]
        frames[-1].save(os.path.join(OUT, name + ".ico"), format="ICO",
                        sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
        if name == "rouge":
            big.resize((512, 512), Image.LANCZOS).save(os.path.join(OUT, "rouge_512.png"))
    print("icons written to", OUT)


if __name__ == "__main__":
    build()
