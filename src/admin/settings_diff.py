"""Что изменено в настройках учеников - словами."""

from src.common import dashboard, sites
from src.common.config import BLOCKED_PROGRAMS, DRIVE_POLICIES, MODE_NAMES, REACTIONS

TITLES = {"site_block_text": "Текст страницы блокировки",
          "site_page_title": "Название вверху страницы",
          "site_page_color": "Цвет страницы",
          "site_category_texts": "Тексты категорий",
          "site_requests": "Запрос доступа",
          "site_redirect_url": "Адрес перенаправления",
          "site_redirect_sec": "Пауза перед перенаправлением, сек.",
          "site_attempt_limit": "Попыток до блокировки ПК",
          "site_schedule": "Расписание фильтра"}
CHOICES = {"mode": MODE_NAMES, "reaction": REACTIONS,
           "block_sound": {key: title for key, (title, _)
                           in dashboard.SOUND_INFO.items()},
           "site_page_color": {"red": "Красный", "blue": "Синий",
                               "gray": "Серый"}}
PLAIN = {"site_block_text", "site_page_title", "site_category_texts",
         "site_redirect_url", "site_redirect_sec", "site_attempt_limit",
         "site_schedule"}
NAMES_SHOWN = 4             # столько сайтов или программ назвать
TEXT_CHARS = 60


def _items(key, value):
    """Список, хранящийся в настройке, или None."""
    if key in ("blocked_sites", "allowed_sites"):
        return [site for site, _ in sites.parse_lines(value)]
    if key == BLOCKED_PROGRAMS:
        return [name for name in value.split(",") if name]
    return None


def _names(items):
    more = len(items) - NAMES_SHOWN
    return ", ".join(items[:NAMES_SHOWN]) + (f" и ещё {more}" if more > 0
                                             else "")


def _word(key, value):
    if key in CHOICES:
        return CHOICES[key].get(value, value)
    if key in DRIVE_POLICIES:
        return ", ".join(letter + ":" for letter in value) or "нет"
    if key in PLAIN:
        text = " ".join(value.split())
        if len(text) > TEXT_CHARS:
            text = text[:TEXT_CHARS - 1] + "…"
        return f"\"{text}\"" if text else "пусто"
    return "включено" if value == "1" else "выключено"


def describe(key, old, new, many):
    """many - настраивают несколько ПК: прежние значения у них свои,
    поэтому показано только новое."""
    before, after = _items(key, old), _items(key, new)
    if after is not None:
        if many:
            return f"станет одинаковым, записей: {len(after)}"
        added = [item for item in after if item not in before]
        removed = [item for item in before if item not in after]
        parts = []
        if added:
            parts.append("добавлено: " + _names(added))
        if removed:
            parts.append("убрано: " + _names(removed))
        return "; ".join(parts) or "изменены порядок или категории"
    if many:
        return _word(key, new)
    return f"{_word(key, old)} → {_word(key, new)}"
