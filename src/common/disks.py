"""Видимость дисков."""

from src.common import ui
from src.common.ui import messagebox

from src.common import dashboard
from src.common import devices
from src.common import journal
from src.common import network
from src.common import policy
from src.common import state
from src.common.config import APP_NAME, DISKS_SCREEN, MUTED, SYSTEM_DRIVE
from src.common.winapi import K32
from src.common.widgets import Switch, badge, card, lbl, plain, scroll_area


DRIVE_KINDS = {2: "Съёмный", 3: "Локальный", 4: "Сетевой", 5: "CD/DVD",
               6: "RAM-диск"}
SETTING_NAMES = {"hidden_drives": "скрыт", "blocked_drives": "закрыт"}


def present_drives():
    found = {}
    if K32 is None:
        return found
    mask = K32.GetLogicalDrives()
    for i in range(26):
        if mask >> i & 1:
            letter = chr(65 + i)
            found[letter] = K32.GetDriveTypeW(letter + ":\\")
    return found


def chosen(setting):
    return set(state.S.get(setting, "").upper())


def toggle(setting, letter, on):
    letters = chosen(setting)
    if (on and setting == "blocked_drives"
            and letter + ":" == SYSTEM_DRIVE and not messagebox.askyesno(
                APP_NAME,
                f"Запретить открывать системный диск {letter}:?\n\n"
                'На нём лежат "Документы", "Рабочий стол" и "Загрузки". '
                "Ученики не смогут открывать эти папки через Проводник и "
                'сохранять в них файлы через окно "Сохранить как".\n\n'
                'Для системного диска обычно достаточно "Скрыть".',
                icon="warning", default="no")):
        show_disks()                    # вернуть ползунок как было
        return
    if on:
        letters.add(letter)
    else:
        letters.discard(letter)
    state.S.set(setting, "".join(sorted(letters)))
    policy.sync_restrictions()
    journal.add(f"Диск {letter}: " + ("" if on else "не ")
                + SETTING_NAMES[setting] + ".")


def show_disks():
    content = dashboard.page(
        DISKS_SCREEN, "Видимость дисков",
        'Скрыть диск в "Этом компьютере" или запретить открывать его '
        "через Проводник. Программы с диска продолжают работать.")
    dashboard.mode_note(content, "Тестовый режим: диски не скрываются",
                        "Нет прав администратора: скрытие не работает")
    lbl(content, "Изменения видны после перезахода в Windows. Скрытый диск "
                 "открывается, если ввести его адрес вручную, например C:\\. "
                 'Закрытый - не открывается совсем.',
        9, MUTED, wraplength=620).pack(anchor="w", pady=(0, 10))

    present = present_drives()
    hidden, blocked = chosen("hidden_drives"), chosen("blocked_drives")
    letters = sorted(set(present) | hidden | blocked)
    rows = scroll_area(content)
    titles = {}                         # буква -> подпись, куда допишем метку
    for letter in letters:
        kind = present.get(letter)
        row = card(rows, 12)
        row.pack(fill="x", pady=(0, 8))

        for setting, text, on in (("blocked_drives", "Не открывать",
                                   letter in blocked),
                                  ("hidden_drives", "Скрыть",
                                   letter in hidden)):
            Switch(row, on, lambda new, s=setting, d=letter:
                   toggle(s, d, new)).pack(side="right", padx=(6, 14))
            lbl(row, text, 9, MUTED).pack(side="right")

        badge(row, DRIVE_KINDS.get(kind, "Нет сейчас"),
              "on" if kind else "off", width=10).pack(
            side="left", anchor="n", padx=(0, 12), pady=2)
        text = plain(row)
        text.pack(side="left", fill="x", expand=True)
        titles[letter] = lbl(text, title_for(letter, ""), 10, bold=True)
        titles[letter].pack(anchor="w")

    # Метки читаются в фоне: на флешках это бывает долго
    wanted = [d for d in titles if present.get(d) in (2, 3)]
    network.run_async(lambda: read_labels(wanted),
                      lambda result: show_labels(titles, result))


def title_for(letter, label):
    title = f"{letter}: {label}".strip()
    if letter + ":" == SYSTEM_DRIVE:
        title += "  (системный)"
    return title


def read_labels(letters):
    labels = {}
    for letter in letters:
        volume = devices.read_volume(letter + ":\\")
        if volume and volume[1]:
            labels[letter] = volume[1]
    return labels


def show_labels(titles, result):
    ok, labels = result
    if not ok:
        return
    for letter, label in labels.items():
        try:
            titles[letter].configure(text=title_for(letter, label))
        except ui.UIError:             # вкладку уже закрыли
            pass
