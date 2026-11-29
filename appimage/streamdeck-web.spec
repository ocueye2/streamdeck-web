# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for StreamDeck Web (used by build-appimage.sh).

Bundles the Flask app as a single binary. Templates, static files, the
default config.json and the bundled addons ride inside the binary
(sys._MEIPASS at runtime); writable config/addons live in
~/.config/streamdeck-web — see the frozen-mode paths in app.py.
"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "app.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "templates"), "templates"),
        (os.path.join(ROOT, "VERSION"), "."),
        (os.path.join(ROOT, "static"), "static"),
        (os.path.join(ROOT, "config.json"), "."),
        (os.path.join(ROOT, "addons"), "addons"),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="streamdeck-web",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    onefile=True,
)
