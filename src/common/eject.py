"""Безопасное извлечение накопителя."""

import struct
import threading
import ctypes
from ctypes import wintypes

from src.common import devices
from src.common import logs
from src.common.config import FILE_DEVICE_CD_ROM, IOCTL_STORAGE_GET_DEVICE_NUMBER, SYSTEM_DRIVE
from src.common.winapi import INVALID_HANDLE, K32


def device_number(path):
    """(тип, номер) устройства, на котором лежит том или диск."""
    handle = K32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if handle in (None, INVALID_HANDLE):
        return None
    try:
        out = ctypes.create_string_buffer(12)
        returned = wintypes.DWORD()
        if not K32.DeviceIoControl(handle, IOCTL_STORAGE_GET_DEVICE_NUMBER,
                                   None, 0, out, 12,
                                   ctypes.byref(returned), None):
            return None
        return struct.unpack_from("<II", out.raw, 0)
    finally:
        K32.CloseHandle(handle)


def find_devinst(letter):
    """Узел диспетчера устройств для диска с этой буквой."""
    number = device_number("\\\\.\\" + letter)
    if number is None:
        return None
    guid = (devices.GUID_DEVINTERFACE_CDROM if number[0] == FILE_DEVICE_CD_ROM
            else devices.GUID_DEVINTERFACE_DISK)
    devs = devices.SETUPAPI.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None,
        devices.DIGCF_PRESENT | devices.DIGCF_DEVICEINTERFACE)
    if devs in (None, INVALID_HANDLE):
        return None
    # cbSize: 8 в 64-битном Python, 6 в 32-битном
    detail_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    try:
        index = 0
        while True:
            iface = devices.SP_DEVICE_INTERFACE_DATA()
            iface.cbSize = ctypes.sizeof(devices.SP_DEVICE_INTERFACE_DATA)
            if not devices.SETUPAPI.SetupDiEnumDeviceInterfaces(
                    devs, None, ctypes.byref(guid), index,
                    ctypes.byref(iface)):
                return None
            index += 1
            detail = ctypes.create_string_buffer(2048)
            struct.pack_into("<I", detail, 0, detail_size)
            info = devices.SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(devices.SP_DEVINFO_DATA)
            if not devices.SETUPAPI.SetupDiGetDeviceInterfaceDetailW(
                    devs, ctypes.byref(iface), detail, 2048, None,
                    ctypes.byref(info)):
                continue
            path = ctypes.wstring_at(ctypes.addressof(detail) + 4)
            if device_number(path) == number:
                return info.DevInst
    finally:
        devices.SETUPAPI.SetupDiDestroyDeviceInfoList(devs)


def eject_drive(letter):
    """Безопасное извлечение."""
    if K32 is None or letter == SYSTEM_DRIVE:
        return False
    devices._setup_device_api()
    devinst = find_devinst(letter)
    if devinst is None:
        return False
    # Извлекаем USB-устройство целиком
    parent = wintypes.DWORD()
    if devices.CFGMGR32.CM_Get_Parent(ctypes.byref(parent), devinst, 0) == 0:
        devinst = parent.value
    veto = ctypes.c_int(0)
    name = ctypes.create_unicode_buffer(260)
    result = devices.CFGMGR32.CM_Request_Device_EjectW(
        devinst, ctypes.byref(veto), name, 260, 0)
    return result == 0 and veto.value == 0


_ejecting = set()           # буквы, которые сейчас извлекаются


def eject_in_background(letter):
    if letter in _ejecting:
        return
    _ejecting.add(letter)

    def run():
        try:
            eject_drive(letter)
        except Exception:
            logs.log_error("eject")
        finally:
            _ejecting.discard(letter)
    threading.Thread(target=run, daemon=True).start()
