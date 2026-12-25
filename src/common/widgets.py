"""Элементы интерфейса и смена экранов главного окна."""

import time
from src.common import ui

from src.common import state
from src.common.config import ACCENT, ACCENT_DIM, ACCENT_HOVER, APP_NAME, APP_VERSION, BG, BORDER, CARD, CARD_HOVER, DANGER, DANGER_DIM, DEVELOPER, FONT, INPUT_BG, MUTED, ON_ACCENT, ROLE_NAMES, SIDEBAR, TEXT, WARN, WARN_DIM


main_frame = None
screen_name = ""            # какой экран сейчас открыт
last_activity = 0.0         # последнее действие мыши/клавиатуры в окне
_window_size = None
_wheel_owner = None         # список, который сейчас крутится колесом

PAGE_SIZE = (960, 640)      # окно панели управления
SIDEBAR_WIDTH = 210


def touch(_event=None):
    global last_activity
    last_activity = time.monotonic()


def lbl(parent, text, size=10, color=TEXT, bold=False, **kw):
    opts = dict(anchor="w", justify="left", bd=0, highlightthickness=0)
    opts.update(kw)
    return ui.Label(parent, text=text,
                    font=(FONT, size, "bold" if bold else "normal"),
                    bg=parent.cget("bg"), fg=color, **opts)


# цвет фона, текста; цвет фона и текста при наведении
BUTTON_STYLES = {
    "primary": (ACCENT, ON_ACCENT, ACCENT_HOVER, ON_ACCENT),
    "secondary": (CARD_HOVER, TEXT, BORDER, TEXT),
    "danger": (DANGER_DIM, DANGER, DANGER, "#ffffff"),
    "ghost": (None, MUTED, CARD_HOVER, TEXT),
}


def make_button(parent, text, command, kind="primary", small=False, **kw):
    bg, fg, hover_bg, hover_fg = BUTTON_STYLES[kind]
    bg = bg or parent.cget("bg")
    button = ui.Button(
        parent, text=text, command=command,
        font=(FONT, 10 if small else 11,
              "normal" if kind == "ghost" else "bold"),
        bg=bg, fg=fg, activebackground=hover_bg, activeforeground=hover_fg,
        relief="flat", bd=0, highlightthickness=0, cursor="hand2",
        padx=12 if small else 18, pady=4 if small else 8, **kw)
    button.bind("<Enter>", lambda e: button.configure(bg=hover_bg,
                                                      fg=hover_fg))
    button.bind("<Leave>", lambda e: button.configure(bg=bg, fg=fg))
    return button


def make_entry(parent, variable=None, show=None):
    return ui.Entry(parent, textvariable=variable, show=show,
                    font=(FONT, 12), bg=INPUT_BG, fg=TEXT,
                    insertbackground=TEXT, relief="flat", bd=0,
                    highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT)


def plain(parent):
    return ui.Frame(parent, bg=parent.cget("bg"), bd=0, highlightthickness=0)


def card(parent, pad=18, bg=CARD, border=BORDER):
    return ui.Frame(parent, bg=bg, bd=0, padx=pad, pady=pad,
                    highlightthickness=1, highlightbackground=border,
                    highlightcolor=border)


# цвет фона, текста
BADGE_STYLES = {"on": (ACCENT_DIM, ACCENT), "off": (CARD_HOVER, MUTED),
                "danger": (DANGER_DIM, DANGER), "warn": (WARN_DIM, WARN)}


def badge(parent, text, kind="off", width=None):
    """width - ширина в символах."""
    bg, fg = BADGE_STYLES[kind]
    return ui.Label(parent, text=text, font=(FONT, 9, "bold"), bg=bg, fg=fg,
                    padx=8, pady=2, bd=0, width=width or 0)


def bind_click(widget, command):
    """Клик по рамке и по всему, что в ней лежит."""
    widget.bind("<Button-1>", lambda e: command())
    widget.configure(cursor="hand2")
    for child in widget.winfo_children():
        if not isinstance(child, (ui.Button, ui.Entry)):
            bind_click(child, command)


class Switch(ui.Canvas):
    """Переключатель-ползунок. command(новое_состояние)."""

    WIDTH, HEIGHT = 42, 22

    def __init__(self, parent, on, command=None, enabled=True):
        super().__init__(parent, width=self.WIDTH, height=self.HEIGHT,
                         bg=parent.cget("bg"), bd=0, highlightthickness=0,
                         cursor="hand2" if enabled else "")
        self.on, self.command, self.enabled = on, command, enabled
        self.draw()
        if enabled:
            self.bind("<Button-1>", self.click)

    def draw(self):
        self.delete("all")
        w, h = self.WIDTH - 1, self.HEIGHT - 1
        if self.enabled:
            track = ACCENT if self.on else BORDER
        else:
            track = ACCENT_DIM if self.on else CARD_HOVER
        self.create_oval(0, 0, h, h, fill=track, outline=track)
        self.create_oval(w - h, 0, w, h, fill=track, outline=track)
        self.create_rectangle(h / 2, 0, w - h / 2, h, fill=track,
                              outline=track)
        x = w - h / 2 if self.on else h / 2
        self.create_oval(x - h / 2 + 3, 3, x + h / 2 - 3, h - 3,
                         fill="#ffffff" if self.enabled else MUTED,
                         outline="")

    def click(self, _event=None):
        previous = self.on
        self.on = not self.on
        self.draw()
        if self.command:
            try:
                self.command(self.on)
            except Exception:
                self.on = previous
                self.draw()
                raise


class CheckBox(ui.Canvas):
    """Галочка выбора. command(новое_состояние)."""

    SIZE = 18

    def __init__(self, parent, on, command=None):
        super().__init__(parent, width=self.SIZE, height=self.SIZE,
                         bg=parent.cget("bg"), bd=0, highlightthickness=0,
                         cursor="hand2")
        self.on, self.command = on, command
        self.draw()
        self.bind("<Button-1>", self.click)

    def draw(self):
        self.delete("all")
        s = self.SIZE - 1
        if self.on:
            self.create_rectangle(1, 1, s, s, fill=ACCENT, outline=ACCENT)
            self.create_line(4, 9, 8, 13, 14, 5, fill=ON_ACCENT, width=2)
        else:
            self.create_rectangle(1, 1, s, s, outline=MUTED, width=2)

    def click(self, _event=None):
        self.on = not self.on
        self.draw()
        if self.command:
            self.command(self.on)


def toggle_row(parent, title, description, is_on, command, wrap=460,
               note=None):
    """Строка настройки; command(on) получает новое состояние."""
    row = plain(parent)
    row.pack(fill="x", pady=7)
    Switch(row, is_on, command).pack(side="right", padx=(16, 0))
    if note:
        badge(row, *note).pack(side="right")
    text = plain(row)
    text.pack(side="left", fill="x", expand=True)
    lbl(text, title, 10, bold=True).pack(anchor="w")
    if description:
        lbl(text, description, 9, MUTED, wraplength=wrap).pack(anchor="w")
    return row


def option_card(parent, title, description, selected, command, wrap=520):
    """Карточка-вариант: выбранная подсвечена, клик выбирает."""
    box = card(parent, 14, ACCENT_DIM if selected else CARD,
               ACCENT if selected else BORDER)
    box.pack(fill="x", pady=5)
    dot = ui.Canvas(box, width=18, height=18, bg=box.cget("bg"), bd=0,
                    highlightthickness=0)
    dot.create_oval(1, 1, 17, 17, outline=ACCENT if selected else MUTED,
                    width=2)
    if selected:
        dot.create_oval(6, 6, 12, 12, fill=ACCENT, outline=ACCENT)
    dot.pack(side="left", anchor="n", padx=(0, 12), pady=2)
    text = plain(box)
    text.pack(side="left", fill="x", expand=True)
    lbl(text, title, 10, bold=True).pack(anchor="w")
    lbl(text, description, 9, MUTED, wraplength=wrap).pack(anchor="w",
                                                           pady=(2, 0))
    bind_click(box, command)
    return box


def shield_logo(parent, size, color=ACCENT, bg=None):
    """Щит с замком - как на иконке программы."""
    c = ui.Canvas(parent, width=size, height=size, bd=0,
                  highlightthickness=0, bg=bg or parent.cget("bg"))

    def p(u, v):
        return u * size, v * size

    c.create_polygon(*p(.50, .02), *p(.50, .02), *p(.92, .17),
                     *p(.92, .17), *p(.92, .45), *p(.92, .79),
                     *p(.50, .98), *p(.50, .98), *p(.08, .79),
                     *p(.08, .45), *p(.08, .17), *p(.08, .17),
                     smooth=True, fill=color, outline="")
    lock = "#ffffff"
    width = max(2, round(size * .065))
    c.create_arc(*p(.37, .23), *p(.63, .49), start=0, extent=180,
                 style="arc", outline=lock, width=width)
    for x in (.37, .63):
        c.create_line(*p(x, .36), *p(x, .49), fill=lock, width=width)
    c.create_polygon(*p(.29, .44), *p(.50, .44), *p(.71, .44),
                     *p(.71, .56), *p(.71, .69), *p(.50, .69),
                     *p(.29, .69), *p(.29, .56), smooth=True,
                     fill=lock, outline="")
    c.create_line(*p(.50, .55), *p(.50, .60), fill=color,
                  width=max(2, round(size * .05)), capstyle="round")
    return c


def scroll_area(parent):
    """Область с прокруткой. Возвращает рамку для строк."""
    outer = ui.ScrolledFrame(parent, bg=parent.cget("bg"))
    outer.pack(fill="both", expand=True)
    return outer


_shown_frame = None         # экран, который сейчас на виду
_swap_job = None


def _swap_frames():
    global _shown_frame, _swap_job
    _swap_job = None
    if main_frame is None or main_frame is _shown_frame:
        return
    with ui.frozen(state.root):
        main_frame.pack(fill="both", expand=True)
        if _shown_frame is not None:
            _shown_frame.destroy()
    _shown_frame = main_frame


def _reset_window(name, title, width, height, show):
    global main_frame, screen_name, _window_size, _swap_job, _shell
    _shell = None
    screen_name = name
    touch()
    if main_frame is not None and main_frame is not _shown_frame:
        main_frame.destroy()

    root = state.root
    root.title(f"{APP_NAME} - {title}")
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w, h = min(width, sw - 20), min(height, sh - 60)
    if _window_size != (w, h):
        _window_size = (w, h)
        root.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
    root.minsize(min(w, 420), min(h, 380))

    # Новый экран подменяет старый, когда готов
    main_frame = ui.Frame(root, bg=BG, bd=0, highlightthickness=0)
    if _swap_job is None:
        _swap_job = root.after_idle(_swap_frames)
    if show:
        root.deiconify()
        root.lift()
        root.focus_force()
    return main_frame


def open_screen(title, subtitle, width, height, show=True):
    """Отдельное окно с карточкой по центру."""
    frame = _reset_window(title, title, width, height, show)
    state.root.resizable(False, False)  # окно входа и мастера - фиксированное
    head = plain(frame)
    head.pack(pady=(26, 14))
    shield_logo(head, 46).pack()
    lbl(head, APP_NAME, 15, bold=True, anchor="center").pack(pady=(8, 0))
    lbl(head, subtitle, 9, MUTED, anchor="center").pack()
    body = card(frame, 24)
    body.pack(fill="both", expand=True, padx=30, pady=(0, 26))
    return body


_shell = None               # постоянная оболочка панели: меню + место
_content_job = None         # отложенная подмена правой части


def _style_nav(page, active):
    row, bar, label = _shell["nav"][page]
    bg = CARD if active else SIDEBAR
    for w in (row, label):
        w.configure(bg=bg)
    bar.configure(bg=ACCENT if active else bg)
    label.configure(fg=TEXT if active else MUTED,
                    font=(FONT, 10, "bold" if active else "normal"))


def nav_item(parent, page, text, command):
    row = ui.Frame(parent, bg=SIDEBAR, bd=0, highlightthickness=0)
    row.pack(fill="x", padx=10, pady=1)
    bar = ui.Frame(row, bg=SIDEBAR, width=3)
    bar.pack(side="left", fill="y")
    label = lbl(row, text, 10, MUTED, padx=14, pady=9)
    label.pack(side="left", fill="x", expand=True)
    parts = (row, bar, label)

    def hover(on):
        if _shell and _shell["active"] == page:
            return                      # выбранный пункт не подсвечиваем
        for w in parts:
            w.configure(bg=CARD_HOVER if on else SIDEBAR)
    for w in parts:
        w.bind("<Enter>", lambda e: hover(True))
        w.bind("<Leave>", lambda e: hover(False))
    bind_click(row, command)
    return parts


def _build_shell(nav, footer, show):
    """Меню строится один раз, меняется только правая часть."""
    global _shell
    frame = _reset_window("", APP_NAME, *PAGE_SIZE, show)
    state.root.resizable(True, True)
    side = ui.Frame(frame, bg=SIDEBAR, width=SIDEBAR_WIDTH, bd=0,
                    highlightthickness=0)
    side.pack(side="left", fill="y")
    side.pack_propagate(False)
    brand = plain(side)
    brand.pack(fill="x", padx=18, pady=(22, 22))
    shield_logo(brand, 32).pack(side="left")
    names = plain(brand)
    names.pack(side="left", padx=(10, 0))
    lbl(names, APP_NAME, 11, bold=True).pack(anchor="w")
    lbl(names, f"{APP_VERSION}, {ROLE_NAMES[state.ROLE]}", 9,
        MUTED).pack(anchor="w")
    items = {}
    for page, text, command in nav:
        items[page] = nav_item(side, page, text, command)

    bottom = plain(side)
    bottom.pack(side="bottom", fill="x", padx=10, pady=14)
    for text, command in footer:
        make_button(bottom, text, command, "ghost", anchor="w").pack(
            fill="x", pady=1)
    lbl(bottom, "Открыть: Ctrl+Shift+F12", 9, MUTED, padx=18).pack(
        anchor="w", pady=(10, 0))
    lbl(bottom, "Разработчик:\n" + DEVELOPER, 9, MUTED, padx=18).pack(
        anchor="w", pady=(2, 0))

    ui.Frame(frame, bg=BORDER, width=1).pack(side="left", fill="y")
    holder = plain(frame)
    holder.pack(side="left", fill="both", expand=True)
    _shell = {"frame": frame, "nav": items, "holder": holder,
              "content": None, "pending": None, "active": None,
              "key": [(p, t) for p, t, _ in nav] + [t for t, _ in footer]}


def _shell_alive(nav, footer):
    key = [(p, t) for p, t, _ in nav] + [t for t, _ in footer]
    return (_shell is not None and _shell["key"] == key
            and _shell["frame"] is main_frame
            and _shell["frame"].winfo_exists())


def _swap_content():
    global _content_job
    _content_job = None
    new = _shell and _shell["pending"]
    if not new:
        return
    with ui.frozen(state.root):
        styled, active = _shell.get("styled"), _shell["active"]
        if styled != active:
            if styled in _shell["nav"]:
                _style_nav(styled, False)
            if active in _shell["nav"]:
                _style_nav(active, True)
            _shell["styled"] = active
        new.pack(fill="both", expand=True, padx=28, pady=(22, 20))
        if _shell["content"] is not None:
            _shell["content"].destroy()
    _shell["content"], _shell["pending"] = new, None


def open_page(name, heading, subtitle, nav, footer, show=True):
    """nav - [(экран, пункт, функция)], footer - [(текст, функция)]."""
    global screen_name, _content_job
    navigating = screen_name != name
    if not _shell_alive(nav, footer):
        _build_shell(nav, footer, show)
    screen_name = name
    if navigating:
        touch()
    state.root.title(f"{APP_NAME} - {heading}")
    _shell["active"] = name             # подсветка меню - вместе со страницей

    if _shell["pending"] is not None:
        _shell["pending"].destroy()     # построили, но не успели показать
    content = plain(_shell["holder"])
    _shell["pending"] = content
    if _content_job is None:
        _content_job = state.root.after_idle(_swap_content)
    lbl(content, heading, 18, bold=True).pack(anchor="w")
    if subtitle:
        lbl(content, subtitle, 10, MUTED, wraplength=620).pack(
            anchor="w", pady=(2, 14))
    return content


def radio_group(parent, options, current, on_pick, wrap=520):
    holder = plain(parent)
    holder.pack(fill="x")
    chosen = {"value": current}

    def draw():
        old = holder.winfo_children()
        inner = plain(holder)
        items = options() if callable(options) else options
        for value, title, text in items:
            option_card(inner, title, text or " ", value == chosen["value"],
                        lambda v=value: pick(v), wrap=wrap)
        inner.pack(fill="x")            # новое сначала готово, потом старое
        for child in old:
            child.destroy()

    def pick(value):
        if value != chosen["value"] and on_pick(value):
            chosen["value"] = value
            with ui.frozen(holder.winfo_toplevel()):
                draw()

    draw()
    return holder


def tooltip(widget, text):
    """Подсказка при наведении. text - строка или функция без аргументов,
    пустая строка - подсказки нет."""
    tip = {"win": None}

    def show(_event=None):
        shown = text() if callable(text) else text
        if tip["win"] is not None or not shown:
            return
        win = ui.Toplevel(widget)
        win.wm_overrideredirect(True)
        win.attributes("-topmost", True)
        ui.Label(win, text=shown, bg=CARD, fg=TEXT, font=(FONT, 9),
                 padx=8, pady=4, highlightthickness=1,
                 highlightbackground=BORDER, wraplength=360,
                 justify="left").pack()
        win.geometry(f"+{widget.winfo_rootx()}"
                     f"+{widget.winfo_rooty() + widget.winfo_height() + 4}")
        tip["win"] = win

    def hide(_event=None):
        if tip["win"] is not None:
            tip["win"].destroy()
            tip["win"] = None
    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<Destroy>", hide, add="+")
    return widget


def dark_menu(parent=None):
    return ui.Menu(parent or state.root, tearoff=0, bg=CARD, fg=TEXT,
                   activebackground=ACCENT, activeforeground=BG, bd=0,
                   relief="flat", disabledforeground=MUTED,
                   font=(FONT, 10))


_toasts = []


def toast(text, seconds=8):
    win = ui.Toplevel(state.root)
    win.wm_overrideredirect(True)
    win.attributes("-topmost", True)
    box = ui.Frame(win, bg=CARD, highlightthickness=1,
                   highlightbackground=ACCENT, padx=14, pady=10)
    box.pack()
    ui.Label(box, text=APP_NAME, bg=CARD, fg=ACCENT,
             font=(FONT, 9, "bold")).pack(anchor="w")
    ui.Label(box, text=text, bg=CARD, fg=TEXT, font=(FONT, 10),
             wraplength=320, justify="left").pack(anchor="w")
    _toasts.append(win)

    def close(_event=None):
        if win in _toasts:
            _toasts.remove(win)
            win.destroy()
            place()
    for w in [win, box] + list(box.winfo_children()):
        w.bind("<Button-1>", close)
    win.after(seconds * 1000, close)
    place()


def place():
    """Уведомления столбиком снизу вверх."""
    y = state.root.winfo_screenheight() - 60
    for win in reversed(_toasts):
        win.update_idletasks()
        y -= win.winfo_height() + 8
        x = state.root.winfo_screenwidth() - win.winfo_width() - 16
        win.geometry(f"+{x}+{y}")
