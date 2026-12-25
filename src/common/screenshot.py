"""Снимок экрана и ввод мыши и клавиатуры."""

import ctypes
from ctypes import wintypes

from src.common.winapi import USER32

GDI32 = ctypes.WinDLL("gdi32") if USER32 is not None else None
MAX_SIDE = 1920
# Расширенные клавиши
EXTENDED = set(range(0x21, 0x29)) | {0x2D, 0x2E, 0x5B, 0x5C, 0x5D}


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def screen_area():
    """Все мониторы: x, y, ширина, высота."""
    metric = USER32.GetSystemMetrics
    w, h = metric(78), metric(79)
    if w <= 0 or h <= 0:                    # на всякий случай - основной
        return 0, 0, metric(0), metric(1)
    return metric(76), metric(77), w, h


def grab(width, height, cursor=True):
    """Один снимок: (BGR, w, h, sw, sh, sx, sy). Для трансляции - Grabber."""
    grabber = Grabber()
    try:
        return grabber.grab(width, height, cursor)
    finally:
        grabber.close()


class Grabber:
    """Снимки экрана подряд для трансляции. Буферы GDI живут между кадрами,
    пиксели читаются прямо из DIB без лишних копий. Результат - BGR."""

    def __init__(self):
        self.size = None            # (w, h) текущего буфера
        self.screen = self.memory = self.bitmap = self.old = None
        self.bits = ctypes.c_void_p()
        g = GDI32
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        USER32.GetDC.restype = wintypes.HDC

    def _prepare(self, w, h):
        if self.size == (w, h):
            return
        self.close()
        g = GDI32
        self.screen = USER32.GetDC(None)
        self.memory = g.CreateCompatibleDC(self.screen)
        info = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1,
                                24, 0, 0, 0, 0, 0, 0)
        self.bitmap = g.CreateDIBSection(self.screen, ctypes.byref(info), 0,
                                         ctypes.byref(self.bits), None, 0)
        if not self.bitmap:
            raise OSError("не удалось создать буфер снимка")
        self.old = g.SelectObject(self.memory, self.bitmap)
        g.SetStretchBltMode(self.memory, 4)     # HALFTONE - без "лесенки"
        g.SetBrushOrgEx(self.memory, 0, 0, None)
        self.size = (w, h)

    def grab(self, width, height, cursor=True):
        """(BGR, w, h, sw, sh, sx, sy), как screenshot.grab."""
        sx, sy, sw, sh = screen_area()
        width = max(16, min(int(width), MAX_SIDE, sw))
        height = max(16, min(int(height), MAX_SIDE, sh))
        scale = min(width / sw, height / sh)
        w = max(16, int(sw * scale) // 4 * 4)
        h = max(16, int(sh * scale))
        self._prepare(w, h)
        if (w, h) == (sw, sh):
            GDI32.BitBlt(self.memory, 0, 0, w, h, self.screen, sx, sy,
                         0x00CC0020)
        else:
            GDI32.StretchBlt(self.memory, 0, 0, w, h, self.screen, sx, sy,
                             sw, sh, 0x00CC0020)         # SRCCOPY
        if cursor:
            draw_cursor(self.memory, w / sw, h / sh, sx, sy)
        GDI32.GdiFlush()
        return ctypes.string_at(self.bits, w * h * 3), w, h, sw, sh, sx, sy

    def close(self):
        g = GDI32
        if self.memory:
            g.SelectObject(self.memory, self.old)
            g.DeleteDC(self.memory)
        if self.bitmap:
            g.DeleteObject(self.bitmap)
        if self.screen:
            USER32.ReleaseDC(None, self.screen)
        self.screen = self.memory = self.bitmap = self.old = None
        self.size = None


def bgr_to_rgb(bgr):
    rgb = bytearray(len(bgr))
    rgb[0::3], rgb[1::3], rgb[2::3] = bgr[2::3], bgr[1::3], bgr[0::3]
    return bytes(rgb)


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE), ("pt", wintypes.POINT)]


def draw_cursor(dc, kx, ky, sx=0, sy=0):
    """Курсор на кадре: на снимке экрана его нет."""
    info = CURSORINFO(ctypes.sizeof(CURSORINFO))
    if not USER32.GetCursorInfo(ctypes.byref(info)) or not info.flags & 1:
        return
    size = max(12, int(32 * kx))
    USER32.DrawIconEx(dc, int((info.pt.x - sx) * kx),
                      int((info.pt.y - sy) * ky),
                      info.hCursor, size, size, 0, None, 3)   # DI_NORMAL


def send_input(events):
    """events: move, down, up, wheel, key."""
    buttons = {1: (0x0002, 0x0004), 3: (0x0008, 0x0010), 2: (0x0020, 0x0040)}
    for event in events[:200]:
        kind = event[0]
        if kind in ("move", "down", "up", "wheel"):
            USER32.SetCursorPos(int(event[1]), int(event[2]))
        if kind in ("down", "up"):
            down, up = buttons.get(int(event[3]), buttons[1])
            USER32.mouse_event(down if kind == "down" else up, 0, 0, 0, 0)
        elif kind == "wheel":
            USER32.mouse_event(0x0800, 0, 0, int(event[3]) * 120, 0)
        elif kind == "key":
            code = int(event[1]) & 0xFF
            flags = 0 if event[2] else 0x0002           # KEYUP
            if code in EXTENDED:
                flags |= 0x0001
            USER32.keybd_event(code, 0, flags, 0)
