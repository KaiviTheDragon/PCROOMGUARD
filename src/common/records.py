"""Записи журналов: виды, отбор и поиск. Без интерфейса.

Запись - (время, вид, пользователь, текст), как в журнале действий."""

import time

from src.common.config import ACTIVITY_KINDS

DENIED_SITE = "denied"      # вид только для показа: попытка открыть запрещённое
DENIED_PREFIXES = ("Попытка открыть запрещённый сайт", "Попыток за день")

EVENT_KINDS = {"alert": "Внимание", "device": "Устройства",
               "settings": "Настройки", "class": "Класс"}
# Вид события программы - по словам: в базе хранится только текст.
# Подходит первая строка, где нашлось слово.
EVENT_WORDS = [
    ("alert", ("не удалось", "ошибк", "неверн", "не выполнено", "недоверенн",
               "снята паролем", "с экрана блокировки", "сброшен",
               "оставлена", "прежняя версия", "вход закрыт")),
    ("device", ("устройств", "разрешено")),
    ("settings", ("настройк", "диск ", "режим:", "реакция", "автозагрузка",
                  "защита ", "вкл.", "выкл.", "звук", "ограничен", "запрещены программы",
                  "разрешены программы", "восстановление системы")),
    ("class", ("администратор", "класс", "команда", " пк", "ключ")),
]


def event_kind(text):
    text = text.lower()
    return next((kind for kind, words in EVENT_WORDS
                 if any(word in text for word in words)), "")


def from_events(events):
    """[(время, текст)] журнала программы -> записи."""
    return [(ts, event_kind(text), "", text) for ts, text in events]


def style_of(record):
    """Вид для показа: попытки открыть запрещённый сайт отдельно."""
    _, kind, _, text = record
    if kind == "site" and text.startswith(DENIED_PREFIXES):
        return DENIED_SITE
    return kind


def day_of(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def days(records):
    """Дни, за которые есть записи, новые сверху."""
    return sorted({day_of(record[0]) for record in records}, reverse=True)


def day_title(day, now=None):
    now = time.time() if now is None else now
    year, month, date = day.split("-")
    title = f"{date}.{month}.{year}"
    if day == day_of(now):
        return "Сегодня, " + title
    if day == day_of(now - 86400):
        return "Вчера, " + title
    return title


def select(records, kind=None, day=None, query=""):
    """Записи, подходящие под все условия. Слова запроса ищутся в любом
    порядке в тексте и имени пользователя."""
    words = query.lower().split()

    def fits(record):
        ts, _, user, text = record
        if kind is not None and kind not in (record[1], style_of(record)):
            return False
        if day is not None and day_of(ts) != day:
            return False
        where = f"{user} {text}".lower()
        return all(word in where for word in words)
    return [record for record in records if fits(record)]


def line(record):
    """Строка для файла."""
    ts, _, user, text = record
    stamp = time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(ts))
    return "  ".join(part for part in (stamp, user, text) if part)


def activity_kinds():
    """Кнопки отбора журнала действий."""
    return dict(ACTIVITY_KINDS, **{DENIED_SITE: "Запрещённые сайты"})
