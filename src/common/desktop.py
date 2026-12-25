"""Значки рабочего стола: держать на местах и скрытыми."""

import ctypes
import json
from ctypes import wintypes

from src.common import logs
from src.common import policy
from src.common import state
from src.common.winapi import USER32

LAYOUT_SETTING = "desktop_layout"   # запомненные места значков
HIDDEN_SETTING = "desktop_hidden_by_us"
LAYOUT_CHECK_SEC = 10               # проверка без перетаскивания мышью
AFTER_DRAG_SEC = 0.3                # Проводник успевает положить значок
HIDE_CHECK_SEC = 1.0
CMD_TOGGLE_ICONS = 0x7402           # пункт "Вид - Отображать значки"

_next_layout = 0.0
_next_hide = 0.0
_dragging = False
_com_ready = False
_com_failed = False                 # ошибку пишем в журнал один раз
_layout = None                      # {ключ значка: [x, y]}


def tick(now):
    global _next_layout, _next_hide
    if USER32 is None:
        return
    lock = policy.restriction_wanted("restrict_desktop_layout")
    hide = policy.restriction_wanted("restrict_desktop_hide")
    if lock:
        if _drag_finished():
            _next_layout = min(_next_layout, now + AFTER_DRAG_SEC)
        if now >= _next_layout:
            _next_layout = now + LAYOUT_CHECK_SEC
            keep_layout()
    elif _layout is not None or state.S.get(LAYOUT_SETTING):
        forget_layout()
    if now >= _next_hide:
        _next_hide = now + HIDE_CHECK_SEC
        keep_hidden(hide)


def _defview():
    """Ищем в Progman, при слайд-шоу обоев - в WorkerW."""
    find = USER32.FindWindowExW
    find.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR,
                     wintypes.LPCWSTR]
    find.restype = wintypes.HWND
    progman = find(None, None, "Progman", None)
    view = find(progman, None, "SHELLDLL_DefView", None) if progman else None
    worker = None
    while not view:
        worker = find(None, worker, "WorkerW", None)
        if not worker:
            return None
        view = find(worker, None, "SHELLDLL_DefView", None)
    return view


def _icons_window(view):
    find = USER32.FindWindowExW
    return find(view, None, "SysListView32", None) if view else None


def _drag_finished():
    """True, когда отпустили мышь, нажатую на значках."""
    global _dragging
    down = USER32.GetAsyncKeyState(0x01) & 0x8000
    if down and not _dragging:
        point = wintypes.POINT()
        USER32.GetCursorPos(ctypes.byref(point))
        USER32.WindowFromPoint.argtypes = [wintypes.POINT]
        USER32.WindowFromPoint.restype = wintypes.HWND
        under = USER32.WindowFromPoint(point)
        _dragging = bool(under) and under == _icons_window(_defview())
        return False
    if not down and _dragging:
        _dragging = False
        return True
    return False


def keep_hidden(hide):
    view = _defview()
    icons = _icons_window(view)
    if not icons:
        return
    visible = bool(USER32.IsWindowVisible(icons))
    if hide and visible:
        USER32.PostMessageW(view, 0x0111, CMD_TOGGLE_ICONS, 0)
        state.S.set(HIDDEN_SETTING, "1")
    elif not hide and state.S.get(HIDDEN_SETTING) == "1":
        if not visible:
            USER32.PostMessageW(view, 0x0111, CMD_TOGGLE_ICONS, 0)
        state.S.set(HIDDEN_SETTING, "0")


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        ctypes.oledll.ole32.IIDFromString(text, ctypes.byref(self))


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", wintypes.USHORT), ("r1", wintypes.USHORT),
                ("r2", wintypes.USHORT), ("r3", wintypes.USHORT),
                ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


CLSID_SHELL_WINDOWS = "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"
IID_SHELL_WINDOWS = "{85CB6900-4D95-11CF-960C-0080C7F4EE85}"
IID_SERVICE_PROVIDER = "{6D5140C1-7436-11CE-8034-00AA006009FA}"
SID_TOP_LEVEL_BROWSER = "{4C96BE40-915C-11CF-99D3-00AA004AE837}"
IID_SHELL_BROWSER = "{000214E2-0000-0000-C000-000000000046}"
IID_FOLDER_VIEW = "{CDE725B0-CCC9-4519-917E-325D72FAB4CE}"
SWC_DESKTOP = 8
SWFO_NEEDDISPATCH = 1
SVGIO_ALLVIEW = 2
SVSI_POSITIONITEM = 0x80


def _call(obj, index, argtypes, *args):
    """Вызов метода COM-объекта по номеру."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(
        ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)
    return proto(table[index])(obj, *args)


def _release(obj):
    if obj:
        _call(obj, 2, [])


def _query(obj, iid):
    out = ctypes.c_void_p()
    _call(obj, 0, [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
          ctypes.byref(GUID(iid)), ctypes.byref(out))
    return out


def _folder_view():
    """IFolderView рабочего стола или None."""
    global _com_ready
    ole32 = ctypes.oledll.ole32
    if not _com_ready:
        ctypes.windll.ole32.CoInitialize(None)  # S_FALSE - уже было
        _com_ready = True
    windows = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(GUID(CLSID_SHELL_WINDOWS)), None,
                           0x4 | 0x1, ctypes.byref(GUID(IID_SHELL_WINDOWS)),
                           ctypes.byref(windows))
    found = provider = browser = view = None
    try:
        location, root = VARIANT(vt=3), VARIANT()     # VT_I4 = CSIDL_DESKTOP
        hwnd = ctypes.c_long()
        found = ctypes.c_void_p()
        _call(windows, 15, [ctypes.POINTER(VARIANT), ctypes.POINTER(VARIANT),
                            ctypes.c_int, ctypes.POINTER(ctypes.c_long),
                            ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
              ctypes.byref(location), ctypes.byref(root), SWC_DESKTOP,
              ctypes.byref(hwnd), SWFO_NEEDDISPATCH, ctypes.byref(found))
        if not found:
            return None
        provider = _query(found, IID_SERVICE_PROVIDER)
        browser = ctypes.c_void_p()
        _call(provider, 3, [ctypes.POINTER(GUID), ctypes.POINTER(GUID),
                            ctypes.POINTER(ctypes.c_void_p)],
              ctypes.byref(GUID(SID_TOP_LEVEL_BROWSER)),
              ctypes.byref(GUID(IID_SHELL_BROWSER)), ctypes.byref(browser))
        view = ctypes.c_void_p()
        _call(browser, 15, [ctypes.POINTER(ctypes.c_void_p)],
              ctypes.byref(view))
        return _query(view, IID_FOLDER_VIEW)
    finally:
        for obj in (view, browser, provider, found, windows):
            _release(obj)


def _pidl_key(pidl):
    size = ctypes.cast(pidl, ctypes.POINTER(wintypes.USHORT))[0]
    return ctypes.string_at(pidl, size).hex()


def _icons(folder):
    """[(ключ, pidl, (x, y))]. pidl освобождает вызывающий."""
    count = ctypes.c_int()
    _call(folder, 7, [wintypes.UINT, ctypes.POINTER(ctypes.c_int)],
          SVGIO_ALLVIEW, ctypes.byref(count))
    items = []
    for i in range(count.value):
        pidl = ctypes.c_void_p()
        _call(folder, 6, [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
              i, ctypes.byref(pidl))
        point = wintypes.POINT()
        _call(folder, 11, [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)],
              pidl, ctypes.byref(point))
        items.append((_pidl_key(pidl), pidl, (point.x, point.y)))
    return items


def keep_layout():
    """Вернуть сдвинутые значки, новые запомнить."""
    global _layout, _com_failed
    if _layout is None:
        try:
            _layout = json.loads(state.S.get(LAYOUT_SETTING, "") or "{}")
        except ValueError:
            _layout = {}
    folder = items = None
    try:
        folder = _folder_view()
        if not folder:
            return
        items = _icons(folder)
        added = False
        for key, pidl, place in items:
            saved = _layout.get(key)
            if saved is None:
                _layout[key] = list(place)
                added = True
            elif tuple(saved) != place:
                array = (ctypes.c_void_p * 1)(pidl)
                point = wintypes.POINT(*saved)
                _call(folder, 16, [wintypes.UINT, ctypes.c_void_p,
                                   ctypes.POINTER(wintypes.POINT),
                                   wintypes.DWORD],
                      1, array, ctypes.byref(point), SVSI_POSITIONITEM)
        if added:
            state.S.set(LAYOUT_SETTING, json.dumps(_layout))
        _com_failed = False
    except OSError:
        if not _com_failed:
            logs.log_error("desktop layout")
            _com_failed = True
    finally:
        for _, pidl, _ in items or []:
            ctypes.windll.ole32.CoTaskMemFree(pidl)
        _release(folder)


def forget_layout():
    global _layout
    _layout = None
    state.S.set(LAYOUT_SETTING, "")


def read_layout():
    """Для проверки: текущие места значков, ничего не меняет."""
    folder = _folder_view()
    if not folder:
        return []
    items = _icons(folder)
    try:
        return [(key, place) for key, _, place in items]
    finally:
        for _, pidl, _ in items:
            ctypes.windll.ole32.CoTaskMemFree(pidl)
        _release(folder)

