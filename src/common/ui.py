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


class ThinScrollbar(tk.Canvas):
    """Тонкая тёмная полоса прокрутки. Место под неё занято всегда:
    содержимое не сдвигается, когда она появляется."""

    WIDTH = 8
    COLOR, ACTIVE = "#3a4654", "#55647a"
    SHORTEST = 24               # чтобы за короткую полосу можно было взяться

    def __init__(self, parent, view, **opts):
        """view - прокручиваемый элемент с методами yview и yview_moveto."""
        opts.setdefault("bg", parent.cget("bg"))
        super().__init__(parent, width=self.WIDTH, bd=0,
                         highlightthickness=0, **opts)
        self._view, self._range, self._grab = view, (0.0, 1.0), 0
        self._color = self.COLOR
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Enter>", lambda e: self._paint(self.ACTIVE))
        self.bind("<Leave>", lambda e: self._paint(self.COLOR))
        self.bind("<Configure>", lambda e: self._draw())
        view.configure(yscrollcommand=self.set)

    @property
    def needed(self):
        low, high = self._range
        return low > 0 or high < 1

    def set(self, low, high):
        self._range = (float(low), float(high))
        self._draw()

    def _paint(self, color):
        self._color = color
        self._draw()

    def _thumb(self):
        """Верх, высота ползунка и высота всей полосы."""
        full = max(1, self.winfo_height())
        low, high = self._range
        size = min(full, max(self.SHORTEST, (high - low) * full))
        hidden = 1 - (high - low)
        top = low / hidden * (full - size) if hidden > 0 else 0
        return top, size, full

    def _draw(self):
        self.delete("all")
        if self.needed:
            top, size, _ = self._thumb()
            self.create_rectangle(1, top, self.WIDTH - 1, top + size,
                                  fill=self._color, outline="")

    def _press(self, event):
        top, size, _ = self._thumb()
        # Мимо ползунка - ползунок встаёт под курсор
        self._grab = (event.y - top if top <= event.y <= top + size
                      else size / 2)
        self._drag(event)

    def _drag(self, event):
        if not self.needed:
            return
        _, size, full = self._thumb()
        low, high = self._range
        place = (event.y - self._grab) / max(1, full - size)
        self._view.yview_moveto(max(0, min(1, place)) * (1 - (high - low)))


class ScrolledFrame(tk.Frame):
    """Рамка для строк с вертикальной прокруткой. Строки кладутся прямо в
    неё, а pack/destroy относятся к внешней рамке."""

    def __init__(self, parent, **opts):
        bg = opts.get("bg") or parent.cget("bg")
        self._outer = tk.Frame(parent, bg=bg, bd=0, highlightthickness=0)
        self._canvas = tk.Canvas(self._outer, bg=bg, bd=0,
                                 highlightthickness=0, yscrollincrement=16)
        self._bar = ThinScrollbar(self._outer, self._canvas)
        self._bar.pack(side="right", fill="y", padx=(4, 0))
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

    def scroll_wheel(self, delta):
        if not delta or not self._bar.needed:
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
    """Список записей: (время, текст) или (время, текст, вид). Одно текстовое
    поле на все строки. styles - вид -> оформление строки."""

    def __init__(self, parent, rows, timestamp_format="%d.%m.%Y %H:%M",
                 styles=None, **opts):
        bg = opts.pop("bg", "#1b2129")
        fg = opts.pop("fg", "#e8ecf1")
        font = opts.pop("font", ("Segoe UI", 10))
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self.text = tk.Text(self, bg=bg, fg=fg, font=font, bd=0,
                            highlightthickness=0, wrap="word", padx=12,
                            pady=6, cursor="arrow", height=8)
        ThinScrollbar(self, self.text).pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        sample = time.strftime(timestamp_format, time.localtime(0))
        stamp_width = tk.font.Font(font=font).measure(sample) + 16
        self.text.tag_configure("row", tabs=(stamp_width,),
                                lmargin2=stamp_width, spacing1=8, spacing3=8)
        self.text.tag_configure("stamp", foreground="#a3adba")
        for name, style in (styles or {}).items():
            self.text.tag_configure(name, **style)
        self._format = timestamp_format
        self.set_rows(rows)

    def set_rows(self, rows, empty=""):
        """empty - что показать, если записей нет."""
        text = self.text
        text.configure(state="normal")
        text.delete("1.0", "end")
        parts = []
        for ts, message, *kind in rows:
            stamp = time.strftime(self._format, time.localtime(ts))
            parts += (stamp, ("row", "stamp", *kind),
                      f"\t{message}\n", ("row", *kind))
        if not parts:
            parts = [empty, ("stamp",)]
        text.insert("end", *parts)      # одной вставкой: строк тысячи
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
