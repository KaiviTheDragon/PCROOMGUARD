"""Версия и вид программы, записанные в exe при сборке
(resources/packaging/version_info.py)."""

import ctypes
import re
from collections import namedtuple
from ctypes import wintypes

from src.common.config import APP_NAME, EXE_NAMES

ExeInfo = namedtuple("ExeInfo", "version role")

_api = ctypes.WinDLL("version", use_last_error=True)
_api.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR,
                                         ctypes.POINTER(wintypes.DWORD)]
_api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
_api.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                     wintypes.DWORD, ctypes.c_void_p]
_api.GetFileVersionInfoW.restype = wintypes.BOOL
_api.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                ctypes.POINTER(ctypes.c_void_p),
                                ctypes.POINTER(wintypes.UINT)]
_api.VerQueryValueW.restype = wintypes.BOOL


def _strings(path):
    """Функция имя -> значение из сведений о версии файла или None."""
    size = _api.GetFileVersionInfoSizeW(path, None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not _api.GetFileVersionInfoW(path, 0, size, data):
        return None

    def get(name):
        value, length = ctypes.c_void_p(), wintypes.UINT()
        found = _api.VerQueryValueW(
            data, "\\StringFileInfo\\040904B0\\" + name,
            ctypes.byref(value), ctypes.byref(length))
        if not found or not length.value:
            return ""
        return ctypes.wstring_at(value.value, length.value).rstrip("\0")
    return get


def read(path):
    """ExeInfo или None: не наша программа или сборка до 3.4.0."""
    get = _strings(str(path))
    if get is None or get("ProductName") != APP_NAME:
        return None
    version, name = get("ProductVersion"), get("InternalName") + ".exe"
    role = next((r for r, exe in EXE_NAMES.items() if exe == name), None)
    if role is None or not re.fullmatch(r"\d+(\.\d+)*", version):
        return None
    return ExeInfo(version, role)
