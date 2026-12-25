"""Общие элементы PCROOMGUARD на tkinter.

Страницы обращаются к интерфейсу через этот модуль: стандартные элементы
tkinter плюс прокручиваемая рамка, журнал, тёмное меню и кадр экрана.
"""
import time
import tkinter as tk
import tkinter.font
from tkinter import EventType
from tkinter import filedialog as _tk_filedialog
from tkinter import messagebox as _tk_messagebox
from tkinter import simpledialog as _tk_simpledialog

UIError = tk.TclError
testing = False
_root = None

StringVar, IntVar, BooleanVar = tk.StringVar, tk.IntVar, tk.BooleanVar
Frame, Label, Button, Entry = tk.Frame, tk.Label, tk.Button, tk.Entry
Text, Listbox, Canvas = tk.Text, tk.Listbox, tk.Canvas
Scrollbar = tk.Scrollbar
Checkbutton, Radiobutton = tk.Checkbutton, tk.Radiobutton

WHEEL_LINES = 3             # строк прокрутки на один щелчок колеса


_user32 = None
try:
    import ctypes
    _user32 = ctypes.WinDLL("user32")
except (ImportError, OSError, AttributeError):
    pass
WM_SETREDRAW = 0x000B
RDW_ALL = 0x0001 | 0x0004 | 0x0080 | 0x0100 | 0x0400  # всё окно сразу


class frozen:
    """Перестройка окна без моргания: Windows не перерисовывает окно,
    пока внутри меняются элементы, затем показывает результат целиком.
    Только для видимого окна: на скрытом WM_SETREDRAW показал бы его.
    Вложенные заморозки одного окна - перерисовка после внешней."""

    _depth = {}                 # hwnd -> сколько заморозок открыто

    def __init__(self, window):
        self.window, self.hwnd = window, None

    def __enter__(self):
        try:
            if _user32 is not None and self.window.winfo_viewable():
                self.hwnd = int(self.window.wm_frame(), 16)
        except (tk.TclError, ValueError):
            self.hwnd = None
        if self.hwnd is not None:
            depth = frozen._depth.get(self.hwnd, 0)
            frozen._depth[self.hwnd] = depth + 1
            if not depth:
                _user32.SendMessageW(self.hwnd, WM_SETREDRAW, 0, 0)
        return self

    def __exit__(self, *exc):
        if self.hwnd is None:
            return False
        depth = frozen._depth.get(self.hwnd, 1) - 1
        if depth:
            frozen._depth[self.hwnd] = depth
            return False
        frozen._depth.pop(self.hwnd, None)
        try:
            self.window.update_idletasks()   # раскладка - пока не видно
        except tk.TclError:
            pass
        _user32.SendMessageW(self.hwnd, WM_SETREDRAW, 1, 0)
        _user32.RedrawWindow(self.hwnd, None, None, RDW_ALL)
        return False


class Toplevel(tk.Toplevel):
    def __init__(self, parent=None, **opts):
        super().__init__(parent or _root, **opts)


class Root(tk.Tk):
    def __init__(self):
        global _root
        super().__init__()
        _root = self
        # Колесо мыши крутит ту область, над которой стоит курсор
        self.bind_all("<MouseWheel>", _wheel, add="+")


def _wheel(event):
    try:
        widget = event.widget.winfo_containing(event.x_root, event.y_root)
    except (KeyError, tk.TclError):
        return
    while widget is not None:
        if isinstance(widget, (tk.Text, tk.Listbox)):
            return                      # прокручивают себя сами
        if isinstance(widget, ScrolledFrame):
            widget.scroll_wheel(event.delta)
            return
        widget = widget.master


class ScrolledFrame(tk.Frame):
    """Рамка для строк с вертикальной прокруткой. Строки кладутся прямо в
    неё, а pack/destroy относятся к внешней рамке. Полоса прокрутки -
    тонкая, место под неё занято всегда: содержимое не сдвигается, когда
    она появляется."""

    BAR = 8

    def __init__(self, parent, **opts):
        bg = opts.get("bg") or parent.cget("bg")
        self._outer = tk.Frame(parent, bg=bg, bd=0, highlightthickness=0)
        self._canvas = tk.Canvas(self._outer, bg=bg, bd=0,
                                 highlightthickness=0, yscrollincrement=16)
        self._track = tk.Canvas(self._outer, width=self.BAR, bg=bg, bd=0,
                                highlightthickness=0)
        self._track.pack(side="right", fill="y", padx=(4, 0))
        self._track.bind("<Button-1>", self._track_click)
        self._track.bind("<B1-Motion>", self._track_click)
        self._bar_shown = False
        self._canvas.configure(yscrollcommand=self._bar_set)
        self._canvas.pack(side="left", fill="both", expand=True)
        super().__init__(self._canvas, bd=0, highlightthickness=0, **opts)
        self._item = self._canvas.create_window(0, 0, window=self,
                                                anchor="nw")
        self._dying = False
        self.bind("<Configure>", self._content_resized)
        self._canvas.bind("<Configure>", self._viewport_resized)

    def _content_resized(self, _event=None):
        self._canvas.configure(scrollregion=(0, 0, self.winfo_reqwidth(),
                                             self.winfo_reqheight()))

    def _viewport_resized(self, event):
        self._canvas.itemconfigure(self._item, width=event.width)

    def _bar_set(self, low, high):
        low, high = float(low), float(high)
        self._bar_shown = low > 0 or high < 1
        track = self._track
        track.delete("all")
        if self._bar_shown:
            h = max(1, track.winfo_height())
            track.create_rectangle(1, low * h, self.BAR - 1,
                                   max(low * h + 20, high * h),
                                   fill="#2b3440", outline="")

    def _track_click(self, event):
        h = max(1, self._track.winfo_height())
        first, last = self._canvas.yview()
        self._canvas.yview_moveto(event.y / h - (last - first) / 2)

    def scroll_wheel(self, delta):
        if not delta or not self._bar_shown:
            return False
        steps = -int(delta / 120 * WHEEL_LINES) or (-1 if delta > 0 else 1)
        self._canvas.yview_scroll(steps, "units")
        return True

    def pack(self, **opts):
        self._outer.pack(**opts)

    pack_configure = pack

    def pack_forget(self):
        self._outer.pack_forget()

    def destroy(self):
        if self._dying:
            tk.Frame.destroy(self)
            return
        self._dying = True
        self._outer.destroy()


class Scale(tk.Scale):
    def __init__(self, parent, **opts):
        accent = opts.pop("accent", None)
        if accent:
            opts.setdefault("activebackground", accent)
        super().__init__(parent, **opts)


class Bitmap(tk.PhotoImage):
    """Кадр экрана из RGB."""

    def __init__(self, w, h, rgb):
        super().__init__(data=b"P6 %d %d 255 " % (w, h) + bytes(rgb),
                         format="ppm")

    def copy_from(self, other, x, y):
        self.tk.call(self, "copy", other, "-to", x, y)

    def get(self, x, y):
        value = super().get(x, y)
        if isinstance(value, str):
            value = value.split()
        return tuple(int(v) for v in value)


class JournalView(tk.Frame):
    """Список записей: время и текст. Одно текстовое поле на все строки."""

    def __init__(self, parent, rows, timestamp_format="%d.%m.%Y %H:%M",
                 **opts):
        bg = opts.pop("bg", "#1b2129")
        fg = opts.pop("fg", "#e8ecf1")
        font = opts.pop("font", ("Segoe UI", 10))
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self.text = tk.Text(self, bg=bg, fg=fg, font=font, bd=0,
                            highlightthickness=0, wrap="word", padx=12,
                            pady=6, cursor="arrow", height=8)
        bar = tk.Scrollbar(self, orient="vertical",
                           command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        stamp_width = tk.font.Font(font=font).measure("00.00.0000 00:00") + 16
        self.text.tag_configure("row", tabs=(stamp_width,),
                                lmargin2=stamp_width, spacing1=8, spacing3=8)
        self.text.tag_configure("stamp", foreground="#88929e")
        self.set_rows(rows, timestamp_format)

    def set_rows(self, rows, timestamp_format="%H:%M:%S"):
        text = self.text
        text.configure(state="normal")
        text.delete("1.0", "end")
        for ts, message in rows:
            stamp = time.strftime(timestamp_format, time.localtime(ts))
            text.insert("end", stamp, ("row", "stamp"))
            text.insert("end", "\t" + str(message) + "\n", ("row",))
        text.configure(state="disabled")


class Menu(tk.Menu):
    def add_command(self, label=None, command=None, **opts):
        if label is not None:
            opts["label"] = label
        if command is not None:
            opts["command"] = command
        super().add_command(**opts)

    def popup(self, x, y):
        try:
            self.tk_popup(int(x), int(y))
        except tk.TclError:
            pass                        # окно закрылось, пока меню было открыто
        finally:
            try:
                self.grab_release()
            except tk.TclError:
                pass



# Диалоги. Окно сообщения, привязанное к скрытому главному окну, невидимо,
# но ждёт ответа и останавливает программу. Поэтому владелец - видимое окно.

def _viewable(widget):
    try:
        return bool(widget.winfo_exists() and widget.winfo_viewable())
    except tk.TclError:
        return False


def _toplevels(widget):
    for child in widget.winfo_children():
        if isinstance(child, tk.Toplevel):
            yield child
        yield from _toplevels(child)


def _owner():
    """(окно-владелец, временное окно или None)."""
    root = _root
    if root is None:
        return None, None
    try:
        focus = root.focus_get()
    except (KeyError, tk.TclError):
        focus = None
    if focus is not None and _viewable(focus.winfo_toplevel()):
        return focus.winfo_toplevel(), None
    for top in reversed(list(_toplevels(root))):
        if _viewable(top):
            return top, None
    if _viewable(root):
        return root, None
    temp = tk.Toplevel(root)            # программа в трее - поверх всех окон
    temp.overrideredirect(True)
    temp.attributes("-topmost", True)
    temp.geometry(f"1x1+{root.winfo_screenwidth() // 2}"
                  f"+{root.winfo_screenheight() // 3}")
    temp.update_idletasks()
    return temp, temp


class _Dialogs:
    def __init__(self, module):
        self._module = module

    def __getattr__(self, name):
        function = getattr(self._module, name)
        if not callable(function):
            return function

        def call(*args, **opts):
            temp = None
            if opts.get("parent") is None or not _viewable(opts["parent"]):
                opts["parent"], temp = _owner()
            try:
                return function(*args, **opts)
            finally:
                if temp is not None:
                    temp.destroy()
        return call


messagebox = _Dialogs(_tk_messagebox)
filedialog = _Dialogs(_tk_filedialog)
simpledialog = _Dialogs(_tk_simpledialog)
