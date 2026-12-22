# -*- mode: python ; coding: utf-8 -*-
# Builds Rouge.exe: engine, page and tray icon in one file.
# logos/ and the intro film stay out on purpose: they aren't ours to hand out. Rouge reads them from the folder next to the exe.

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
    version='version.txt',
)
