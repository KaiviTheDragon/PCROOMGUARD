"""Страница "Состояние ПК"."""

import time
from concurrent.futures import ThreadPoolExecutor

from src.common import dashboard
from src.common import network
from src.common import widgets
from src.common.config import DANGER, MUTED
from src.common.widgets import badge, card, lbl, make_button, plain, scroll_area

HEALTH_SCREEN = "Состояние ПК"
GB = 1 << 30

results = {}                # ip -> (info, сведения или текст ошибки)
loading = False


def problems(data, admin_time):
    """[(текст, "danger"/"warn")] - что требует внимания."""
    found = []
    for letter, free, total in data.get("disks", []):
        if total and (free < 2 * GB or free / total < 0.05):
            found.append((f"Диск {letter}: почти нет места "
                          f"({free / GB:.1f} ГБ)", "danger"))
        elif total and (free < 10 * GB or free / total < 0.10):
            found.append((f"Диск {letter}: мало места "
                          f"({free / GB:.1f} ГБ)", "warn"))
    ram = data.get("ram", 0)
    if ram and ram < 2 * GB:
        found.append((f"Мало памяти: {ram / GB:.1f} ГБ", "warn"))
    if data.get("ram_load", 0) >= 90:
        found.append((f"Память занята на {data['ram_load']}%", "danger"))
    days = data.get("uptime", 0) // 86400
    if days >= 7:
        found.append((f"Не перезагружался {days} дн.", "warn"))
    if abs(data.get("time", admin_time) - admin_time) > 300:
        found.append(("Неверное время на ПК", "warn"))
    if data.get("release") in ("XP", "Vista", "7", "8"):
        found.append((f"Устаревшая Windows {data['release']}", "warn"))
    return found


def show_health():
    content = dashboard.page(HEALTH_SCREEN, "Состояние ПК",
                             "Сведения о компьютерах класса. Сначала - "
                             "те, где пора что-то делать.")
    bar = plain(content)
    bar.pack(fill="x", pady=(0, 10))
    make_button(bar, "Проверить все ПК", refresh, small=True).pack(
        side="left")
    lbl(bar, "Проверка..." if loading else "", 9, MUTED).pack(
        side="left", padx=10)
    rows = scroll_area(content)
    if not results and not loading:
        lbl(rows, "Нажмите \"Проверить все ПК\". Компьютеры берутся из "
                  "списка на странице \"Класс\".", 10, MUTED).pack(anchor="w")
    now = time.time()

    def order(item):
        ip, (info, data) = item
        if isinstance(data, str):
            return (1, info.get("name", ip))
        found = problems(data, now)
        return (0 if found else 2, -len(found), info.get("name", ip))
    for ip, (info, data) in sorted(results.items(), key=order):
        row(rows, ip, info, data, now)


def row(parent, ip, info, data, now):
    box = card(parent, 12)
    box.pack(fill="x", pady=(0, 8))
    head = plain(box)
    head.pack(fill="x")
    lbl(head, info.get("name", ip), 11, bold=True).pack(side="left")
    if isinstance(data, str):
        lbl(head, "  нет ответа: " + data[:60], 9, DANGER).pack(side="left")
        return
    found = problems(data, now)
    if not found:
        badge(head, "Всё в порядке", "on").pack(side="right")
    for i, (text, kind) in enumerate(found):
        if i % 3 == 0:                  # по три в строку, иначе обрезаются
            marks = plain(box)
            marks.pack(fill="x", pady=(4, 0))
        badge(marks, text, kind).pack(side="left", padx=(0, 6))
    disks = ", ".join(f"{l}: {f / GB:.0f} из {t / GB:.0f} ГБ свободно"
                      for l, f, t in data.get("disks", []))
    lines = [
        data.get("cpu") or "Процессор неизвестен",
        f"Память: {data.get('ram', 0) / GB:.1f} ГБ, занято "
        f"{data.get('ram_load', 0)}%. {disks}",
        f"{data.get('windows', '')}. Работает "
        f"{data.get('uptime', 0) // 3600} ч. Программ: "
        f"{len(data.get('programs', []))}",
    ]
    lbl(box, "\n".join(lines), 9, MUTED, wraplength=620,
        justify="left").pack(anchor="w", pady=(6, 0))


def refresh():
    """Опрос всех ПК параллельно, по 8 за раз."""
    global loading
    from src.admin import classroom
    chosen = classroom.manageable(classroom.others())
    if loading or not chosen:
        show_health()
        return
    loading = True

    def one(item):
        ip, info = item
        try:
            return ip, info, network.send_command(ip, "inventory", timeout=20)
        except Exception as error:
            return ip, info, str(error) or "ошибка"

    def work():
        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(one, chosen))

    def done(result):
        global loading
        loading = False
        ok, data = result
        if ok:
            results.clear()
            for ip, info, value in data:
                results[ip] = (info, value)
        if widgets.screen_name == HEALTH_SCREEN:
            show_health()

    network.run_async(work, done)
    show_health()
