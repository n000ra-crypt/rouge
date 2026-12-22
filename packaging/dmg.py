"""The Mac's Rouge.dmg:   dmgbuild -s packaging/dmg.py Rouge Rouge.dmg      (needs dist/Rouge.app; the picture is from make_icons.py)"""
files = ["dist/Rouge.app"]
symlinks = {"Applications": "/Applications"}
background = "icons/dmg.png"                # with dmg@2x.png beside it for sharp screens
window_rect = ((200, 200), (660, 440))
icon_size, text_size = 104, 13
icon_locations = {"Rouge.app": (190, 185), "Applications": (470, 185)}
format = "ULFO"
