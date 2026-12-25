"""Плитка одного ПК в окне экранов: картинка, подпись и своя трансляция."""

from src.admin.class_list import alarms_of
from src.common import screen_stream, ui
from src.common.config import ACCENT, APP_VERSION, BG, BORDER, FONT, MUTED, TEXT, WARN
from src.common.widgets import BADGE_STYLES

RETRY_FIRST, RETRY_MAX = 1, 15  # сек: пауза перед повторным подключением
KEEP_PICTURE_SEC = 10       # связь прервалась - столько держать прошлый кадр
OFFLINE_H = 34              # высота картинки у ПК без связи
MARGIN = 4
MARK_H, MARK_GAP, MARK_PAD = 20, 3, 7       # значки поверх картинки


def marks_of(info):
    """[(текст, вид)] - значки поверх экрана."""
    return alarms_of(info) + [("Просит: " + request[1], "on")
                              for request in info.get("requests", [])]


class Tile:
    def __init__(self, canvas, identity, on_click, on_open):
        self.identity = identity
        self.ip, self.info, self.online = "", {}, None
        self.client = None
        self.picture = screen_stream.Picture()
        self.retry_at, self.retry_delay = 0.0, RETRY_FIRST
        self.lost_at = None             # когда прервалась трансляция
        self.size = (0, 0)              # картинка, без рамки
        self.top = self.bottom = 0      # место в сетке, для видимости
        self.photo, self.text = None, "Подключение..."
        self.marks = []
        self.canvas = canvas
        self.frame = ui.Frame(canvas, bg=BG, highlightthickness=2,
                              highlightbackground=BG, highlightcolor=BG)
        self.image = ui.Canvas(self.frame, bg="#000000", highlightthickness=1,
                               highlightbackground=BORDER)
        self.image.pack(padx=MARGIN, pady=(MARGIN, 0))
        self.photo_item = self.image.create_image(0, 0, state="hidden")
        self.text_item = self.image.create_text(0, 0, fill=MUTED,
                                                font=(FONT, 9))
        self.name = ui.Label(self.frame, bg=BG, fg=TEXT, font=(FONT, 10),
                             anchor="center")
        self.name.pack(fill="x", padx=MARGIN, pady=(MARGIN, MARGIN))
        self.window = canvas.create_window(0, 0, window=self.frame,
                                           anchor="nw")
        for widget in (self.frame, self.image, self.name):
            widget.bind("<Button-1>", lambda e: on_click(identity, e))
            widget.bind("<Double-Button-1>", lambda e: on_open(identity))

    def update(self, ip, info, online, selected):
        """True - плитка перешла в другую группу."""
        moved = online != self.online
        if ip != self.ip or not online:
            self.disconnect()           # новый адрес - новая трансляция
        if moved or ip != self.ip:
            self.retry_at, self.retry_delay = 0.0, RETRY_FIRST
        self.ip, self.info, self.online = ip, info, online
        version = info.get("version")
        old = online and version and version != APP_VERSION
        name = info.get("name", ip) + (f"  (версия {version})" if old else "")
        color = ACCENT if selected else WARN if old else TEXT
        if self.name.cget("text") != name or str(self.name.cget("fg")) != color:
            self.name.configure(text=name, fg=color)
        border = ACCENT if selected else BG
        if str(self.frame.cget("highlightbackground")) != border:
            self.frame.configure(highlightbackground=border,
                                 highlightcolor=border)
        marks = marks_of(info) if online else []
        if marks != self.marks:
            self.marks = marks
            self.draw_marks()
        if moved:
            if not online:
                self.photo = None
                self.text = "Подключение..."
            self.draw()
        return moved

    def resize(self, width, height):
        """True - размер картинки изменился."""
        size = (width, height if self.online else OFFLINE_H)
        if size == self.size:
            return False
        self.size = size
        self.image.configure(width=size[0], height=size[1])
        for item in (self.photo_item, self.text_item):
            self.image.coords(item, size[0] // 2, size[1] // 2)
        self.draw()
        self.draw_marks()
        return True

    def place(self, x, y, width):
        self.top, self.bottom = y, y + self.frame.winfo_reqheight()
        self.canvas.coords(self.window, x, y)
        self.canvas.itemconfigure(self.window, width=width, state="normal")

    def hide(self):
        self.canvas.itemconfigure(self.window, state="hidden")

    def draw(self):
        """Кадр по центру; пока нового нет - прошлый."""
        show = self.online and self.photo is not None and not self.text
        if show:
            self.image.itemconfigure(self.photo_item, image=self.photo)
        self.image.itemconfigure(self.photo_item,
                                 state="normal" if show else "hidden")
        self.image.itemconfigure(
            self.text_item, state="hidden" if show else "normal",
            text=self.text if self.online else "Нет связи")

    def draw_marks(self):
        """Значки столбиком в левом верхнем углу; длинные обрезаются."""
        image, (width, height) = self.image, self.size
        image.delete("mark")
        y, room = MARK_GAP, width - 2 * (MARK_GAP + MARK_PAD)
        for text, kind in self.marks:
            if room <= 0 or y + MARK_H > height:
                break
            bg, fg = BADGE_STYLES[kind]
            item = image.create_text(MARK_GAP + MARK_PAD, y + MARK_H // 2,
                                     text=text, fill=fg, anchor="w",
                                     font=(FONT, 9, "bold"), tags="mark")
            left, _, right, _ = image.bbox(item)
            while right - left > room and len(text) > 1:
                text = text[:-1]
                image.itemconfigure(item, text=text.rstrip() + "…")
                left, _, right, _ = image.bbox(item)
            back = image.create_rectangle(
                MARK_GAP, y, right + MARK_PAD, y + MARK_H, fill=bg,
                outline=fg, tags="mark")
            image.tag_raise(item, back)
            y += MARK_H + MARK_GAP

    def poll(self, now, fps):
        """Показать новый кадр, при обрыве подключиться заново. True - кадр
        был."""
        client = self.client
        if client is None:
            if now >= self.retry_at:
                self.client = screen_stream.Client(self.ip, *self.size,
                                                   fps=fps)
            return False
        frame = client.take()
        image = self.picture.apply(frame) if frame else None
        if image is not None:
            self.lost_at, self.retry_delay = None, RETRY_FIRST
            if self.photo is not image or self.text:
                self.photo, self.text = image, ""
                self.draw()
            return True
        if not client.alive:
            self._lost(client.error, now)
        return False

    def _lost(self, error, now):
        self.client = None
        self.retry_at = now + self.retry_delay
        self.retry_delay = min(RETRY_MAX, self.retry_delay * 2)
        if self.lost_at is None:
            self.lost_at = now
        if self.photo is None or now - self.lost_at > KEEP_PICTURE_SEC:
            text = error or "Подключение..."
            if text != self.text:
                self.text = text
                self.draw()

    def streaming(self, now):
        """Трансляция идёт: ПК на связи, что бы ни говорил поиск."""
        client = self.client
        return (client is not None and client.alive
                and now - client.last_seen < screen_stream.DEAD_SEC / 2)

    def aspect(self):
        frame = self.picture.frame
        return frame["sw"] / frame["sh"] if frame and frame.get("sh") else None

    def set_rate(self, fps):
        if self.client is not None:
            self.client.resize(*self.size, fps=fps)

    def disconnect(self):
        if self.client is not None:
            self.client.close()
            self.client = None

    def destroy(self):
        self.disconnect()
        self.canvas.delete(self.window)
        self.frame.destroy()
