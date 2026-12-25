"""Экраны класса: миниатюры и трансляция с управлением.

Каждый экран - постоянный поток screen_stream: ученик сам присылает
изменения, окно только показывает их. Плитки - в screen_tile.
"""

import time
from src.common import ui
from src.common.ui import messagebox

from src.admin import peers
from src.admin.screen_tile import Tile
from src.common import network
from src.common import screen_stream
from src.common import screens
from src.common import state
from src.common.config import (
    ACCENT, ACCENT_DIM, APP_NAME, BG, BORDER, DANGER, FONT, INPUT_BG, MUTED,
    PRIVATE_SCREENS, SIDEBAR, TEXT, WARN,
)
from src.common.widgets import lbl, make_button, plain

MIN_TILE, MAX_TILE = 120, 900
PAINT_MS = 10                   # окно забирает кадры из сети
GRID_PAINT_MS = 30
PAINT_SLICE_SEC = 0.012         # сколько за раз рисовать плитки
RECONNECT_SEC = 2               # пауза перед повторным подключением
VIEW_FPS = 30
RESIZE_DELAY_MS = 150           # размер окна меняют - кадр просим после

_grid = None


def number_entry(parent, value, width=5):
    var = ui.StringVar(value=str(value))
    entry = ui.Entry(parent, textvariable=var, width=width, bg=INPUT_BG,
                     fg=TEXT, insertbackground=TEXT, relief="flat",
                     highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=ACCENT, font=(FONT, 10), justify="center")
    return entry, var


def read_number(var, low, high, default):
    try:
        return max(low, min(high, int(float(var.get().replace(",", ".")))))
    except ValueError:
        return default


class Grid:
    """Экраны класса: группы "В сети" и "Нет связи", справа - режим,
    снизу - масштаб. Двойной щелчок по экрану выполняет выбранный режим."""

    GAP = 12                    # между плитками
    HEAD_H = 34
    PAD = 14
    SYNC_MS = 1000              # сверка списка ПК с реестром

    def __init__(self):
        self.win = ui.Toplevel(state.root)
        self.win.title(f"{APP_NAME} - экраны класса")
        self.win.configure(bg=BG)
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        w, h = min(1280, sw - 60), min(800, sh - 100)
        self.win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        self.win.minsize(720, 480)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.alive = True
        self.tiles = {}                 # ID -> плитка
        self.groups = {"online": [], "offline": []}     # ID по имени
        self.selection = set()
        self.collapsed = set()
        self.mode = state.S.get("screens_mode", "view")
        if self.mode not in {m[0] for m in MODES if m[0]}:
            self.mode = "view"
        self.layout_job = self.paint_job = self.sync_job = None
        self.image_w = self.image_h = 0
        self.shape = 0.0                # пропорции текущей раскладки
        self.drawn = None               # размер картинок на экране
        self.turn = 0                   # с какой плитки рисовать дальше

        self.build_top()
        self.build_bottom()
        body = plain(self.win)
        body.pack(fill="both", expand=True)
        self.build_modes(body)
        ui.Frame(body, bg=BORDER, width=1).pack(side="right", fill="y")
        self.track = ui.Canvas(body, width=8, bg=BG, highlightthickness=0)
        self.track.pack(side="right", fill="y", padx=(0, 4))
        self.track.bind("<Button-1>", self.track_click)
        self.track.bind("<B1-Motion>", self.track_click)
        self.canvas = ui.Canvas(body, bg=BG, highlightthickness=0,
                                yscrollincrement=20,
                                yscrollcommand=self.track_set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.schedule_layout())
        self.canvas.bind("<Button-1>", lambda e: self.clear_selection())
        self.win.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(
            -3 if e.delta > 0 else 3, "units"))
        self.win.bind("<Control-a>", self.select_all)
        self.sync()
        self.schedule_layout()
        self.paint()

    def build_top(self):
        top = ui.Frame(self.win, bg=SIDEBAR, bd=0, highlightthickness=0)
        top.pack(side="top", fill="x")
        inner = ui.Frame(top, bg=SIDEBAR)
        inner.pack(fill="x", padx=12, pady=8)
        make_button(inner, "Обновить список", self.rescan, "secondary",
                    small=True).pack(side="left")
        make_button(inner, "Выбрать все", self.select_all, "ghost",
                    small=True).pack(side="left", padx=(6, 0))
        lbl(inner, "Кадр не реже чем раз в", 9, MUTED).pack(
            side="left", padx=(18, 6))
        self.entry, self.interval = number_entry(
            inner, state.S.get("screens_interval", "0.5"))
        self.entry.pack(side="left", ipady=2)
        for seq in ("<Return>", "<Escape>", "<FocusOut>"):
            self.entry.bind(seq, self.interval_done)
        lbl(inner, "с", 9, MUTED).pack(side="left", padx=(4, 0))
        self.demo_bar = ui.Frame(inner, bg=SIDEBAR)
        self.demo_text = lbl(self.demo_bar, "", 10, ACCENT, bold=True)
        self.demo_text.pack(side="left", padx=(0, 10))
        make_button(self.demo_bar, "Остановить демонстрацию", self.stop_demo,
                    "danger", small=True).pack(side="left")
        ui.Frame(self.win, bg=BORDER, height=1).pack(side="top", fill="x")

    def build_bottom(self):
        bottom = ui.Frame(self.win, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x")
        ui.Frame(self.win, bg=BORDER, height=1).pack(side="bottom", fill="x")
        self.status = lbl(bottom, "", 9, MUTED)
        self.status.pack(side="left", padx=12, pady=6)
        self.width = ui.IntVar(value=read_number(ui.StringVar(
            value=state.S.get("screens_width", "260")), MIN_TILE, MAX_TILE,
            260))
        ui.Scale(bottom, from_=MIN_TILE, to=MAX_TILE, orient="horizontal",
                 variable=self.width, showvalue=False, length=180,
                 width=8, sliderlength=18, bg=ACCENT,
                 fg=TEXT, troughcolor=BORDER, highlightthickness=0,
                 activebackground=ACCENT, sliderrelief="flat", bd=0,
                 command=lambda _: self.schedule_layout()).pack(
            side="right", padx=(4, 12), pady=4)
        lbl(bottom, "Масштаб", 9, MUTED).pack(side="right")

    def build_modes(self, parent):
        side = ui.Frame(parent, bg=SIDEBAR, width=210, bd=0,
                        highlightthickness=0)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        lbl(side, "Режим", 11, bold=True).pack(anchor="w", padx=14,
                                               pady=(12, 8))
        self.mode_rows = {}
        for key, title, _ in MODES:
            if key is None:
                ui.Frame(side, bg=BORDER, height=1).pack(fill="x", padx=12,
                                                         pady=6)
                continue
            row = ui.Frame(side, bg=SIDEBAR, cursor="hand2")
            row.pack(fill="x", padx=8, pady=1)
            icon = ui.Canvas(row, width=24, height=24, bg=SIDEBAR,
                             highlightthickness=0, cursor="hand2")
            icon.pack(side="left", padx=(8, 8), pady=6)
            draw_icon(icon, key)
            text = lbl(row, title, 10, cursor="hand2")
            text.pack(side="left", fill="x", expand=True)
            for w in (row, icon, text):
                w.bind("<Button-1>", lambda e, k=key: self.set_mode(k))
            self.mode_rows[key] = (row, icon, text)
        self.paint_modes()

    def paint_modes(self):
        for key, (row, icon, text) in self.mode_rows.items():
            on = key == self.mode
            bg = ACCENT_DIM if on else SIDEBAR
            for w in (row, icon, text):
                w.configure(bg=bg)
            text.configure(fg=TEXT if on else MUTED,
                           font=(FONT, 10, "bold" if on else "normal"))

    def set_mode(self, key):
        self.mode = key
        state.S.set("screens_mode", key)
        self.paint_modes()
        self.update_status()

    def update_demo(self):
        from src.admin import demo
        text = demo.status()
        if text:
            self.demo_text.configure(text=text)
            if not self.demo_bar.winfo_ismapped():
                self.demo_bar.pack(side="right")
        elif self.demo_bar.winfo_ismapped():
            self.demo_bar.pack_forget()

    def stop_demo(self):
        from src.admin import demo
        demo.stop()
        self.update_demo()

    def update_status(self):
        online = len(self.groups["online"])
        title = {m[0]: m[1] for m in MODES}.get(self.mode, "")
        text = (f"Всего: {len(self.tiles)}, в сети: {online}. "
                f"Режим: {title} - двойной щелчок по экрану, "
                "Ctrl+щелчок - выбрать несколько.")
        if self.selection:
            text += f" Выбрано: {len(self.selection)}."
        if self.status.cget("text") != text:
            self.status.configure(text=text)

    @staticmethod
    def rescan():
        from src.admin import classroom
        classroom.scan()

    def sync(self):
        """Сверить плитки с реестром ПК; меняются только отличия."""
        self.sync_job = None
        if not self.alive:
            return
        now = time.monotonic()
        for tile in self.tiles.values():
            if tile.streaming(now):
                peers.touch(tile.ip)
        shown = {peers.peer_id(ip, peers.info_of(ip)):
                 (ip, peers.info_of(ip), True)
                 for ip in peers.compatible(peers.others())}
        for ip, record in peers.missing():
            shown.setdefault(record["id"], (ip, record, False))
        for identity in set(self.tiles) - set(shown):
            self.tiles.pop(identity).destroy()
        groups = {"online": [], "offline": []}
        self.selection &= {i for i, item in shown.items() if item[2]}
        for identity, (ip, info, online) in shown.items():
            if identity not in self.tiles:
                self.tiles[identity] = Tile(self.canvas, identity,
                                            self.click, self.act)
            self.tiles[identity].update(ip, info, online,
                                        identity in self.selection)
            groups["online" if online else "offline"].append(identity)
        if groups != self.groups:
            self.groups = groups
            self.layout()
        self.update_status()
        self.update_demo()
        self.sync_job = self.win.after(self.SYNC_MS, self.sync)

    def click(self, identity, event):
        if not self.tiles[identity].online:
            return "break"
        if event.state & 0x0004:        # Ctrl - добавить или убрать
            self.selection ^= {identity}
        else:
            self.selection = {identity}
        self.paint_selection()
        return "break"

    def clear_selection(self):
        if self.selection:
            self.selection.clear()
            self.paint_selection()

    def select(self, identities):
        self.selection = set(identities) & set(self.groups["online"])
        self.paint_selection()

    def select_all(self, _event=None):
        self.selection = set(self.groups["online"])
        self.paint_selection()

    def paint_selection(self):
        for identity, tile in self.tiles.items():
            tile.update(tile.ip, tile.info, tile.online,
                        identity in self.selection)
        self.update_status()

    def act(self, identity):
        """Двойной щелчок: выбранный режим."""
        from src.admin import (
            classroom, console_view, demo, files_view, remote, terminal_view,
        )
        tile = self.tiles[identity]
        if not tile.online:
            return "break"
        ip, info = tile.ip, tile.info
        if identity in self.selection and len(self.selection) > 1:
            picked = [self.tiles[i] for i in self.groups["online"]
                      if i in self.selection]
            chosen = [(t.ip, t.info) for t in picked]
        else:
            chosen = [(ip, info)]
        mode = self.mode
        if len(chosen) > 1 and mode == "terminal":
            need = "exec"               # одна команда сразу на несколько ПК
        else:
            need = NEEDS.get(mode)
        old = [i for i, pc in chosen if need and not network.supports(pc, need)]
        if old:
            names = ", ".join(pc.get("name", i) for i, pc in chosen
                              if i in old)
            messagebox.showwarning(
                APP_NAME, f"На этих ПК старая программа ученика, режим "
                          f"\"{dict((m[0], m[1]) for m in MODES)[mode]}\" "
                          f"там не работает:\n{names}\n\nОбновите программу "
                          "ученика: \"Класс\" - \"Ещё\" - \"Обновить "
                          "программу учеников\".", parent=self.win)
            chosen = [(i, pc) for i, pc in chosen if i not in old]
            if not chosen:
                return "break"
            ip, info = chosen[0]
        ips = [i for i, _ in chosen]
        if mode in ("view", "control"):
            View(ip, info.get("name", ip), mode == "control")
        elif mode == "files":
            files_view.open_files(chosen)
        elif mode == "terminal":
            if len(chosen) > 1:
                console_view.open_console(chosen)
            else:
                terminal_view.open_terminal(ip, info)
        elif mode == "message":
            text = ask_text(self.win, "Сообщение",
                            f"Текст для {_who(chosen)}:")
            if text:
                classroom.run_many(ips, "message", text=text)
        elif mode == "demo":
            demo.start(chosen)
            self.win.after(400, self.update_demo)
        elif mode in ("restart", "shutdown"):
            word = "Перезагрузить" if mode == "restart" else "Выключить"
            if messagebox.askyesno(APP_NAME, f"{word} {_who(chosen)}?\n\n"
                                   "Несохранённая работа учеников пропадёт.",
                                   icon="warning", default="no",
                                   parent=self.win):
                classroom.run_many(ips, "exec", kind=mode)
        elif mode == "settings":
            if self.main_window_ready():
                remote.open_editor(chosen)
        elif mode in ("lock", "unlock"):
            if mode == "lock" and len(ips) > 1 and not messagebox.askyesno(
                    APP_NAME, f"Заблокировать компьютеры ({len(ips)})?",
                    parent=self.win):
                return "break"
            classroom.run_many(ips, mode)
        elif mode == "journal":
            classroom.show_journal(ip, info)
        elif mode == "activity":
            classroom.show_activity(ip, info)
        return "break"

    def main_window_ready(self):
        """Настройки строятся в главном окне: вывести его вперёд. Если
        программа заблокирована простоем - сначала пароль."""
        from src.common import guard, widgets
        if widgets.screen_name not in PRIVATE_SCREENS:
            guard.open_main_window()
            messagebox.showinfo(APP_NAME, "Программа заблокирована: войдите "
                                          "паролем, затем повторите.",
                                parent=state.root)
            return False
        root = state.root
        root.deiconify()
        root.lift()
        root.focus_force()
        return True

    def interval_done(self, _event=None):
        value = self.seconds()
        self.interval.set(str(value))
        state.S.set("screens_interval", str(value))
        for tile in self.tiles.values():
            tile.set_rate(self.fps())
        if _event is not None and _event.type != ui.EventType.FocusOut:
            self.win.focus_set()            # курсор из поля убирается

    def seconds(self):
        try:
            return max(0.1, min(3600, float(self.interval.get().replace(",", "."))))
        except ValueError:
            return 0.5

    def fps(self):
        return 1 / self.seconds()

    def schedule_layout(self):
        if self.layout_job:
            self.win.after_cancel(self.layout_job)
        self.layout_job = self.win.after(60, self.layout)

    def aspect(self):
        """Пропорции картинки - как у большинства экранов класса."""
        counts = {}
        for tile in self.tiles.values():
            value = tile.aspect()
            if value:
                key = round(value, 2)
                counts[key] = counts.get(key, 0) + 1
        return max(counts, key=lambda k: (counts[k], k)) if counts else 16 / 9

    def layout(self):
        """Плитки заполняют ширину окна: ползунок задаёт примерный размер,
        число столбцов - сколько таких влезает. Группы друг под другом."""
        if self.layout_job:
            self.win.after_cancel(self.layout_job)
            self.layout_job = None
        if not self.alive:
            return
        if self.canvas.winfo_width() <= 1:      # окно ещё не показано
            self.schedule_layout()
            return
        wanted = self.width.get()
        state.S.set("screens_width", str(wanted))
        avail = max(200, self.canvas.winfo_width() - 2 * self.PAD)
        cols = max(1, round((avail + self.GAP) / (wanted + self.GAP)))
        tile_w = max(MIN_TILE, (avail - self.GAP * (cols - 1)) // cols)
        cols = max(1, min(cols, (avail + self.GAP) // (tile_w + self.GAP)))
        self.shape = round(self.aspect(), 2)
        self.image_w = tile_w - 12
        self.image_h = max(40, int(self.image_w / self.shape))
        if (self.image_w, self.image_h) != self.drawn:
            # Меняются все плитки: показать результат целиком
            self.drawn = (self.image_w, self.image_h)
            with ui.frozen(self.win):
                self._arrange(avail, cols, tile_w)
        else:
            self._arrange(avail, cols, tile_w)

    def _arrange(self, avail, cols, tile_w):
        for tile in self.tiles.values():
            if tile.resize(self.image_w, self.image_h):
                tile.set_rate(self.fps())
        self.canvas.update_idletasks()      # настоящая высота плиток
        self.canvas.delete("head")
        y = 8
        for group, title in (("online", "В сети"), ("offline", "Нет связи")):
            tiles = [self.tiles[i] for i in self.groups[group]]
            if not tiles and group == "offline":
                continue
            folded = group in self.collapsed
            self._heading(group, f"{'▸' if folded else '▾'}  {title}  "
                                 f"{len(tiles)}", y, avail)
            y += self.HEAD_H
            if folded:
                for tile in tiles:
                    tile.hide()
            else:
                row_h = max((tile.frame.winfo_reqheight() for tile in tiles),
                            default=0) + self.GAP
                for i, tile in enumerate(tiles):
                    tile.place(self.PAD + (i % cols) * (tile_w + self.GAP),
                               y + (i // cols) * row_h, tile_w)
                y += ((len(tiles) + cols - 1) // cols) * row_h
            y += 4
        self.canvas.configure(scrollregion=(0, 0, avail, y))

    def _heading(self, group, text, y, avail):
        self.canvas.create_text(
            self.PAD, y + 12, anchor="w", tags=("head", "h_" + group),
            text=text, fill=ACCENT if group == "online" else MUTED,
            font=(FONT, 10, "bold"))
        self.canvas.create_line(self.PAD, y + 26, self.PAD + avail, y + 26,
                                fill=BORDER, tags="head")
        self.canvas.tag_bind("h_" + group, "<Button-1>",
                             lambda e: self.fold(group))

    def track_set(self, low, high):
        low, high = float(low), float(high)
        t = self.track
        t.delete("all")
        if low <= 0 and high >= 1:
            return
        h = max(1, t.winfo_height())
        t.create_rectangle(1, low * h, 7, max(low * h + 20, high * h),
                           fill=BORDER, outline="")

    def track_click(self, event):
        h = max(1, self.track.winfo_height())
        first, last = self.canvas.yview()
        self.canvas.yview_moveto(event.y / h - (last - first) / 2)

    def fold(self, group):
        self.collapsed ^= {group}
        self.schedule_layout()
        return "break"

    def paint(self):
        """Кадры видимых плиток. Долгая перерисовка делится на части, чтобы
        окно не замирало; невидимые плитки кадров не просят. Свёрнутая
        группа "В сети" не транслируется."""
        self.paint_job = None
        if not self.alive:
            return
        now = time.monotonic()
        tiles = [self.tiles[i] for i in self.groups["online"]]
        if "online" in self.collapsed:
            for tile in tiles:
                tile.disconnect()
        elif self.drawn is not None:
            low = self.canvas.canvasy(0)
            high = low + self.canvas.winfo_height()
            visible = [t for t in tiles if t.bottom >= low and t.top <= high]
            self._paint_tiles(visible, now)
            if visible and round(self.aspect(), 2) != self.shape \
                    and self.layout_job is None:
                self.schedule_layout()
        self.paint_job = self.win.after(GRID_PAINT_MS, self.paint)

    def _paint_tiles(self, tiles, now):
        fps, count = self.fps(), len(tiles)
        for step in range(count):
            tiles[(self.turn + step) % count].poll(now, fps)
            if time.monotonic() - now > PAINT_SLICE_SEC:
                self.turn = (self.turn + step + 1) % count
                return
        self.turn = 0

    def close(self):
        global _grid
        self.alive = False
        for job in (self.layout_job, self.paint_job, self.sync_job):
            if job:
                self.win.after_cancel(job)
        for tile in self.tiles.values():
            tile.disconnect()
        from src.admin import demo
        demo.stop()                     # без окна её нечем остановить
        self.win.destroy()
        _grid = None


# Команда ученика, без которой режим не работает (старая версия)
NEEDS = {"view": screen_stream.COMMAND, "control": screen_stream.COMMAND,
         "demo": "demo_stream", "terminal": "terminal", "files": "file_put",
         "settings": "get_settings", "message": "message", "lock": "lock",
         "unlock": "unlock", "restart": "exec", "shutdown": "exec",
         "journal": "journal", "activity": "activity"}

# Режимы: ключ, название, групповой ли (None - разделитель)
MODES = [("control", "Управление", False), ("view", "Просмотр", False),
         ("demo", "Демонстрация", True),
         (None, "", False),
         ("terminal", "Терминал", False), ("files", "Файлы", True),
         ("settings", "Настроить", True), ("message", "Сообщение", True),
         (None, "", False),
         ("lock", "Заблокировать", True), ("unlock", "Разблокировать", True),
         ("restart", "Перезагрузить", True), ("shutdown", "Выключить", True),
         (None, "", False),
         ("journal", "Журнал", False), ("activity", "Действия", False)]


def _who(chosen):
    if len(chosen) == 1:
        return chosen[0][1].get("name", chosen[0][0])
    return f"выбранные ПК ({len(chosen)})"


def ask_text(parent, title, prompt):
    """Многострочный текст или None."""
    dialog, box = screens.dialog_window(title, 460, 300)
    dialog.transient(parent)
    lbl(box, prompt, 10, MUTED).pack(anchor="w", pady=(0, 6))
    text = ui.Text(box, height=6, bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
                   font=(FONT, 11), bd=0, wrap="word", padx=8, pady=6,
                   highlightthickness=1, highlightbackground=BORDER,
                   highlightcolor=ACCENT)
    text.pack(fill="both", expand=True)
    text.focus_set()
    result = {"text": None}

    def send(_event=None):
        result["text"] = text.get("1.0", "end").strip()[:2000] or None
        dialog.destroy()
        return "break"
    row = plain(box)
    row.pack(fill="x", pady=(10, 0))
    make_button(row, "Отправить", send, small=True).pack(side="right")
    make_button(row, "Отмена", dialog.destroy, "ghost",
                small=True).pack(side="right", padx=(0, 6))
    text.bind("<Control-Return>", send)
    lbl(row, "Ctrl+Enter - отправить", 9, MUTED).pack(side="left")
    dialog.grab_set()
    parent.wait_window(dialog)
    return result["text"]


def draw_icon(c, key):
    """Простые значки режимов, нарисованные на холсте 24x24."""
    def stroke(color, *points):
        c.create_line(*points, fill=color, width=2, capstyle="round",
                      joinstyle="round")

    def frame(color, x, y, right, bottom):
        c.create_polygon(x + 3, y, right - 3, y, right, y, right, y + 3,
                         right, bottom - 3, right, bottom, right - 3, bottom,
                         x + 3, bottom, x, bottom, x, bottom - 3, x, y + 3,
                         x, y, smooth=True, fill="", outline=color, width=2)

    if key in ("view", "demo"):
        color = WARN if key == "demo" else ACCENT
        frame(color, 3, 4, 21, 16)
        stroke(color, 12, 16, 12, 20)
        stroke(color, 8, 20, 16, 20)
        if key == "demo":
            c.create_polygon(10, 7, 15, 10, 10, 13, fill=color, outline="")
    elif key == "control":
        stroke(ACCENT, 10, 16, 4, 16, 3, 15, 3, 5, 4, 4, 20, 4,
               21, 5, 21, 10)
        c.create_polygon(11, 9, 22, 14, 17, 15, 21, 20, 19, 22,
                         15, 17, 14, 21, fill=TEXT, outline="")
    elif key == "files":
        stroke(WARN, 3, 11, 3, 19, 4, 20, 20, 20, 21, 19, 21, 8,
               20, 7, 12, 7, 9, 4, 4, 4, 3, 5, 3, 11, 21, 11)
    elif key == "message":
        stroke(ACCENT, 7, 16, 5, 16, 3, 14, 3, 6, 5, 4, 19, 4,
               21, 6, 21, 14, 19, 16, 12, 16, 7, 20, 7, 16)
        for x in (8, 12, 16):
            c.create_oval(x - 1, 9, x + 1, 11, fill=ACCENT, outline="")
    elif key == "restart":
        c.create_arc(4, 4, 20, 20, start=35, extent=315, style="arc",
                     outline=WARN, width=2)
        stroke(WARN, 19, 3, 19, 8, 14, 8)
    elif key == "shutdown":
        c.create_arc(4, 5, 20, 21, start=125, extent=290, style="arc",
                     outline=DANGER, width=2)
        stroke(DANGER, 12, 3, 12, 12)
    elif key in ("console", "terminal"):
        frame(ACCENT, 3, 4, 21, 20)
        stroke(ACCENT, 7, 9, 10, 12, 7, 15)
        stroke(ACCENT, 13, 15, 17, 15)
    elif key == "settings":
        for x, y in ((9, 7), (15, 17)):
            stroke(TEXT, 4, y, x - 3, y)
            stroke(TEXT, x + 3, y, 20, y)
            c.create_oval(x - 3, y - 3, x + 3, y + 3, outline=TEXT, width=2)
    elif key in ("lock", "unlock"):
        color = DANGER if key == "lock" else ACCENT
        frame(color, 5, 10, 19, 21)
        x = 7 if key == "lock" else 9
        c.create_arc(x, 3, x + 10, 13, start=0 if key == "lock" else 20,
                     extent=180 if key == "lock" else 160, style="arc",
                     outline=color, width=2)
        stroke(color, x, 8, x, 10)
        if key == "lock":
            stroke(color, 17, 8, 17, 10)
        stroke(color, 12, 14, 12, 17)
    elif key == "journal":
        frame(TEXT, 5, 3, 19, 21)
        for y in (8, 12, 16):
            stroke(TEXT, 9, y, 13 if y == 16 else 15, y)
    elif key == "activity":
        stroke(ACCENT, 3, 13, 7, 13, 10, 5, 14, 19, 17, 11, 21, 11)


def open_grid(chosen=()):
    """chosen - ID ПК, которые сразу выделить."""
    global _grid
    try:
        alive = (_grid is not None and _grid.alive
                 and _grid.win.winfo_exists())
    except ui.UIError:
        alive = False                   # окно исчезло - откроем новое
    if alive:
        _grid.win.deiconify()
        _grid.win.lift()
    else:
        _grid = Grid()
    if chosen:
        _grid.select(chosen)


def open_view(ip, info, control):
    View(ip, info.get("name", ip), control)


class View:
    """Трансляция одного экрана. При управлении курсор свой: ученик его
    не рисует, поэтому мышь двигается без задержки кадров."""

    def __init__(self, ip, name, control):
        self.ip, self.control, self.alive = ip, control, True
        self.identity = peers.identity_at(ip)
        self.image = None
        self.picture = screen_stream.Picture()
        self.last_move = 0.0
        self.pending_move = None
        self.move_job = self.resize_job = None
        self.retry_at = 0.0
        self.started = False
        self.win = ui.Toplevel(state.root)
        self.title = f"{name} - " + ("управление" if control else "просмотр")
        self.win.title(self.title)
        self.fps_start, self.fps_frames = time.monotonic(), 0
        self.win.configure(bg="#000000")
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        self.size = (min(1280, sw - 120), min(760, sh - 160))
        self.win.geometry(f"{self.size[0]}x{self.size[1]}+60+40")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.label = ui.Label(self.win, bg="#000000", fg=MUTED,
                              text="Подключение...", font=(FONT, 11),
                              cursor="arrow")
        self.label.pack(fill="both", expand=True)
        self.label.bind("<Configure>", self.resized)
        if control:
            for seq, kind, button in (
                    ("<ButtonPress-1>", "down", 1),
                    ("<ButtonRelease-1>", "up", 1),
                    ("<ButtonPress-2>", "down", 2),
                    ("<ButtonRelease-2>", "up", 2),
                    ("<ButtonPress-3>", "down", 3),
                    ("<ButtonRelease-3>", "up", 3)):
                self.label.bind(seq, lambda e, k=kind, b=button:
                                self.mouse(e, k, b))
            self.label.bind("<Motion>", self.motion)
            self.label.bind("<B1-Motion>", self.motion)
            self.label.bind("<B3-Motion>", self.motion)
            self.label.bind("<MouseWheel>", lambda e: self.mouse(
                e, "wheel", 1 if e.delta > 0 else -1))
            self.win.bind("<KeyPress>", lambda e: self.key(e, True))
            self.win.bind("<KeyRelease>", lambda e: self.key(e, False))
            self.win.focus_force()
        self.client = None
        self.connect()
        self.paint()

    def connect(self):
        w, h = self.size
        self.ip = peers.address_of(self.identity) or self.ip
        self.client = screen_stream.Client(
            self.ip, w, h, control=self.control, fps=VIEW_FPS,
            start=("control" if self.control else True)
            if not self.started else False)
        self.started = True

    def resized(self, event):
        if event.width > 50 and event.height > 50:
            self.size = (event.width, event.height)
            if self.resize_job:
                self.win.after_cancel(self.resize_job)
            self.resize_job = self.win.after(RESIZE_DELAY_MS, self.send_size)

    def send_size(self):
        self.resize_job = None
        if self.client is not None:
            self.client.resize(*self.size)

    def paint(self):
        if not self.alive:
            return
        client = self.client
        frame = client.take()
        image = self.picture.apply(frame) if frame else None
        if image is not None:
            self.fps_frames += 1
            if self.image is not image:
                self.image = image
                self.label.configure(image=image, text="")
        elif not client.alive:
            if client.error:
                self.image = None
                self.label.configure(image="",
                                     text=f"Нет связи: {client.error}")
                client.error = ""
                self.retry_at = time.monotonic() + RECONNECT_SEC
            if time.monotonic() >= self.retry_at:
                self.connect()
        now = time.monotonic()
        elapsed = now - self.fps_start
        if elapsed >= 1:
            self.win.title(f"{self.title} - {self.fps_frames / elapsed:.0f} кадров/с")
            from src.common import diagnostics
            diagnostics.screen(self.ip, self.fps_frames / elapsed, self.size)
            self.fps_start, self.fps_frames = now, 0
        self.win.after(PAINT_MS, self.paint)

    def point(self, event):
        f = self.picture.frame
        if not f:
            return None
        x = event.x - (self.label.winfo_width() - f["w"]) // 2
        y = event.y - (self.label.winfo_height() - f["h"]) // 2
        if not (0 <= x < f["w"] and 0 <= y < f["h"]):
            return None
        # sx, sy - левый верхний угол всех мониторов ученика
        return (x * f["sw"] // f["w"] + f["sx"],
                y * f["sh"] // f["h"] + f["sy"])

    def motion(self, event):
        """Движение - не чаще MOVE_EVERY; последнее положение не теряется."""
        self.pending_move = self.point(event)
        if self.move_job is None:
            wait = screen_stream.MOVE_EVERY - (time.monotonic() - self.last_move)
            if wait <= 0:
                self.flush_move()
            else:
                self.move_job = self.win.after(max(1, int(wait * 1000)),
                                               self.flush_move)

    def flush_move(self):
        self.move_job = None
        p, self.pending_move = self.pending_move, None
        if p is not None:
            self.last_move = time.monotonic()
            self.client.send_input([["move", p[0], p[1]]])

    def mouse(self, event, kind, extra=None):
        p = self.point(event)
        if p is None:
            return
        if self.move_job is not None:       # сначала дойти до места щелчка
            self.win.after_cancel(self.move_job)
            self.move_job, self.pending_move = None, None
        self.client.send_input([[kind, p[0], p[1]]
                                + ([extra] if extra is not None else [])])

    def key(self, event, down):
        self.client.send_input([["key", event.keycode, down]])

    def close(self):
        self.alive = False
        if self.client is not None:
            self.client.close()
        self.win.destroy()
