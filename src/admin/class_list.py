"""Список ПК на странице "Класс": строки постоянные, меняется только то, что
изменилось. Поэтому список не моргает и не теряет место прокрутки."""

import socket
import time

from src.admin import peers
from src.common import network, ui, widgets
from src.common.config import (
    ACCENT, APP_VERSION, BORDER, CARD, MUTED, TEXT, WARN,
)
from src.common.widgets import (
    BADGE_STYLES, CheckBox, badge, card, lbl, make_button, plain, scroll_area,
)

DOT = {"on": ACCENT, "part": WARN, "off": MUTED, "missing": BORDER}
DOT_HINT = {"on": "Защита включена", "part": "Защита частично",
            "off": "Защита выключена", "missing": "Нет связи"}
ROW_PACK = {"fill": "x", "pady": (0, 6)}
CHECK_PLACE = 28            # место под галочку занято всегда


def marks_of(info):
    """[(текст, вид)] - значки ПК на связи."""
    version = info.get("version", "?")
    if not network.supports(info):
        return [(f"Версия {version}: нужно обновление", "warn")]
    marks = []
    if version != APP_VERSION:      # управлять можно, но лучше обновить
        marks.append((f"Версия {version}", "warn"))
    if info.get("mode") != "protection":
        marks.append(("Тестовый режим", "off"))
    marks += alarms_of(info)
    if not info.get("admin", True):
        marks.append(("Без прав администратора", "danger"))
    return marks


def alarms_of(info):
    """[(текст, вид)] - то, что происходит на ПК прямо сейчас."""
    marks = []
    if info.get("teacher_lock"):
        marks.append(("Заблокирован", "warn"))
    elif info.get("locked"):
        marks.append(("Экран блокировки", "warn"))
    if info.get("unknown"):
        marks.append(("Чужое: " + ", ".join(info["unknown"])[:30], "danger"))
    return marks


def describe(info, record):
    """Всё, что видно в строке. info - ПК на связи, иначе record."""
    if info is None:
        when = time.strftime("%d.%m %H:%M",
                             time.localtime(record.get("last", 0)))
        return {"name": record.get("name", ""), "note": f"нет связи с {when}",
                "level": "missing", "me": False,
                "marks": ([("Защита была включена", "warn")]
                          if record.get("protected") else [])}
    me = info.get("name") == socket.gethostname()
    return {"name": info.get("name", "") + ("  (этот компьютер)" if me
                                            else ""),
            "note": info.get("user", ""), "me": me, "marks": marks_of(info),
            "level": (peers.protection_state(info)
                      if network.supports(info) else "off")}


class Row:
    """actions: select(id, выбран), menu(событие, id), open(id), forget(id)."""

    def __init__(self, parent, identity, actions):
        self.identity, self.actions = identity, actions
        self.view = {}
        self.box = card(parent, 10)
        place = ui.Frame(self.box, bg=CARD, width=CHECK_PLACE,
                         height=CheckBox.SIZE)
        place.pack(side="left")
        place.pack_propagate(False)
        self.check = CheckBox(place, False,
                              lambda on: actions.select(identity, on))
        self.dot = ui.Canvas(self.box, width=12, height=12, bg=CARD,
                             highlightthickness=0)
        self.dot_item = self.dot.create_oval(1, 1, 11, 11, outline="")
        self.dot.pack(side="left", padx=(0, 10))
        widgets.tooltip(self.dot,
                        lambda: DOT_HINT.get(self.view.get("level"), ""))
        self.name = lbl(self.box, "", 10, bold=True)
        self.name.pack(side="left")
        self.note = lbl(self.box, "", 9, MUTED)
        self.note.pack(side="left", padx=(8, 0))
        self.more = make_button(self.box, "...", self._more, "ghost",
                                small=True)
        self.more.pack(side="right")
        widgets.tooltip(self.more, lambda: "Убрать из списка" if self.missing()
                        else "Действия с этим компьютером")
        self.badges = plain(self.box)
        self.badges.pack(side="right", padx=(0, 8))
        self.labels = []            # значки используются повторно
        for widget in (self.box, self.dot, self.name, self.note, self.badges):
            self._bind(widget)

    def _bind(self, widget):
        widget.bind("<Button-3>", self._context)
        widget.bind("<Double-Button-1>", self._open)

    def missing(self):
        return self.view.get("level") == "missing"

    def _more(self):
        if self.missing():
            self.actions.forget(self.identity)
        else:
            self.actions.menu(_Below(self.more), self.identity)

    def _context(self, event):
        if not self.missing():
            self.actions.menu(event, self.identity)

    def _open(self, _event):
        if not self.missing() and not self.view["me"]:
            self.actions.open(self.identity)

    def update(self, view):
        old, self.view = self.view, view
        missing = view["level"] == "missing"
        if view["name"] != old.get("name"):
            self.name.configure(text=view["name"])
        if view["note"] != old.get("note"):
            self.note.configure(text=view["note"])
        if view["level"] != old.get("level"):
            self.dot.itemconfigure(self.dot_item, fill=DOT[view["level"]])
            self.name.configure(fg=MUTED if missing else TEXT)
            self.more.configure(text="Убрать" if missing else "...")
        selectable = not missing and not view["me"]
        if selectable != bool(self.check.winfo_manager()):
            if selectable:
                self.check.pack(side="left")
            else:
                self.check.pack_forget()
        if view["marks"] != old.get("marks"):
            self._show_marks(view["marks"])

    def _show_marks(self, marks):
        for index, (text, kind) in enumerate(marks):
            if index == len(self.labels):
                label = badge(self.badges, text, kind)
                self._bind(label)
                self.labels.append(label)
            label = self.labels[index]
            bg, fg = BADGE_STYLES[kind]
            label.configure(text=text, bg=bg, fg=fg)
            if not label.winfo_manager():
                label.pack(side="left", padx=(6, 0))
        for label in self.labels[len(marks):]:
            label.pack_forget()
        if not marks:               # пустая рамка сама не сжимается
            self.badges.configure(width=1, height=1)

    def set_selected(self, on):
        if self.check.on != on:
            self.check.on = on
            self.check.draw()


class _Below:
    """Место меню под кнопкой - вместо события мыши."""

    def __init__(self, widget):
        self.x_root = widget.winfo_rootx()
        self.y_root = widget.winfo_rooty() + widget.winfo_height()


class PeerList:
    def __init__(self, parent, actions):
        self.actions = actions
        self.area = scroll_area(parent)
        self.rows = {}              # ID -> Row
        self.order = []
        self.empty = card(self.area, 18)
        lbl(self.empty, "Компьютеры не найдены. Проверьте, что на них "
                        "запущена программа ученика и загружен файл "
                        "подключения к этому классу.", 10, MUTED,
            wraplength=600).pack(anchor="w")

    def alive(self):
        return bool(self.area.winfo_exists())

    def update(self, selected, searched):
        """selected - выбранные ID, searched - поиск уже был."""
        views = {peers.peer_id(ip, info): describe(info, None)
                 for ip, info in peers.computers}
        for _, record in peers.missing():
            views.setdefault(record["id"], describe(None, record))
        # Место ПК зависит только от имени: пропавшая связь строк не двигает
        order = sorted(views, key=lambda i: (peers.name_key(views[i]["name"]),
                                             i))
        self._arrange(order)
        for identity, view in views.items():
            row = self.rows[identity]
            if row.view != view:
                row.update(view)
            row.set_selected(identity in selected)
        if not order and searched:
            if not self.empty.winfo_manager():
                self.empty.pack(fill="x")
        elif self.empty.winfo_manager():
            self.empty.pack_forget()

    def _arrange(self, order):
        """Добавить, убрать и переставить только нужные строки."""
        if order == self.order:
            return
        for identity in set(self.rows) - set(order):
            self.rows.pop(identity).box.destroy()
        shown = [identity for identity in self.order if identity in self.rows]
        for index, identity in enumerate(order):
            if index < len(shown) and shown[index] == identity:
                continue
            if identity in shown:
                shown.remove(identity)
            if identity not in self.rows:
                self.rows[identity] = Row(self.area, identity, self.actions)
            place = dict(ROW_PACK)
            if index:
                place["after"] = self.rows[order[index - 1]].box
            elif shown:
                place["before"] = self.rows[shown[0]].box
            self.rows[identity].box.pack(**place)
            shown.insert(index, identity)
        self.order = order
