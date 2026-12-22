# -*- mode: python ; coding: utf-8 -*-




a = Analysis(
    ['viper_app.py'],
    pathex=[],
    binaries=[],
    datas=[('ui.html', '.'), ('password.html', '.'), ('real_words.txt.gz', '.'), ('logos', 'logos'), ('icons/rouge.ico', 'icons')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Rouge Engine',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icons/rouge.ico'],
)
