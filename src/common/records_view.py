"""Журнал с поиском, отбором по дню и виду, цветом и сохранением в файл."""

import time

from src.common import records, ui
from src.common.config import (
    ACCENT, APP_NAME, BORDER, DANGER_DIM, INPUT_BG, MUTED, TEXT, WARN,
)
from src.common.ui import filedialog, messagebox
from src.common.widgets import dark_menu, lbl, make_button, make_entry, plain

SEARCH_MS = 250             # пауза в наборе, после которой начинается поиск
INFO = "#75a7f5"
STYLES = {
    # журнал действий
    "session": {"foreground": INFO}, "program": {"foreground": TEXT},
    "window": {"foreground": "#b7c0cc"}, "site": {"foreground": WARN},
    records.DENIED_SITE: {"foreground": "#ff9a9a", "background": DANGER_DIM},
    # журнал программы
    "alert": {"foreground": "#ff9a9a", "background": DANGER_DIM},
    "device": {"foreground": WARN}, "settings": {"foreground": INFO},
    "class": {"foreground": ACCENT},
}


class RecordsView:
    """rows - записи src.common.records, kinds - вид -> кнопка отбора,
    name - чей журнал (для файла)."""

    def __init__(self, parent, rows, kinds, name):
        self.rows, self.name = rows, name
        self.kind = self.day = self.search_job = None
        self.shown = []

        bar = plain(parent)
        bar.pack(fill="x", pady=(0, 6))
        make_button(bar, "Сохранить", self.save, "secondary",
                    small=True).pack(side="right", padx=(8, 0))
        self.day_button = make_button(bar, "", self.pick_day, "secondary",
                                      small=True)
        self.day_button.pack(side="right", padx=(8, 0))
        lbl(bar, "Поиск:", 9, MUTED).pack(side="left", padx=(0, 8))
        self.query = ui.StringVar()
        entry = make_entry(bar, self.query)
        entry.pack(side="left", fill="x", expand=True, ipady=2)
        entry.bind("<Escape>", self.clear_query)
        self.query.trace_add("write", lambda *a: self.search_later())

        bar = plain(parent)
        bar.pack(fill="x", pady=(0, 6))
        self.kind_buttons = {}
        for kind, title in [(None, "Все")] + list(kinds.items()):
            button = make_button(bar, title, lambda k=kind: self.set_kind(k),
                                 "ghost", small=True)
            button.pack(side="left")
            self.kind_buttons[kind] = button
        self.count = lbl(bar, "", 9, MUTED)
        self.count.pack(side="right")

        self.list = ui.JournalView(parent, [], "%d.%m.%Y %H:%M:%S",
                                   styles=STYLES, bg=INPUT_BG)
        self.list.configure(highlightthickness=1, highlightbackground=BORDER)
        self.list.pack(fill="both", expand=True)
        self.list.bind("<Destroy>", self.stop, add="+")
        self.fill()

    def set_kind(self, kind):
        self.kind = kind
        self.fill()

    def set_day(self, day):
        self.day = day
        self.fill()

    def pick_day(self):
        menu = dark_menu()
        menu.add_command(label="Все дни", command=lambda: self.set_day(None))
        for day in records.days(self.rows):
            menu.add_command(label=records.day_title(day),
                             command=lambda d=day: self.set_day(d))
        button = self.day_button
        menu.popup(button.winfo_rootx(),
                   button.winfo_rooty() + button.winfo_height())

    def search_later(self):
        self.stop()
        self.search_job = self.list.after(SEARCH_MS, self.fill)

    def clear_query(self, _event=None):
        self.query.set("")
        return "break"

    def stop(self, _event=None):
        if self.search_job is not None:
            self.list.after_cancel(self.search_job)
            self.search_job = None

    def fill(self):
        self.search_job = None
        for kind, button in self.kind_buttons.items():
            color = ACCENT if kind == self.kind else MUTED
            button.configure(fg=color)
            # Наведение не должно стирать отметку выбранного
            button.bind("<Leave>", lambda e, b=button, c=color: b.configure(
                bg=b.master.cget("bg"), fg=c))
        self.day_button.configure(
            text=records.day_title(self.day) if self.day else "Все дни")
        self.shown = records.select(self.rows, self.kind, self.day,
                                    self.query.get())
        self.count.configure(text=f"Записей: {len(self.shown)}" + (
            f" из {len(self.rows)}" if len(self.shown) != len(self.rows)
            else ""))
        self.list.set_rows([
            (record[0], "   ".join(filter(None, record[2:])),
             records.style_of(record) or "program")
            for record in self.shown], empty="Ничего не найдено."
            if self.rows else "Журнал пуст.")

    def save(self):
        """В файл попадает то, что показано, старые записи сверху."""
        path = filedialog.asksaveasfilename(
            parent=self.list.winfo_toplevel(), title="Сохранить журнал",
            defaultextension=".txt",
            initialfile="Журнал " + self.name.replace(" ", "_") + " "
                        + time.strftime("%Y-%m-%d") + ".txt",
            filetypes=[("Текст", "*.txt")])
        if not path:
            return
        head = (f"Журнал: {self.name}\nСохранён: "
                + time.strftime("%d.%m.%Y %H:%M") + "\n\n")
        try:
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write(head + "\n".join(map(records.line,
                                             reversed(self.shown))) + "\n")
        except OSError as error:
            messagebox.showerror(APP_NAME, "Не удалось сохранить файл:\n"
                                           f"{error}")
