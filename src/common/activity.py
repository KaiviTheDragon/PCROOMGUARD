"""Журнал действий ученика: сеансы Windows, программы, активные окна."""

import ctypes
import os
import time
from ctypes import wintypes

from src.common import logs
from src.common import state
from src.common.winapi import K32, USER32

WINDOW_SEC = 1.0            # как часто смотреть активное окно
WINDOW_MIN_SEC = 3          # окно, открытое меньше, не пишем
PROGRAMS_SEC = 5.0
SEEN_SEC = 60               # как часто запоминать "ещё работаем"
LAST_SEEN = "activity_last_seen"
LAST_USER = "activity_user"
SKIP = {"explorer.exe", "pcroomguard_student.exe", "pcroomguard_admin.exe",
        "python.exe", "pythonw.exe", "applicationframehost.exe",
        "shellexperiencehost.exe", "searchui.exe", "searchapp.exe",
        "startmenuexperiencehost.exe", "textinputhost.exe",
        "lockapp.exe", "systemsettings.exe"}

_next_window = _next_programs = _next_seen = 0.0
_user = None
_shown = None               # (программа, заголовок), записанное последним
_candidate = None           # (программа, заголовок, с какого момента)
_running = {}               # pid -> (программа, когда замечена)
_names = {}                 # pid -> имя exe


def add(kind, text):
    try:
        if state.S is not None:
            state.S.add_activity(kind, _user or "", text)
    except Exception:
        logs.log_error("activity")


def start():
    """Запись о входе и конце прошлого сеанса."""
    global _user
    _user = shell_user() or os.environ.get("USERNAME", "")
    last_user = state.S.get(LAST_USER)
    last_seen = float(state.S.get(LAST_SEEN, "0") or 0)
    if last_user and last_seen:
        when = time.strftime("%d.%m %H:%M", time.localtime(last_seen))
        add("session", f"Сеанс {last_user} закончился около {when}")
    add("session", f"Вход в Windows: {_user}")
    state.S.set(LAST_USER, _user)
    state.S.set(LAST_SEEN, str(time.time()))


def tick(now):
    global _next_window, _next_programs, _next_seen
    if USER32 is None or K32 is None:
        return
    if now >= _next_window:
        _next_window = now + WINDOW_SEC
        check_window(now)
    if now >= _next_programs:
        _next_programs = now + PROGRAMS_SEC
        check_programs(now)
    if now >= _next_seen:
        _next_seen = now + SEEN_SEC
        state.S.set(LAST_SEEN, str(time.time()))


def check_window(now):
    global _shown, _candidate
    hwnd = USER32.GetForegroundWindow()
    if not hwnd:
        return
    title = window_title(hwnd)
    program = process_name(window_pid(hwnd))
    if not title or not program or program.lower() in SKIP:
        _candidate = None
        return
    key = (program, title)
    if _candidate is None or _candidate[:2] != key:
        _candidate = (program, title, now)
    elif key != _shown and now - _candidate[2] >= WINDOW_MIN_SEC:
        _shown = key
        add("window", f"{program}: {title}")


def check_programs(now):
    """Программы с видимыми окнами: когда открыли и закрыли."""
    current = {}
    for hwnd in visible_windows():
        pid = window_pid(hwnd)
        if pid and pid not in current:
            name = process_name(pid)
            if name and name.lower() not in SKIP:
                current[pid] = name
    for pid, name in current.items():
        if pid not in _running:
            _running[pid] = (name, now)
            add("program", f"Открыта программа: {name}")
    for pid in list(_running):
        if pid not in current:
            name, since = _running.pop(pid)
            _names.pop(pid, None)
            minutes = int((now - since) // 60)
            add("program", f"Закрыта программа: {name}, работала "
                           + (f"{minutes} мин" if minutes else "меньше минуты"))


def window_title(hwnd):
    length = USER32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    USER32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def window_pid(hwnd):
    pid = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_name(pid):
    if not pid:
        return ""
    if pid in _names:
        return _names[pid]
    name = ""
    handle = K32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if handle:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if K32.QueryFullProcessImageNameW(handle, 0, buf,
                                          ctypes.byref(size)):
            name = os.path.basename(buf.value)
        K32.CloseHandle(handle)
    _names[pid] = name
    return name


_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                wintypes.LPARAM)


def visible_windows():
    found = []

    def collect(hwnd, _):
        if (USER32.IsWindowVisible(hwnd) and not USER32.GetWindow(hwnd, 4)
                and USER32.GetWindowTextLengthW(hwnd) > 0):
            found.append(hwnd)
        return True
    USER32.EnumWindows(_ENUM_PROC(collect), 0)
    return found


def shell_user():
    """Пользователь, вошедший в Windows."""
    pid = window_pid(USER32.GetShellWindow())
    if not pid:
        return ""
    advapi = ctypes.WinDLL("advapi32")
    process = K32.OpenProcess(0x1000, False, pid)
    if not process:
        return ""
    token = wintypes.HANDLE()
    try:
        if not advapi.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
            return ""
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        info = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 1, info, size,
                                          ctypes.byref(size)):
            return ""
        sid = ctypes.cast(info, ctypes.POINTER(ctypes.c_void_p))[0]
        name = ctypes.create_unicode_buffer(256)
        domain = ctypes.create_unicode_buffer(256)
        n, d, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
        if not advapi.LookupAccountSidW(None, ctypes.c_void_p(sid), name,
                                        ctypes.byref(n), domain,
                                        ctypes.byref(d), ctypes.byref(use)):
            return ""
        return name.value
    finally:
        if token:
            K32.CloseHandle(token)
        K32.CloseHandle(process)


if USER32 is not None:
    USER32.GetForegroundWindow.restype = wintypes.HWND
    USER32.GetShellWindow.restype = wintypes.HWND
    USER32.GetWindow.restype = wintypes.HWND
    USER32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                      ctypes.c_int]
    USER32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    USER32.IsWindowVisible.argtypes = [wintypes.HWND]
    USER32.EnumWindows.argtypes = [_ENUM_PROC, wintypes.LPARAM]
if K32 is not None:
    K32.OpenProcess.restype = wintypes.HANDLE
    K32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                wintypes.DWORD]
    K32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
