r"""Draws Rouge's icons into icons\ (run again after changing a colour or the font).

    python make_icons.py            -> icons\rouge.ico (+ tray state icons), rouge_512.png, the installer's two pictures,
                                       and the Mac's icon and disk window

The mark: a bone "R" in Clash Display Semibold with the lipstick-red dot from the
wordmark, on the warm black of the After Dark pages. The tray versions only change
the dot, so the icon still says "Rouge".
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

# name -> (letter colour, dot colour or None)
VARIANTS = {
    "rouge": (BONE, RED),               # running fine (also the exe + page icon)
    "rouge_feed": (BONE, AMBER),        # running, thread feed not answering
    "rouge_nodot": (BONE, None),        # the other half of the blink while it starts or closes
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


def wordmark(size):
    """"Rouge" with its red dot, cut to its edges."""
    f = ImageFont.truetype(font_path(), size)
    l, t, r, b = f.getbbox("Rouge")
    base, dot = f.getbbox("R")[3] - t, round(size * 0.17)
    im = Image.new("RGBA", (r - l + round(size * 0.05) + dot, b - t), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.text((-l, -t), "Rouge", font=f, fill=BONE + (255,))
    d.ellipse((im.width - dot, base - dot, im.width - 1, base - 1), fill=RED + (255,))
    return im


def for_mac():
    """The app's icon, with the empty edge every Mac icon has, and the window the .dmg opens (packaging/dmg.py places the icons)."""
    icon = Image.new("RGBA", (M, M), (0, 0, 0, 0))
    icon.alpha_composite(master(BONE, RED, False).resize((824, 824), Image.LANCZOS), (100, 100))
    icon.save(os.path.join(OUT, "rouge_mac.png"))
    for scale, name in ((2, "dmg@2x.png"), (1, "dmg.png")):
        im = Image.new("RGB", (660 * scale, 440 * scale), BLACK)
        d = ImageDraw.Draw(im)

        def text(x, y, words, size, colour, anchor="lm"):
            d.text((x * scale, y * scale), words, font=ImageFont.truetype(font_path(), size * scale), fill=colour, anchor=anchor)
        word = wordmark(44 * scale)
        im.paste(word, (40 * scale, 34 * scale), word)
        d.rectangle((0, 110 * scale, 660 * scale, 290 * scale), fill=RED)      # the names under the icons: readable on it in black and in white
        d.line([(300 * scale, 190 * scale), (360 * scale, 190 * scale)], fill=BONE, width=3 * scale)
        d.line([(346 * scale, 176 * scale), (360 * scale, 190 * scale), (346 * scale, 204 * scale)], fill=BONE, width=3 * scale, joint="curve")
        text(40, 326, "Drag Rouge onto Applications, then open it there.", 17, BONE)
        text(40, 362, "The first time, your Mac blocks it: Rouge isn't registered with Apple. To allow it, open", 13, (179, 165, 153))
        text(40, 384, "System Settings, choose Privacy & Security, scroll down and click Open Anyway.", 13, (179, 165, 153))
        im.save(os.path.join(OUT, name))


def build():
    os.makedirs(OUT, exist_ok=True)
    for_mac()
    for name, (lc, dc) in VARIANTS.items():
        big, small = master(lc, dc, False), master(lc, dc, True)
        frames = [(small if s <= 24 else big).resize((s, s), Image.LANCZOS) for s in SIZES]
        frames[-1].save(os.path.join(OUT, name + ".ico"), format="ICO",
                        sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
        if name == "rouge":
            big.resize((512, 512), Image.LANCZOS).save(os.path.join(OUT, "rouge_512.png"))
    word = wordmark(300).rotate(90, expand=True)             # the installer's first and last page: "Rouge." going up the side
    side = Image.new("RGBA", (534, 1022), BLACK + (255,))
    word = word.resize((round(word.width * 880 / word.height), 880), Image.LANCZOS)
    side.alpha_composite(word, ((534 - word.width) // 2, 71))
    side.save(os.path.join(OUT, "setup_side.png"))
    master(BONE, RED, False).resize((320, 320), Image.LANCZOS).save(os.path.join(OUT, "setup_small.png"))
    print("icons written to", OUT)


if __name__ == "__main__":
    build()
