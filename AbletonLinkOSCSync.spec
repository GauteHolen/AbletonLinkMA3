# -*- mode: python ; coding: utf-8 -*-
import os
import sys


a = Analysis(
    ["src/app.py"],
    pathex=["src"],
    binaries=[],
    datas=[("src/help.txt", ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True,
    name="AbletonLinkOSCSync", debug=False, bootloader_ignore_signals=False,
    strip=False, upx=True, console=False,
    codesign_identity=os.environ.get("MACOS_CODESIGN_IDENTITY"),
)
coll = COLLECT(
    exe, a.binaries, a.datas, strip=False, upx=True, name="AbletonLinkOSCSync",
)
if sys.platform == "darwin":
    app = BUNDLE(
        coll, name="AbletonLinkOSCSync.app", icon="assets/logo.png",
        bundle_identifier="org.abletonlinkoscsync.app",
    )
