"""Окно обновления учеников: у каждого ПК своя полоса."""

import threading

from src.common import state, ui
from src.common.config import (
    ACCENT, BG, DANGER, MUTED, TEXT, WARN,
)
from src.common.widgets import card, lbl, make_button, plain, scroll_area

RENDER_MS = 200
BAR_H = 8
BLUE = "#75a7f5"
# Стадия -> слово справа и цвет. Остальные стадии - передача файла.
STAGES = {"queued": ("В очереди", MUTED),
          "connecting": ("Соединение", BLUE),
          "checking": ("Проверка", BLUE),
          "installing": ("Установка", BLUE),
          "restarting": ("Перезапуск", BLUE),
          "confirmed": ("Готово", ACCENT),
          "failed": ("Ошибка", DANGER),
          "unconfirmed": ("Не подтверждено", WARN),
          "cancelled": ("Отменено", MUTED)}
FINAL = {"confirmed", "failed", "unconfirmed", "cancelled"}


class _Row:
    def __init__(self, parent, name):
        self.state, self.share, self.color = None, 0, MUTED
        box = card(parent, 12)
        box.pack(fill="x", pady=(0, 6))
        head = plain(box)
        head.pack(fill="x")
        lbl(head, name, 10, bold=True).pack(side="left")
        self.stage = lbl(head, "", 10, bold=True)
        self.stage.pack(side="right")
        self.bar = ui.Canvas(box, height=BAR_H, bg=BG, bd=0,
                             highlightthickness=0)
        self.bar.pack(fill="x", pady=(6, 6))
        self.bar.bind("<Configure>", lambda e: self.draw())
        self.message = lbl(box, "", 9, MUTED, wraplength=680)
        self.message.pack(fill="x")

    def show(self, new):
        if new == self.state:
            return
        self.state = new
        stage, percent, message = new
        word, self.color = STAGES.get(stage, (f"{percent}%", BLUE))
        # У завершённых полоса полная: итог виден цветом и словом
        self.share = 100 if stage in FINAL else percent
        self.stage.configure(text=word, fg=self.color)
        self.message.configure(text=message)
        self.draw()

    def draw(self):
        self.bar.delete("all")
        width = self.bar.winfo_width() * self.share / 100
        if width > 0:
            self.bar.create_rectangle(0, 0, width, BAR_H, fill=self.color,
                                      outline="")


class UpdateProgress:
    """update() вызывается из потоков передачи, остальное - из главного.
    on_retry(ips) - повторить для неподтверждённых."""

    def __init__(self, version, peers, on_retry):
        self.peers, self.on_retry = peers, on_retry
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.states = {ip: ("queued", 0, "Ждёт своей очереди")
                       for ip, _ in peers}
        self.closed, self.running, self.retry_ips = False, True, []
        self.win = ui.Toplevel(state.root)
        self.win.title("Обновление ученических ПК")
        self.win.configure(bg=BG)
        self.win.geometry("780x560")
        self.win.minsize(520, 320)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        box = plain(self.win)
        box.pack(fill="both", expand=True, padx=20, pady=20)
        lbl(box, f"Обновление до версии {version}", 12, bold=True).pack(
            fill="x")
        self.summary = lbl(box, "", 10, MUTED)
        self.summary.pack(fill="x", pady=(2, 12))
        bar = plain(box)
        bar.pack(side="bottom", fill="x", pady=(12, 0))
        self.cancel_button = make_button(bar, "Отменить", self.cancel.set,
                                         "secondary")
        self.cancel_button.pack(side="right")
        self.retry_button = make_button(
            bar, "Повторить для неподтверждённых", self.retry, "secondary",
            state="disabled")
        self.retry_button.pack(side="left")
        area = scroll_area(box)
        self.rows = {ip: _Row(area, info.get("name", ip))
                     for ip, info in peers}
        self.render()

    def update(self, ip, stage, percent, message):
        with self.lock:
            self.states[ip] = (stage, percent, message)

    def render(self):
        if self.closed:
            return
        with self.lock:
            snapshot = dict(self.states)
        for ip, row in self.rows.items():
            row.show(snapshot[ip])
        if self.running:
            done = sum(1 for item in snapshot.values() if item[0] in FINAL)
            self._summary(f"Завершено: {done} из {len(snapshot)} ПК.")
            self.win.after(RENDER_MS, self.render)

    def _summary(self, text, color=MUTED):
        if self.summary.cget("text") != text:
            self.summary.configure(text=text, fg=color)

    def finish(self, report):
        self.running = False
        self.retry_ips = [ip for ip, stage, _ in report
                          if stage != "confirmed"]
        if self.closed:
            return
        self.render()
        good = len(report) - len(self.retry_ips)
        self._summary(f"Новая версия запущена: {good} из {len(report)} ПК.",
                      TEXT)
        self.cancel_button.configure(text="Закрыть", command=self.close)
        self.retry_button.configure(
            state="normal" if self.retry_ips else "disabled")

    def retry(self):
        ips = self.retry_ips
        self.close()
        self.on_retry(ips)

    def close(self):
        self.closed = True
        if self.running:
            self.cancel.set()
        self.win.destroy()
