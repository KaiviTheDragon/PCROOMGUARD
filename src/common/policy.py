"""Реакция на устройства и ограничения Windows."""

import ctypes
import os
import re
import subprocess
import uuid
from ctypes import wintypes

try:
    import winreg
except ImportError:
    winreg = None

from src.common import guard
from src.common import logs
from src.common import security
from src.common import sites
from src.common import state
from src.common.config import BLOCKED_PROGRAMS, DESKTOP_RESTRICTIONS, DRIVE_POLICIES, EXPLORER_POLICIES, POLICY_PATH, POLICY_VALUES, PROGRAM_PRESETS, PROTECTED_PROGRAMS, REACTIONS, RECYCLE_RESTRICTION, RESTRICTIONS, SAFER_PATH
from src.common.winapi import K32, SHELL32, USER32


def policy_is_set():
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_PATH, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return all(winreg.QueryValueEx(key, v)[0] == 1
                       for v in POLICY_VALUES)
    except OSError:
        return False


def set_policy(on):
    if winreg is None:
        raise RuntimeError("Политики доступны только в Windows.")
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    if on:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, POLICY_PATH, 0,
                                access) as key:
            for value in POLICY_VALUES:
                winreg.SetValueEx(key, value, 0, winreg.REG_DWORD, 1)
        return
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_PATH, 0,
                            access) as key:
            for value in POLICY_VALUES:
                try:
                    winreg.DeleteValue(key, value)
                except FileNotFoundError:
                    pass
        winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, POLICY_PATH,
                           winreg.KEY_WOW64_64KEY)
    except OSError:
        pass


def reaction():
    """В тестовом режиме - только экран."""
    chosen = state.S.get("reaction", "screen")
    if chosen not in REACTIONS or state.S.get("mode", "test") != "protection":
        return "screen"
    if chosen == "policy" and not security.IS_ADMIN:
        return "screen"
    return chosen


def desired_policy():
    return guard.usb_guard_active() and reaction() == "policy"


def sync_policy():
    if winreg is None or not security.IS_ADMIN:
        return
    want = desired_policy()
    try:
        if want and not policy_is_set():
            set_policy(True)
            state.S.set("policy_applied", "1")
        elif not want and state.S.get("policy_applied", "0") == "1":
            set_policy(False)      # снимаем только то, что поставили сами
            state.S.set("policy_applied", "0")
    except OSError:
        pass
    sync_restrictions()


def desktop_folders():
    folders = []
    if SHELL32 is None:
        return folders
    SHELL32.SHGetFolderPathW.argtypes = [wintypes.HWND, ctypes.c_int,
                                         wintypes.HANDLE, wintypes.DWORD,
                                         wintypes.LPWSTR]
    SHELL32.SHGetFolderPathW.restype = ctypes.c_long
    buf = ctypes.create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY, CSIDL_COMMON_DESKTOPDIRECTORY
    for csidl in (0x10, 0x19):
        if SHELL32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
            folders.append(buf.value)
    return folders


def _icacls(*args):
    return subprocess.run(["icacls"] + list(args), capture_output=True,
                          creationflags=0x08000000)


def _denied_rights(folder):
    """Запреты icacls: (на папке, на вложенном)."""
    result = _icacls(folder)
    text = result.stdout.decode("oem", "replace")
    own, inner = set(), set()
    for line in text.splitlines():
        if "(DENY)" in line:
            found = set()
            for group in re.findall(r"\(([A-Z,]+)\)", line):
                found.update(group.split(","))
            (inner if "IO" in found else own).update(found)
    return own, inner


def desktop_lock_state(name):
    folders = desktop_folders()
    if not folders:
        return False
    own, inner = _denied_rights(folders[0])
    if name == "restrict_desktop":
        return bool(own & {"WD", "AD"})
    # Удаление icacls принимает как "DE", а выводит как "D"
    return (bool(inner & {"D", "DE"}) and bool(inner & {"W", "WD"})
            and "DC" in own)


def set_desktop_locks(create, delete):
    """Запреты для Все (S-1-1-0) на рабочем столе."""
    for folder in desktop_folders():
        commands = [["/remove:d", "*S-1-1-0"]]
        if create:
            commands.append(["/deny", "*S-1-1-0:(WD,AD)"])
        if delete:
            commands.append(["/deny", "*S-1-1-0:(DC)"])
            commands.append(["/deny", "*S-1-1-0:(OI)(CI)(IO)(DE,DC)"])
            commands.append(["/deny", "*S-1-1-0:(OI)(IO)(WD,AD,WA,WEA)"])
        for args in commands:
            result = _icacls(folder, *args)
            if result.returncode != 0:
                raise OSError(result.stderr.decode("oem", "replace").strip())


def set_desktop_lock(name, on):
    other = [n for n in DESKTOP_RESTRICTIONS if n != name][0]
    wanted = {name: on, other: desktop_lock_state(other)}
    set_desktop_locks(wanted["restrict_desktop"],
                      wanted["restrict_desktop_delete"])


def recycle_folders():
    """Корзины пользователей на жёстких дисках."""
    folders = []
    if K32 is None:
        return folders
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if K32.GetDriveTypeW(root) != 3:            # DRIVE_FIXED
            continue
        base = root + "$Recycle.Bin"
        try:
            names = os.listdir(base)
        except OSError:
            continue
        folders += [os.path.join(base, n) for n in names
                    if n.upper().startswith("S-1-5-21-")]
    return folders


_recycle_locked = set()     # папки корзин, где запрет уже стоит


def set_recycle_lock(on):
    """Запрет очистки корзины."""
    global _recycle_locked
    folders = recycle_folders()
    for folder in folders:
        commands = [["/remove:d", "*S-1-1-0"]]
        if on:
            commands += [["/deny", "*S-1-1-0:(DC)"],
                         ["/deny", "*S-1-1-0:(OI)(CI)(IO)(DE,DC)"]]
        for args in commands:
            result = _icacls(folder, *args)
            if result.returncode != 0:
                raise OSError(result.stderr.decode("oem", "replace").strip())
    _recycle_locked = set(folders) if on else set()


def restriction_is_set(name):
    if name in DESKTOP_RESTRICTIONS:
        return desktop_lock_state(name)
    if name == RECYCLE_RESTRICTION:
        return set(recycle_folders()) <= _recycle_locked
    if winreg is None:
        return False
    try:
        for path, value, data in RESTRICTIONS[name]:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                winreg.KEY_READ
                                | winreg.KEY_WOW64_64KEY) as key:
                if winreg.QueryValueEx(key, value)[0] != data:
                    return False
        return True
    except OSError:
        return False


def _has_values(hive, path):
    try:
        with winreg.OpenKey(hive, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryInfoKey(key)[1] > 0
    except OSError:
        return False


def set_restriction(name, on):
    """Ставит или снимает ограничение в HKLM и HKCU."""
    if name in DESKTOP_RESTRICTIONS:
        set_desktop_lock(name, on)
        return
    if name == RECYCLE_RESTRICTION:
        set_recycle_lock(on)
        return
    entries = RESTRICTIONS[name]
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        if on:
            for path, value, data in entries:
                kind = (winreg.REG_DWORD if isinstance(data, int)
                        else winreg.REG_SZ)
                with winreg.CreateKeyEx(hive, path, 0, access) as key:
                    winreg.SetValueEx(key, value, 0, kind, data)
            continue
        for path, value, data in reversed(entries):
            if (value == "DisallowRun"
                    and _has_values(hive, path + r"\DisallowRun")):
                continue
            try:
                with winreg.OpenKey(hive, path, 0, access) as key:
                    winreg.DeleteValue(key, value)
            except OSError:             # параметра или раздела нет
                pass


_gpedit_found = None


def gpedit_available():
    """Есть ли gpedit."""
    global _gpedit_found
    if _gpedit_found is None:
        windir = os.environ.get("SystemRoot", r"C:\Windows")
        _gpedit_found = any(
            os.path.exists(os.path.join(windir, folder, "gpedit.msc"))
            for folder in ("Sysnative", "System32"))
    return _gpedit_found


def restriction_available(name):
    """Запрещать редактор, которого нет, бессмысленно."""
    if name == RECYCLE_RESTRICTION:
        return False        # ломал корзину ("повреждена"), только снимаем
    return name != "restrict_gpedit" or gpedit_available()


def restriction_wanted(name):
    """Ограничения действуют только в режиме защиты."""
    return (state.S.get(name, "0") == "1"
            and state.S.get("mode", "test") == "protection"
            and restriction_available(name))


def notify_policy_change():
    """Чтобы запреты темы и фона работали без перезахода."""
    if USER32 is None:
        return
    send = USER32.SendMessageTimeoutW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                     wintypes.LPCWSTR, wintypes.UINT, wintypes.UINT,
                     ctypes.POINTER(ctypes.c_size_t)]
    result = ctypes.c_size_t()
    # HWND_BROADCAST, WM_SETTINGCHANGE
    send(0xFFFF, 0x001A, 0, "Policy", 0x0002, 1000, ctypes.byref(result))


def sync_restrictions():
    """Ставит нужные ограничения, снимает только свои."""
    if winreg is None or not security.IS_ADMIN:
        return
    changed = False
    for name in RESTRICTIONS:
        applied = name + "_applied"
        try:
            if restriction_wanted(name):
                if not restriction_is_set(name):
                    set_restriction(name, True)
                    state.S.set(applied, "1")
                    changed = True
            elif state.S.get(applied, "0") == "1":
                set_restriction(name, False)
                state.S.set(applied, "0")
                changed = True
        except OSError:
            logs.log_error("restriction " + name)
    if sync_drives():
        changed = True
    sites.sync()
    try:
        sync_programs()
    except OSError:
        logs.log_error("blocked programs")
    if changed:
        notify_policy_change()


def drive_mask(letters):
    """"CE" -> битовая маска для NoDrives (A - младший бит)."""
    return sum(1 << (ord(c) - 65) for c in set(letters.upper())
               if "A" <= c <= "Z")


def _read_drive_value(value):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, EXPLORER_POLICIES, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, value)[0]
    except OSError:
        return None


def _write_drive_value(value, mask):
    """mask=None - удалить параметр."""
    access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        if mask is not None:
            with winreg.CreateKeyEx(hive, EXPLORER_POLICIES, 0,
                                    access) as key:
                winreg.SetValueEx(key, value, 0, winreg.REG_DWORD, mask)
    if mask is not None:
        return
    # Снимаем везде: значение могло остаться у другого пользователя
    places = [(winreg.HKEY_LOCAL_MACHINE, EXPLORER_POLICIES),
              (winreg.HKEY_CURRENT_USER, EXPLORER_POLICIES)]
    try:
        i = 0
        while True:
            sid = winreg.EnumKey(winreg.HKEY_USERS, i)
            i += 1
            if not sid.endswith("_Classes"):
                places.append((winreg.HKEY_USERS,
                               sid + "\\" + EXPLORER_POLICIES))
    except OSError:
        pass
    for hive, path in places:
        try:
            with winreg.OpenKey(hive, path, 0, access) as key:
                winreg.DeleteValue(key, value)
        except OSError:
            pass


def sync_drives():
    """True, если что-то изменилось."""
    changed = False
    protect = state.S.get("mode", "test") == "protection"
    for setting, value in DRIVE_POLICIES.items():
        mask = drive_mask(state.S.get(setting, "")) if protect else 0
        applied = setting + "_applied"
        try:
            if mask and _read_drive_value(value) != mask:
                _write_drive_value(value, mask)
                state.S.set(applied, "1")
                changed = True
            elif not mask and state.S.get(applied, "0") == "1":
                _write_drive_value(value, None)
                state.S.set(applied, "0")
                changed = True
        except OSError:
            logs.log_error("drives " + value)
    return changed


def remove_all_restrictions():
    """Для "Восстановить систему": снять всё, даже чужое."""
    for name in RESTRICTIONS:
        try:
            set_restriction(name, False)
        except OSError:
            logs.log_error("remove " + name)
        state.S.set(name + "_applied", "0")
    for setting, value in DRIVE_POLICIES.items():
        _write_drive_value(value, None)
        state.S.set(setting + "_applied", "0")
    try:
        names = (set(blocked_programs()) | _applied_programs()
                 | {f for _, _, files in PROGRAM_PRESETS for f in files})
        _write_program_rules(set(), names)
        state.S.set(BLOCKED_PROGRAMS + "_applied", "")
    except OSError:
        logs.log_error("remove blocked programs")
    try:
        sites.remove()
    except OSError:
        logs.log_error("remove sites")
    notify_policy_change()


SAFER_TYPES = ["ADE", "ADP", "BAS", "BAT", "CHM", "CMD", "COM", "CPL",
               "CRT", "EXE", "HLP", "HTA", "INF", "INS", "ISP", "MDB", "MDE",
               "MSC", "MSI", "MSP", "MST", "OCX", "PCD", "PIF", "REG", "SCR",
               "SHS", "URL", "VB", "WSC"]
_ACCESS = (winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY) if winreg else 0


def blocked_programs():
    return [n for n in state.S.get(BLOCKED_PROGRAMS, "").lower().split(",")
            if n]


def _applied_programs():
    return {n for n in state.S.get(BLOCKED_PROGRAMS + "_applied",
                                   "").split(",") if n}


def _rule_path(name):
    """Постоянный id правила для имени файла."""
    rule = uuid.uuid5(uuid.NAMESPACE_URL, "pcroomguard:" + name.lower())
    return SAFER_PATH + r"\0\Paths\{" + str(rule) + "}"


def _key_exists(path):
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                       winreg.KEY_READ
                                       | winreg.KEY_WOW64_64KEY))
        return True
    except OSError:
        return False


def _write_program_rules(add, remove):
    hklm = winreg.HKEY_LOCAL_MACHINE
    if add and not _key_exists(SAFER_PATH):
        with winreg.CreateKeyEx(hklm, SAFER_PATH, 0, _ACCESS) as key:
            winreg.SetValueEx(key, "DefaultLevel", 0, winreg.REG_DWORD,
                              0x40000)
            winreg.SetValueEx(key, "TransparentEnabled", 0,
                              winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "PolicyScope", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "ExecutableTypes", 0,
                              winreg.REG_MULTI_SZ, SAFER_TYPES)
        state.S.set("safer_created", "1")
    for name in add:
        with winreg.CreateKeyEx(hklm, _rule_path(name), 0, _ACCESS) as key:
            winreg.SetValueEx(key, "ItemData", 0, winreg.REG_EXPAND_SZ, name)
            winreg.SetValueEx(key, "SaferFlags", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "Description", 0, winreg.REG_SZ,
                              "PCROOMGUARD")
    for name in remove:
        try:
            winreg.DeleteKeyEx(hklm, _rule_path(name),
                               winreg.KEY_WOW64_64KEY)
        except OSError:
            pass
    if not add and state.S.get("safer_created") == "1":
        _remove_empty_safer()


def _remove_empty_safer():
    """Удалить свою политику, если в ней пусто."""
    hklm = winreg.HKEY_LOCAL_MACHINE
    for path in (SAFER_PATH + r"\0\Paths", SAFER_PATH + r"\0"):
        try:
            winreg.DeleteKeyEx(hklm, path, winreg.KEY_WOW64_64KEY)
        except OSError:
            return                      # там есть чужие правила - не трогаем
    try:
        winreg.DeleteKeyEx(hklm, SAFER_PATH, winreg.KEY_WOW64_64KEY)
    except OSError:
        return
    state.S.set("safer_created", "0")


def sync_programs():
    protect = state.S.get("mode", "test") == "protection"
    want = set(blocked_programs()) - PROTECTED_PROGRAMS if protect else set()
    applied = _applied_programs()
    missing = {n for n in want if not _key_exists(_rule_path(n))}
    if not missing and want == applied:
        return
    _write_program_rules(missing, applied - want)
    state.S.set(BLOCKED_PROGRAMS + "_applied", ",".join(sorted(want)))
