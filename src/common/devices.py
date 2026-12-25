
import json
import struct
import ctypes
from ctypes import wintypes

from src.common import logs
from src.common import state
from src.common.config import DRIVE_CDROM, DRIVE_FIXED, DRIVE_REMOVABLE, ERROR_NOT_READY, EXTERNAL_BUSES, IOCTL_STORAGE_QUERY_PROPERTY, KIND_CD, KIND_DISK, KIND_NET, KIND_PHONE, PROTECTED_LETTERS, SYSTEM_DRIVE
from src.common.winapi import INVALID_HANDLE, K32


def read_volume(root_path):
    """(номер тома или "", метка); None - нет носителя."""
    label = ctypes.create_unicode_buffer(261)
    serial = wintypes.DWORD()
    ok = K32.GetVolumeInformationW(
        root_path, label, 261, ctypes.byref(serial), None, None, None, 0
    )
    if ok:
        v = serial.value
        return f"{v >> 16:04X}-{v & 0xFFFF:04X}", label.value
    if ctypes.get_last_error() == ERROR_NOT_READY:
        return None                         # пустой кардридер или привод
    return "", ""                           # не отформатирован / не читается


def init_drive_errors():
    """Без системных окон "Вставьте диск"."""
    if K32 is not None:
        K32.SetErrorMode(1)


def _descriptor_text(raw, field):
    offset = struct.unpack_from("<I", raw, field)[0]
    if not offset or offset >= len(raw):
        return ""
    end = raw.find(b"\0", offset)
    if end < 0:
        end = len(raw)
    return raw[offset:end].decode("ascii", "replace").strip()


def query_device(letter):
    """(внешняя шина, серийный ID) - None, если не узнать."""
    handle = K32.CreateFileW("\\\\.\\" + letter, 0, 3, None, 3, 0, None)
    if handle in (None, INVALID_HANDLE):
        return None, None
    try:
        query = ctypes.create_string_buffer(12)   # StorageDeviceProperty,
        out = ctypes.create_string_buffer(1024)   # PropertyStandardQuery
        returned = wintypes.DWORD()
        if not K32.DeviceIoControl(handle, IOCTL_STORAGE_QUERY_PROPERTY,
                                   query, 12, out, 1024,
                                   ctypes.byref(returned), None):
            return None, None
        raw = out.raw[:returned.value]
    finally:
        K32.CloseHandle(handle)
    if len(raw) < 32:
        return None, None

    external = struct.unpack_from("<I", raw, 28)[0] in EXTERNAL_BUSES
    serial = _descriptor_text(raw, 24)
    # Нет настоящего серийного номера
    if len(serial) < 4 or len(set(serial)) < 3:
        return external, None
    vendor = _descriptor_text(raw, 12)
    product = _descriptor_text(raw, 16)
    return external, f"{vendor}|{product}|{serial}"


def make_key(letter, hwid, volume, kind):
    if hwid:
        if kind == KIND_CD:                 # у каждого диска свой номер тома
            return f"HW:{hwid}"
        return f"HW:{hwid}/{volume or '-'}"
    if volume:
        return f"VOL:{volume}"
    return f"NOID-{letter}"


def is_noid(key):
    return key.startswith("NOID-")


_fixed_cache = {}     # буква -> (ключ, метка, внутренний): не меняется
_device_cache = {}    # буква -> (внешняя шина, аппаратный ID)
_last_mask = None


def scan_drives():
    """{ключ: (буква, метка, внутренний, вид)}"""
    global _last_mask
    found = {}
    if K32 is None:
        return found

    mask = K32.GetLogicalDrives()
    if mask != _last_mask:                  # набор букв изменился
        _fixed_cache.clear()
        _device_cache.clear()
        _last_mask = mask

    for i in range(2, 26):                  # A: и B: (дискеты) не трогаем
        if not (mask >> i) & 1:
            continue
        letter = chr(65 + i) + ":"
        path = letter + "\\"
        drive_type = K32.GetDriveTypeW(path)
        if drive_type not in (DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_CDROM):
            continue
        kind = KIND_CD if drive_type == DRIVE_CDROM else KIND_DISK

        if letter in _fixed_cache:
            key, label, internal = _fixed_cache[letter]
            found[key] = (letter, label, internal, kind)
            continue

        if letter not in _device_cache:
            info = query_device(letter)
            if info != (None, None):        # неудачу не кэшируем
                _device_cache[letter] = info
        external, hwid = _device_cache.get(letter, (None, None))
        internal = drive_type != DRIVE_REMOVABLE and not external
        if kind == KIND_CD and internal:
            continue

        volume = read_volume(path)
        if volume is None:
            continue
        key = make_key(letter, hwid, volume[0], kind)
        if drive_type == DRIVE_FIXED:
            _fixed_cache[letter] = (key, volume[1], internal)
        found[key] = (letter, volume[1], internal, kind)
    return found


SETUPAPI = CFGMGR32 = None
DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x02, 0x10
SPDRP_DEVICEDESC, SPDRP_FRIENDLYNAME = 0x00, 0x0C

if K32 is not None:
    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class SP_DEVINFO_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", GUID),
                    ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_size_t)]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD),
                    ("InterfaceClassGuid", GUID),
                    ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_size_t)]

    GUID_DEVINTERFACE_WPD = GUID(
        0x6AC27878, 0xA6FA, 0x4155,
        (ctypes.c_ubyte * 8)(0xBA, 0x85, 0xF9, 0x8F, 0x49, 0x1D, 0x4F, 0x33))
    GUID_DEVCLASS_NET = GUID(
        0x4D36E972, 0xE325, 0x11CE,
        (ctypes.c_ubyte * 8)(0xBF, 0xC1, 0x08, 0x00, 0x2B, 0xE1, 0x03, 0x18))
    _STORAGE_TAIL = (0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E, 0xFB, 0x8B)
    GUID_DEVINTERFACE_DISK = GUID(0x53F56307, 0xB6BF, 0x11D0,
                                  (ctypes.c_ubyte * 8)(*_STORAGE_TAIL))
    GUID_DEVINTERFACE_CDROM = GUID(0x53F56308, 0xB6BF, 0x11D0,
                                   (ctypes.c_ubyte * 8)(*_STORAGE_TAIL))


def _setup_device_api():
    global SETUPAPI, CFGMGR32
    if SETUPAPI is not None:
        return
    s = ctypes.WinDLL("setupapi", use_last_error=True)
    c = ctypes.WinDLL("cfgmgr32")
    s.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR,
                                       wintypes.HWND, wintypes.DWORD]
    s.SetupDiGetClassDevsW.restype = wintypes.HANDLE
    s.SetupDiEnumDeviceInfo.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                        ctypes.POINTER(SP_DEVINFO_DATA)]
    s.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    s.SetupDiGetDeviceRegistryPropertyW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    s.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
    s.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
    s.SetupDiEnumDeviceInterfaces.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(SP_DEVINFO_DATA), ctypes.POINTER(GUID),
        wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    s.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
    s.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(SP_DEVINFO_DATA)]
    s.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
    c.CM_Request_Device_EjectW.argtypes = [
        wintypes.DWORD, ctypes.POINTER(ctypes.c_int), wintypes.LPWSTR,
        wintypes.ULONG, wintypes.ULONG]
    c.CM_Request_Device_EjectW.restype = wintypes.DWORD
    c.CM_Get_Parent.argtypes = [ctypes.POINTER(wintypes.DWORD),
                                wintypes.DWORD, wintypes.ULONG]
    c.CM_Get_Parent.restype = wintypes.DWORD
    c.CM_Get_Device_IDW.argtypes = [wintypes.DWORD, wintypes.LPWSTR,
                                    wintypes.ULONG, wintypes.ULONG]
    c.CM_Get_Device_IDW.restype = wintypes.DWORD
    SETUPAPI, CFGMGR32 = s, c


def _device_id(devinst):
    buf = ctypes.create_unicode_buffer(512)
    if CFGMGR32.CM_Get_Device_IDW(devinst, buf, 512, 0) != 0:
        return ""
    return buf.value


def _device_name(devs, info, default):
    buf = ctypes.create_unicode_buffer(256)
    for prop in (SPDRP_FRIENDLYNAME, SPDRP_DEVICEDESC):
        if SETUPAPI.SetupDiGetDeviceRegistryPropertyW(
                devs, ctypes.byref(info), prop, None, buf,
                ctypes.sizeof(buf), None) and buf.value:
            return buf.value
    return default


def _scan_usb_class(guid, flags, prefix, kind, default_name):
    found = {}
    if K32 is None:
        return found
    _setup_device_api()
    devs = SETUPAPI.SetupDiGetClassDevsW(ctypes.byref(guid), None, None,
                                         flags)
    if devs in (None, INVALID_HANDLE):
        return found
    try:
        index = 0
        while True:
            info = SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not SETUPAPI.SetupDiEnumDeviceInfo(devs, index,
                                                  ctypes.byref(info)):
                break
            index += 1
            dev_id = _device_id(info.DevInst)
            if not dev_id.upper().startswith("USB\\"):
                continue
            # ID составного устройства зависит от порта - берём родителя
            if "&MI_" in dev_id.upper():
                parent = wintypes.DWORD()
                if CFGMGR32.CM_Get_Parent(ctypes.byref(parent),
                                          info.DevInst, 0) == 0:
                    dev_id = _device_id(parent.value) or dev_id
            found[prefix + dev_id] = ("", _device_name(devs, info,
                                                       default_name),
                                      False, kind)
    finally:
        SETUPAPI.SetupDiDestroyDeviceInfoList(devs)
    return found


def scan_phones():
    """Телефоны и камеры по USB (MTP/PTP)."""
    return _scan_usb_class(GUID_DEVINTERFACE_WPD,
                           DIGCF_PRESENT | DIGCF_DEVICEINTERFACE, "DEV:",
                           KIND_PHONE, "Телефон / камера")


def scan_network():
    """USB-модемы и сетевые USB-адаптеры."""
    return _scan_usb_class(GUID_DEVCLASS_NET, DIGCF_PRESENT, "NET:",
                           KIND_NET, "Сетевое USB-устройство")


def scan_devices():
    found = scan_drives()
    for scan in (scan_phones, scan_network):
        try:
            found.update(scan())
        except Exception:
            logs.log_error(scan.__name__)
    return found


def is_legacy_key(key):
    """Ключ версии 0.7 и раньше - только номер тома."""
    return not key.startswith(("HW:", "VOL:", "DEV:", "NET:", "NOID-"))


def _stored_allowed():
    try:
        data = json.loads(state.S.get("allowed_drives", "{}"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def get_allowed():
    """{ключ: 'E: Метка'}"""
    return {k: v for k, v in _stored_allowed().items()
            if not is_legacy_key(k)}


def legacy_allowed_count():
    return sum(1 for k in _stored_allowed() if is_legacy_key(k))


def key_info(key):
    if key.startswith("HW:"):
        return "серийный № " + key[3:].split("/")[0].split("|")[-1]
    if key.startswith("VOL:"):
        return f"том {key[4:]}, без серийного номера (защита слабее)"
    if key.startswith(("DEV:", "NET:")):
        return key[4:]
    return key


def set_allowed(drives):
    state.S.set("allowed_drives", json.dumps(drives, ensure_ascii=False))


def is_protected(letter, internal):
    """Встроенные диски разрешены всегда."""
    return letter == SYSTEM_DRIVE or (internal and letter in PROTECTED_LETTERS)


def can_trust(key, internal):
    """Нечитаемый внешний том доверенным не бывает."""
    return internal or not is_noid(key)


# Разрешённые до перезапуска программы
session_allowed = set()


def find_unknown_drives():
    allowed = set(get_allowed()) | session_allowed
    return {k: v for k, v in scan_devices().items()
            if not is_protected(v[0], v[2])
            and not (k in allowed and can_trust(k, v[2]))}


def drive_title(letter, label):
    return f"{letter} {label}".strip()
