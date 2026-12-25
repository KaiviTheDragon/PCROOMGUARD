"""Трей, горячие клавиши, события устройств."""

import threading
import ctypes
from collections import deque
from ctypes import wintypes

from src.common import guard
from src.common import lockscreen
from src.common import logs
from src.common import screens
from src.common import state
from src.common.config import APP_NAME, ICON_OFF_PATH, ICON_PATH, ROLE_ADMIN, ROLE_TITLES
from src.common.winapi import K32, SHELL32, USER32


hotkeys_ok = False          # RegisterHotKey сработал - опрос клавиш не нужен

TRAY_UID = 1
WM_TRAY = 0x0400 + 20            # WM_USER + 20
WM_DESTROY, WM_LBUTTONDBLCLK = 0x0002, 0x0203
WM_RBUTTONUP, WM_CONTEXTMENU = 0x0205, 0x007B
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
IDI_SHIELD = 32518
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100
WM_HOTKEY, WM_DEVICECHANGE = 0x0312, 0x0219
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_F12 = 0x7B
HOTKEYS = {1: (MOD_CONTROL | MOD_SHIFT, "hotkey_login"),
           2: (MOD_CONTROL | MOD_ALT, "hotkey_exit")}

tray_events = deque()
tray_nid = None

if K32 is not None:
    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND,
                                 wintypes.UINT, wintypes.WPARAM,
                                 wintypes.LPARAM)

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeout", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]


def _setup_tray_api():
    u, k = USER32, K32
    k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k.GetModuleHandleW.restype = wintypes.HMODULE
    u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    u.RegisterWindowMessageW.restype = wintypes.UINT
    u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    u.LoadIconW.restype = wintypes.HICON
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR,
                             wintypes.UINT, ctypes.c_int, ctypes.c_int,
                             wintypes.UINT]
    u.LoadImageW.restype = wintypes.HANDLE
    u.GetSystemMetrics.argtypes = [ctypes.c_int]
    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.RegisterClassW.restype = wintypes.ATOM
    u.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, ctypes.c_void_p]
    u.CreateWindowExW.restype = wintypes.HWND
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM]
    u.DefWindowProcW.restype = ctypes.c_ssize_t
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                              wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.restype = ctypes.c_ssize_t
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.CreatePopupMenu.restype = wintypes.HANDLE
    u.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT,
                              ctypes.c_size_t, wintypes.LPCWSTR]
    u.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HWND, ctypes.c_void_p]
    u.TrackPopupMenu.restype = ctypes.c_int
    u.DestroyMenu.argtypes = [wintypes.HANDLE]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                               wintypes.WPARAM, wintypes.LPARAM]
    u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT,
                                 wintypes.UINT]
    u.RegisterHotKey.restype = wintypes.BOOL
    u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    SHELL32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                          ctypes.POINTER(NOTIFYICONDATAW)]
    SHELL32.Shell_NotifyIconW.restype = wintypes.BOOL


def load_tray_icon(path=ICON_PATH):
    """Иконка для трея, без файла - системный щит."""
    if path.exists():
        size = USER32.GetSystemMetrics(49)      # SM_CXSMICON, обычно 16
        # IMAGE_ICON, LR_LOADFROMFILE
        icon = USER32.LoadImageW(None, str(path), 1, size, size, 0x10)
        if icon:
            return icon
    return USER32.LoadIconW(None, IDI_SHIELD)


tray_icons = {}             # True/False (защита вкл/выкл) -> иконка
_shown_status = None


def set_status(on):
    """Меняет иконку только при смене состояния."""
    global _shown_status
    if state.ROLE == ROLE_ADMIN:        # у пульта нет своей защиты
        on, tip = True, f"{APP_NAME}: администратор"
    else:
        tip = (f"{APP_NAME}: {ROLE_TITLES['student']} - "
               + ("включена" if on else "выключена"))
    if tray_nid is None or on == _shown_status or not tray_icons:
        return
    _shown_status = on
    tray_nid.hIcon = tray_icons[on]
    tray_nid.szTip = tip
    try:
        SHELL32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(tray_nid))
    except Exception:
        logs.log_error("tray status")


def _tray_loop():
    global tray_nid
    try:
        _setup_tray_api()
        hinst = K32.GetModuleHandleW(None)
        created_msg = USER32.RegisterWindowMessageW("TaskbarCreated")

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.uID = TRAY_UID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        tray_icons[True] = load_tray_icon(ICON_PATH)
        tray_icons[False] = load_tray_icon(ICON_OFF_PATH)
        nid.hIcon = tray_icons[True]
        nid.szTip = APP_NAME

        def show_menu(hwnd):
            pt = wintypes.POINT()
            USER32.GetCursorPos(ctypes.byref(pt))
            tray_events.append(("menu", pt.x, pt.y))

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_HOTKEY:
                    if wparam in HOTKEYS:
                        tray_events.append(HOTKEYS[wparam][1])
                    return 0
                if msg == WM_DEVICECHANGE:
                    # Любое изменение устройств: флешка, привод, телефон
                    tray_events.append("devices")
                    return 1
                if msg == WM_TRAY:
                    if lparam == WM_LBUTTONDBLCLK:
                        tray_events.append("open")
                    elif lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        show_menu(hwnd)
                    return 0
                if msg == created_msg:      # перезапуск Проводника
                    SHELL32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
                    return 0
                if msg == WM_DESTROY:
                    USER32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return USER32.DefWindowProcW(hwnd, msg, wparam, lparam)

        proc = WNDPROC(wndproc)             # держим ссылку на колбэк
        wc = WNDCLASSW()
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.lpszClassName = APP_NAME + "TrayWnd"
        USER32.RegisterClassW(ctypes.byref(wc))
        hwnd = USER32.CreateWindowExW(0, wc.lpszClassName, APP_NAME, 0,
                                      0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            return
        nid.hWnd = hwnd
        # Иначе Проводник без прав не достучится до значка (UIPI)
        allow = getattr(USER32, "ChangeWindowMessageFilterEx", None)
        if allow is not None:                       # Windows 7+
            allow.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.DWORD,
                              ctypes.c_void_p]
            for m in (created_msg, WM_TRAY):
                allow(hwnd, m, 1, None)             # MSGFLT_ALLOW
        SHELL32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        tray_nid = nid
        register_hotkeys(hwnd)

        msg = wintypes.MSG()
        while USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            USER32.TranslateMessage(ctypes.byref(msg))
            USER32.DispatchMessageW(ctypes.byref(msg))
    except Exception:
        logs.log_error("tray")


def register_hotkeys(hwnd):
    """Если сочетание занято - опрос клавиатуры в цикле."""
    global hotkeys_ok
    done = []
    for hotkey_id, (mods, _) in HOTKEYS.items():
        # MOD_NOREPEAT - с Windows 7
        if not (USER32.RegisterHotKey(hwnd, hotkey_id, mods | MOD_NOREPEAT,
                                      VK_F12)
                or USER32.RegisterHotKey(hwnd, hotkey_id, mods, VK_F12)):
            for other in done:
                USER32.UnregisterHotKey(hwnd, other)
            logs.log_error("RegisterHotKey: сочетание занято, работает опрос")
            return
        done.append(hotkey_id)
    hotkeys_ok = True


def start_tray():
    if K32 is not None:
        threading.Thread(target=_tray_loop, daemon=True).start()


def remove_tray_icon():
    if tray_nid is not None:
        try:
            SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(tray_nid))
        except Exception:
            pass


def poll_tray():
    while tray_events:
        event = tray_events.popleft()
        if event == "devices":
            guard.schedule_scan()
        elif lockscreen.blocker is not None:
            continue               # поверх экрана блокировки окон не открываем
        elif isinstance(event, tuple) and event[0] == "menu":
            from src.common import widgets
            menu = widgets.dark_menu()
            menu.add_command(label="Открыть (нужен пароль)",
                             command=guard.open_main_window)
            menu.add_separator()
            menu.add_command(label="Выход (нужен пароль)",
                             command=screens.request_shutdown)
            menu.popup(event[1], event[2])
        elif event in ("open", "hotkey_login"):
            guard.open_main_window()
        elif event == "hotkey_exit":
            guard.emergency_pressed()
        elif event == "exit":
            screens.request_shutdown()
