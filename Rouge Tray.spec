# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['viper_status.pyw'],
    pathex=[],
    binaries=[],
    datas=[('icons/rouge.ico', 'icons'), ('icons/rouge_feed.ico', 'icons'), ('icons/rouge_off.ico', 'icons'), ('icons/rouge_nodot.ico', 'icons')],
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
    name='Rouge Tray',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icons/rouge.ico'],
)
