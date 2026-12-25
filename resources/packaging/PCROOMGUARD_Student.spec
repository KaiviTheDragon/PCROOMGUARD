# -*- mode: python ; coding: utf-8 -*-


import sys
from pathlib import Path

sys.path.insert(0, SPECPATH)
import version_info

ROOT = Path(SPECPATH).resolve().parents[1]

a = Analysis(
    [str(ROOT / 'main_student.py')],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / 'resources' / 'assets' / 'icon.ico'), '.'), (str(ROOT / 'resources' / 'assets' / 'icon_off.ico'), '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['src.admin'],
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
    name='PCROOMGUARD_Student',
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
    uac_admin=True,
    version=version_info.build('PCROOMGUARD_Student'),
    icon=[str(ROOT / 'resources' / 'assets' / 'icon.ico')],
)
