# -*- mode: python ; coding: utf-8 -*-
# Builds Rouge.exe: engine, page and tray icon in one file.
# logos/ and the intro film stay out on purpose: they aren't ours to hand out. Rouge reads them from the folder next to the exe.
import re

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
                                                 VSVersionInfo)

VERSION = re.search(r'^VERSION = "([\d.]+)"', open('viper_app.py', encoding='utf-8').read(), re.M)[1]
numbers = tuple(int(n) for n in (VERSION + '.0.0.0').split('.')[:4])
about = {'FileDescription': 'Rouge', 'FileVersion': VERSION, 'ProductName': 'Rouge', 'ProductVersion': VERSION,
         'OriginalFilename': 'Rouge.exe', 'Comments': 'https://github.com/n000ra-crypt/rouge'}

a = Analysis(
    ['viper_app.py'],
    datas=[('ui.html', '.'), ('password.html', '.'), ('real_words.txt.gz', '.')]
          + [(f'icons/{name}.ico', 'icons') for name in ('rouge', 'rouge_feed', 'rouge_nodot')],
    excludes=['numpy'],         # Pillow can use it, Rouge doesn't
)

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
