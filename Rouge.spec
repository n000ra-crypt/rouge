# -*- mode: python ; coding: utf-8 -*-
# Builds Rouge from the code: Rouge.exe on Windows (one file), Rouge.app on a Mac, a folder "Rouge" on Linux (packaging/ makes
# the .dmg and the .AppImage of those two).
# logos/ and the intro film stay out on purpose: they aren't ours to hand out. Rouge reads them from its library folder.
import re
import sys

from PyInstaller.utils.hooks import collect_submodules

WINDOWS, MAC = sys.platform == 'win32', sys.platform == 'darwin'
VERSION = re.search(r'^VERSION = "([\d.]+)"', open('viper_app.py', encoding='utf-8').read(), re.M)[1]

not_here = (['tray_mac', 'tray_linux', 'certifi', 'dbus_fast'] if WINDOWS else
            ['tray', 'tkinter', *(['tray_linux', 'dbus_fast'] if MAC else ['tray_mac'])])
# picture search on a Mac and on Linux: its programs run with another Python, so they go along as files (search_setup.py puts them in their place)
looks = [] if WINDOWS else [
    *((f'looks/{name}', 'looks') for name in ('card_check.py', 'deep_store.py', 'faces.py', 'looks_index.py', 'looks_server.py', 'model_reader.py',
                                             'picture_net.py', 'tagger.py', 'requirements.txt')),
    *((name, 'looks/reader_engine') for name in ('viper_app.py', 'name_finder.py', 'search_words.py', 'real_words.txt.gz'))]
a = Analysis(
    ['viper_app.py'],
    datas=[('ui.html', '.'), ('password.html', '.'), ('real_words.txt.gz', '.')]
          + [(f'icons/{name}.ico', 'icons') for name in ('rouge', 'rouge_feed', 'rouge_nodot')] + looks,
    hiddenimports=[] if WINDOWS or MAC else collect_submodules('dbus_fast', lambda name: 'glib' not in name),
    excludes=['numpy', *not_here],         # Pillow can use numpy, Rouge doesn't
)

if WINDOWS:
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
                                                     VSVersionInfo)
    numbers = tuple(int(n) for n in (VERSION + '.0.0.0').split('.')[:4])
    about = {'FileDescription': 'Rouge', 'FileVersion': VERSION, 'ProductName': 'Rouge', 'ProductVersion': VERSION,
             'OriginalFilename': 'Rouge.exe', 'Comments': 'https://github.com/n000ra-crypt/rouge'}
    exe = EXE(
        PYZ(a.pure),
        a.scripts,
        a.binaries,
        a.datas,
        name='Rouge',
        console=False,
        upx=False,
        icon='icons/rouge.ico',
        version=VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
            StringFileInfo([StringTable('040904B0', [StringStruct(k, v) for k, v in about.items()])]),
            VarFileInfo([VarStruct('Translation', [1033, 1200])])]),
    )
else:
    exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name='Rouge', console=not MAC, upx=False,
              target_arch='universal2' if MAC else None)       # one app for both kinds of Mac
    folder = COLLECT(exe, a.binaries, a.datas, name='Rouge', upx=False)
    if MAC:
        app = BUNDLE(folder, name='Rouge.app', icon='icons/rouge_mac.png', bundle_identifier='io.github.n000ra-crypt.rouge', version=VERSION,
                     info_plist={'LSMinimumSystemVersion': '11.0', 'LSApplicationCategoryType': 'public.app-category.photography',
                                 'NSHighResolutionCapable': True})
