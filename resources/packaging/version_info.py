"""Сведения о версии внутри exe. По ним программа администратора узнаёт номер
версии и вид программы при обновлении учеников (src/admin/exe_info.py)."""

import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
    VarStruct, VSVersionInfo,
)

CONFIG = Path(__file__).resolve().parents[2] / "src" / "common" / "config.py"


def app_version():
    text = CONFIG.read_text(encoding="utf-8")
    return re.search(r'^APP_VERSION = "([\d.]+)"', text, re.MULTILINE).group(1)


def build(name):
    """name - имя exe без расширения."""
    version = app_version()
    numbers = tuple(([int(n) for n in version.split(".")] + [0] * 4)[:4])
    strings = {"ProductName": "PCROOMGUARD", "FileDescription": name,
               "InternalName": name, "OriginalFilename": name + ".exe",
               "FileVersion": version, "ProductVersion": version}
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[StringFileInfo([StringTable("040904B0", [
                  StringStruct(key, value)
                  for key, value in strings.items()])]),
              VarFileInfo([VarStruct("Translation", [0x0409, 0x04B0])])])
