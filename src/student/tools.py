"""Сообщения, файлы, сведения о ПК."""

import base64
import ctypes
import os
import platform
import socket
import struct
import time
from src.common import ui
from ctypes import wintypes

from src.common import journal
from src.common import network
from src.student import remote_exec
from src.common import state
from src.common.config import BG, CARD, FONT, MUTED, TEXT
from src.common.winapi import K32

try:
    import winreg
except ImportError:
    winreg = None

CHUNK = 4 << 20                 # кусок файла за одну команду
MAX_COLLECT = 200 << 20         # сколько всего можно собрать с одного ПК


def cmd_message(text):
    """Окно поверх всех окон. В главном потоке."""
    text = str(text)[:2000]
    journal.add("Сообщение от администратора: " + text[:100])
    win = ui.Toplevel(state.root)
    win.title("Сообщение от администратора")
    win.configure(bg=BG)
    win.attributes("-topmost", True)
    win.resizable(False, False)
    box = ui.Frame(win, bg=CARD, padx=24, pady=20)
    box.pack(fill="both", expand=True, padx=12, pady=12)
    ui.Label(box, text="Сообщение от администратора", bg=CARD, fg=MUTED,
             font=(FONT, 10)).pack(anchor="w")
    ui.Label(box, text=text, bg=CARD, fg=TEXT, font=(FONT, 14),
             wraplength=520, justify="left").pack(anchor="w", pady=(8, 16))
    ui.Button(box, text="Понятно", command=win.destroy, bg="#2fbf8f",
              fg="#0b0e12", relief="flat", font=(FONT, 11, "bold"),
              padx=20, pady=6).pack(anchor="e")
    win.update_idletasks()
    x = (win.winfo_screenwidth() - win.winfo_width()) // 2
    y = (win.winfo_screenheight() - win.winfo_height()) // 3
    win.geometry(f"+{x}+{y}")
    win.lift()
    win.focus_force()
    return {"ok": True}


def verdict(site, allowed, until=""):
    color, back = ("#2fbf8f", "#0f3328") if allowed else ("#e5534b",
                                                          "#3a1715")
    win = ui.Toplevel(state.root)
    win.title("Ответ администратора")
    win.configure(bg=color)
    win.attributes("-topmost", True)
    win.resizable(False, False)
    box = ui.Frame(win, bg=back, padx=30, pady=24)
    box.pack(fill="both", expand=True, padx=3, pady=3)
    ui.Label(box, text=("Доступ разрешён" if allowed
                        else "Администратор отказал в доступе"),
             bg=back, fg=color, font=(FONT, 22, "bold")).pack(anchor="w")
    ui.Label(box, text=(f"{site} открыт до {until}." if allowed else
                        f"{site} остаётся заблокированным."),
             bg=back, fg=TEXT, font=(FONT, 14)).pack(anchor="w", pady=(8, 18))
    ui.Button(box, text="Понятно", command=win.destroy, bg=color,
              fg="#0b0e12", relief="flat", font=(FONT, 12, "bold"),
              padx=24, pady=6).pack(anchor="e")
    win.update_idletasks()
    x = (win.winfo_screenwidth() - win.winfo_width()) // 2
    y = (win.winfo_screenheight() - win.winfo_height()) // 3
    win.geometry(f"+{x}+{y}")
    win.lift()
    win.after(30000, win.destroy)


def _allowed():
    if state.S.get(remote_exec.SETTING, "0") != "1":
        raise RuntimeError("удалённые команды на этом ПК выключены")


def _safe_name(name):
    """Без выхода за пределы папки."""
    parts = [p for p in str(name).replace("/", "\\").split("\\")
             if p not in ("", ".", "..")]
    if not parts:
        raise RuntimeError("пустое имя файла")
    return os.path.join(*parts)


def cmd_file_put(folder, name, offset, data, last=False, open_folder=False):
    _allowed()
    folder = os.path.expandvars(str(folder))
    path = os.path.join(folder, _safe_name(name))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "r+b" if int(offset) else "wb") as f:
        f.seek(int(offset))
        f.write(base64.b64decode(data))
    if last:
        network.run_in_main_async(lambda: journal.add(
            f"Получен файл от администратора: {path}"))
        if open_folder:
            os.startfile(folder)
    return {"ok": True}


def cmd_file_list(folder):
    _allowed()
    folder = os.path.expandvars(str(folder))
    if not os.path.isdir(folder):
        return {"files": []}
    files, total = [], 0
    for root, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            total += size
            if total > MAX_COLLECT:
                break
            files.append([os.path.relpath(path, folder), size])
    return {"files": files}


def cmd_file_read(folder, name, offset):
    _allowed()
    path = os.path.join(os.path.expandvars(str(folder)), _safe_name(name))
    with open(path, "rb") as f:
        f.seek(int(offset))
        return {"data": base64.b64encode(f.read(CHUNK)).decode("ascii")}


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _reg(path, name, default=""):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return default


def _programs():
    names = set()
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root,
                                            winreg.EnumKey(root, i)) as key:
                            name = winreg.QueryValueEx(key,
                                                       "DisplayName")[0]
                            if name and not name.startswith("KB"):
                                names.add(name)
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(names)


def cmd_inventory():
    memory = MEMORYSTATUSEX()
    memory.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    K32.GlobalMemoryStatusEx(ctypes.byref(memory))
    K32.GetTickCount64.restype = ctypes.c_ulonglong
    disks = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if K32.GetDriveTypeW(root) != 3:            # только жёсткие диски
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if K32.GetDiskFreeSpaceExW(root, ctypes.byref(free),
                                   ctypes.byref(total), None):
            disks.append([letter, free.value, total.value])
    nt = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    return {
        "name": socket.gethostname(),
        "cpu": _reg(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                    "ProcessorNameString").strip(),
        "cores": os.cpu_count() or 0,
        "ram": memory.ullTotalPhys, "ram_load": memory.dwMemoryLoad,
        "disks": disks,
        "windows": f"{_reg(nt, 'ProductName')} "
                   f"(сборка {_reg(nt, 'CurrentBuild')})",
        "release": platform.release(),
        "uptime": K32.GetTickCount64() // 1000,
        "time": time.time(),
        "programs": _programs(),
    }


DEMO_COMMAND = "demo_stream"
_demo = {"channel": None, "frames": None, "picture": None, "win": None,
         "label": None, "image": None}


def serve_demo(conn, key, msg, rest):
    """Администратор показывает свой экран: кадры приходят по каналу,
    окно на весь экран держится, пока канал открыт."""
    import queue
    from src.common import screen_stream, screenshot
    old = _demo["channel"]
    if old is not None:                 # новая демонстрация вместо старой
        try:
            old.conn.close()
        except OSError:
            pass
    _, _, sw, sh = screenshot.screen_area()
    channel = screen_stream.accept(conn, key, msg, rest, b"demo",
                                   {"sw": sw, "sh": sh})
    frames = queue.Queue()
    _demo["channel"], _demo["frames"] = channel, frames
    network.run_in_main_async(lambda: journal.add(
        "Администратор показывает свой экран."))
    try:
        while True:
            kind, body = channel.receive()
            if kind == screen_stream.FRAME:
                frames.put(screen_stream.decode_frame(body))
                network.run_in_main_async(demo_tick)
            elif kind == screen_stream.PING:
                channel.send(screen_stream.PING)
    except (OSError, ValueError, ConnectionError):
        pass
    finally:
        if _demo["channel"] is channel:
            _demo["channel"] = None
            network.run_in_main_async(demo_tick)


def demo_tick():
    """В главном потоке: показать пришедшие кадры или закрыть окно."""
    from src.common import screen_stream
    win = _demo["win"]
    if _demo["channel"] is None:
        if win is not None:
            win.destroy()
        _demo.update(win=None, label=None, image=None, picture=None,
                     frames=None)
        return
    frames, channel = _demo["frames"], _demo["channel"]
    if _demo["picture"] is None:
        _demo["picture"] = screen_stream.Picture()
    image = None
    while True:
        try:
            frame = frames.get_nowait()
        except Exception:
            break
        image = _demo["picture"].apply(frame) or image
        try:
            channel.send(screen_stream.ACK + struct.pack("!I", frame["seq"]))
        except (OSError, ValueError):
            pass
    if image is None:
        return
    if win is None:
        win = ui.Toplevel(state.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#000000", cursor="none")
        win.geometry(f"{win.winfo_screenwidth()}x"
                     f"{win.winfo_screenheight()}+0+0")
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        label = ui.Label(win, bg="#000000", cursor="none")
        label.pack(fill="both", expand=True)
        _demo["win"], _demo["label"] = win, label
    if _demo["image"] is not image:
        _demo["image"] = image
        _demo["label"].configure(image=image)
    win.lift()
