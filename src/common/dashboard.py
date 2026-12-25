"""Панель управления."""

import re
import sys
from src.common import ui
from src.common.ui import messagebox

from src.common import autostart
from src.common import devices
from src.common import disks
from src.common import guard
from src.common import infopages
from src.common import journal
from src.common import lockscreen
from src.common import maintenance
from src.common import policy
from src.common import screens
from src.common import security
from src.common import state
from src.common.config import ACCENT, ACCENT_DIM, APP_NAME, AUTOSTART_FORMAT, BORDER, CARD, CLASS_SCREEN, DANGER, DANGER_DIM, DRIVE_POLICIES, DRIVE_SCREEN, HELP_SCREEN, LOG_SCREEN, MODE_NAMES, MUTED, OVERVIEW_SCREEN, REACTION_SCREEN, REACTIONS, RESTRICT_SCREEN, RESTRICTIONS, SERVICE_SCREEN, SITES_SCREEN, WARN, WARN_DIM, BLOCKED_PROGRAMS, PROGRAM_PRESETS, PROTECTED_PROGRAMS, ROLE_ADMIN
from src.common.widgets import badge, card, lbl, make_button, make_entry, open_page, plain, radio_group, scroll_area, toggle_row


def page(name, heading, subtitle):
    """Экран панели с общим меню слева."""
    if state.ROLE == ROLE_ADMIN:
        return admin_page(name, heading, subtitle)
    nav = [
        (OVERVIEW_SCREEN, "Обзор", show_dashboard),
        (DRIVE_SCREEN, "Накопители",
         lambda: screens.show_drive_settings(False)),
        (REACTION_SCREEN, "Защита", show_reaction),
        (RESTRICT_SCREEN, "Ограничения", show_restrictions),
        (LOG_SCREEN, "Журнал", infopages.show_log),
        (SERVICE_SCREEN, "Обслуживание", maintenance.show_service),
    ]
    footer = [("Скрыть окно", guard.hide_window),
              ("Выйти из программы", screens.request_shutdown)]
    return open_page(name, heading, subtitle, nav, footer)


def admin_page(name, heading, subtitle):
    from src.admin import classroom
    from src.admin import health
    from src.admin import diagnostics_view
    nav = [
        (CLASS_SCREEN, "Класс", classroom.show_class),
        ("Экраны", "Экраны", classroom.open_screens),
        (SITES_SCREEN, "Сайты", classroom.open_sites),
        ("Состояние ПК", "Состояние", health.show_health),
        (diagnostics_view.SCREEN, 'Диагностика', diagnostics_view.show_page),
        (LOG_SCREEN, "Журнал", infopages.show_log),
        (SERVICE_SCREEN, "Обслуживание", maintenance.show_service),
        (HELP_SCREEN, "Справка", infopages.show_help),
    ]
    footer = [("Скрыть окно", guard.hide_window),
              ("Выйти из программы", screens.request_shutdown)]
    return open_page(name, heading, subtitle, nav, footer)


def toggle_usb():
    if state.S.get("usb_guard_enabled", "0") == "1":
        # Как "Выкл. защиту" с ПК администратора: снимается всё
        state.S.set("usb_guard_enabled", "0")
        state.S.set("mode", "test")
        policy.sync_policy()
        lockscreen.close_blocker()
        journal.add("Защита выключена.")
        show_dashboard()
    else:
        # Сначала обязательно задаём доверенные накопители
        screens.show_drive_settings(enabling=True)


def toggle_autorun():
    enable = state.S.get("autorun_enabled", "0") != "1"
    try:
        if enable:
            autostart.enable_autostart()
        else:
            autostart.disable_autostart()
        state.S.set("autorun_enabled", "1" if enable else "0")
        state.S.set("autorun_format", AUTOSTART_FORMAT)
        journal.add("Автозагрузка " + ("включена." if enable
                                       else "выключена."))
    except Exception as error:
        messagebox.showerror(APP_NAME,
                             f"Не удалось изменить автозагрузку:\n{error}")
        show_dashboard()                # вернуть ползунок как было


def change_mode(new_mode):
    if new_mode not in MODE_NAMES:
        messagebox.showerror(APP_NAME, "Неизвестный режим работы.")
        return False
    if new_mode == state.S.get("mode", "test"):
        return False
    if not messagebox.askyesno(
            APP_NAME, f'Переключиться в режим "{MODE_NAMES[new_mode]}"?'):
        return False
    state.S.set("mode", new_mode)
    policy.sync_policy()
    journal.add(f"Режим: {MODE_NAMES[new_mode]}.")
    return True


def restore_system():
    """Возвращает ПК в состояние "до защиты"."""
    if not messagebox.askyesno(
            APP_NAME,
            "Восстановить систему?\n\n"
            "- Выключить защиту.\n"
            "- Снять запрет съёмных дисков.\n"
            "- Снять все ограничения Windows и скрытие дисков.\n\n"
            "Пароль, режим и список доверенных накопителей останутся.\n"
            "Извлечённые накопители нужно переподключить."):
        return

    state.S.set("usb_guard_enabled", "0")
    state.S.set("reaction", "screen")
    for name in (list(RESTRICTIONS) + list(DRIVE_POLICIES)
                 + [BLOCKED_PROGRAMS]):
        state.S.set(name, "")
    lockscreen.close_blocker()
    guard.eject_attempts.clear()
    report = ["Защита выключена."]

    if security.IS_ADMIN:
        had_policy = policy.policy_is_set()
        try:
            policy.set_policy(False)
            state.S.set("policy_applied", "0")
            report.append("Запрет съёмных дисков снят." if had_policy
                          else "Запрет съёмных дисков не был включён.")
        except Exception as error:
            report.append(f"Не удалось снять запрет дисков: {error}")
        try:
            policy.remove_all_restrictions()
            report.append("Ограничения Windows сняты.")
        except Exception as error:
            report.append(f"Не удалось снять ограничения: {error}")
    else:
        report.append("Нет прав администратора: запрет дисков и "
                      "ограничения не сняты.")

    journal.add("Восстановление системы: " + " ".join(report))
    messagebox.showinfo(APP_NAME, "\n".join(report))
    show_dashboard()


def stat_card(parent, column, caption, value, link, command):
    box = card(parent, 16)
    box.pack(side="left", fill="both", expand=True,
             padx=(0 if column == 0 else 6, 0 if column == 2 else 6))
    lbl(box, caption, 9, MUTED).pack(anchor="w")
    lbl(box, value, 18, bold=True).pack(anchor="w", pady=(2, 0))
    make_button(box, link, command, "ghost", small=True).pack(
        anchor="w", pady=(6, 0))


def action_row(parent, title, description, button, command):
    row = plain(parent)
    row.pack(fill="x", pady=6)
    make_button(row, button, command, "danger", small=True).pack(
        side="right", padx=(16, 0))
    text = plain(row)
    text.pack(side="left", fill="x", expand=True)
    lbl(text, title, 10, bold=True).pack(anchor="w")
    lbl(text, description, 9, MUTED, wraplength=440).pack(anchor="w")


def show_dashboard():
    if state.ROLE == ROLE_ADMIN:        # у пульта главный экран - "Класс"
        from src.admin import classroom
        classroom.show_class()
        return
    mode = state.S.get("mode", "test")
    usb_on = state.S.get("usb_guard_enabled", "0") == "1"
    available = [n for n in RESTRICTIONS if policy.restriction_available(n)]
    active = sum(state.S.get(n, "0") == "1" for n in available)

    content = page(OVERVIEW_SCREEN, "Обзор",
                   "Состояние защиты этого компьютера.")
    body = scroll_area(content)

    if not security.IS_ADMIN:
        warn = card(body, 12, DANGER_DIM, DANGER_DIM)
        warn.pack(fill="x", pady=(0, 12))
        lbl(warn, "Нет прав администратора: часть защиты не работает. "
                  "Запустите программу от имени администратора.",
            9, DANGER, wraplength=600).pack(anchor="w")

    if getattr(sys, "frozen", False) and not maintenance.running_installed():
        warn = card(body, 12, WARN_DIM, WARN_DIM)
        warn.pack(fill="x", pady=(0, 12))
        make_button(warn, "Установить", maintenance.install, "secondary",
                    small=True).pack(side="right")
        lbl(warn, "Программа запущена не из Program Files: ученик может "
                  "удалить её файл.", 9, WARN, wraplength=460).pack(
            anchor="w")

    if not security.has_recovery_code():
        warn = card(body, 12, WARN_DIM, WARN_DIM)
        warn.pack(fill="x", pady=(0, 12))
        make_button(warn, "Создать код", maintenance.new_recovery_code,
                    "secondary", small=True).pack(side="right")
        lbl(warn, "Код восстановления не создан. Без него забытый пароль "
                  "не восстановить.", 9, WARN, wraplength=460).pack(
            anchor="w")

    hero = card(body, 20, ACCENT_DIM if usb_on else CARD,
                ACCENT if usb_on else BORDER)
    hero.pack(fill="x")
    make_button(hero, "Выключить защиту" if usb_on else "Включить защиту",
                toggle_usb, "secondary" if usb_on else "primary").pack(
        side="right")
    dot = ui.Canvas(hero, width=16, height=16, bg=hero.cget("bg"), bd=0,
                    highlightthickness=0)
    dot.create_oval(1, 1, 15, 15, fill=ACCENT if usb_on else MUTED,
                    outline="")
    dot.pack(side="left", anchor="n", pady=8)
    text = plain(hero)
    text.pack(side="left", padx=(12, 0))
    lbl(text, "Защита включена" if usb_on else "Защита выключена", 16,
        bold=True).pack(anchor="w")
    if usb_on:
        status = (f"{MODE_NAMES.get(mode, mode)}. Реакция: "
                  f"{REACTIONS[policy.reaction()].lower()}.")
    else:
        status = ("Флешки и телефоны не проверяются. Нажмите \"Включить "
                  "защиту\" и сохраните список накопителей.")
    lbl(text, status, 9, MUTED, wraplength=380).pack(anchor="w")

    stats = plain(body)
    stats.pack(fill="x", pady=(14, 0))
    stat_card(stats, 0, "Доверенные накопители",
              str(len(devices.get_allowed())), "Открыть",
              lambda: screens.show_drive_settings(False))
    stat_card(stats, 1, "Ограничения Windows", f"{active} из {len(available)}",
              "Настроить", show_restrictions)
    stat_card(stats, 2, "Режим работы",
              "Защиты" if mode == "protection" else "Тестовый",
              "Изменить", show_mode)

    auto = card(body, 16)
    auto.pack(fill="x", pady=(14, 0))
    toggle_row(auto, "Автозагрузка",
               "Запускать PCROOMGUARD при входе в Windows.",
               state.S.get("autorun_enabled", "0") == "1", lambda _on: toggle_autorun())

    service = card(body, 16)
    service.pack(fill="x", pady=(14, 0))
    lbl(service, "Обслуживание", 10, bold=True).pack(anchor="w")
    action_row(service, "Восстановить систему",
               "Выключить защиту, снять запрет дисков, все ограничения "
               "Windows и скрытие дисков. Пароль и списки останутся.",
               "Восстановить", restore_system)
    make_button(service, "Пароль, перенос настроек, удаление программы",
                maintenance.show_service, "ghost", small=True).pack(
        anchor="w", pady=(4, 0))


REACTION_INFO = {
    "screen": "Показывает экран блокировки, пока устройство не отключат "
              "или не введут пароль. Система не меняется.",
    "eject": 'Извлекает накопитель, как "Безопасное извлечение". Если не '
             "получилось или это телефон, показывает экран блокировки. "
             "Чтобы вернуть накопитель, переподключите его.",
    "policy": "Запрещает чтение, запись и запуск со всех съёмных дисков, "
              "в том числе доверенных. Подключённые диски - после "
              "переподключения. Для других устройств - экран блокировки. "
              "Нужны права администратора.",
}


def set_reaction(value):
    if value == state.S.get("reaction", "screen"):
        return False
    if value == "policy" and not security.IS_ADMIN:
        messagebox.showerror(APP_NAME, "Нужны права администратора.")
        return False
    if value == "policy" and not messagebox.askyesno(
            APP_NAME,
            "ВНИМАНИЕ: на этом компьютере перестанут работать ВСЕ флешки "
            "и съёмные диски, в том числе ваши доверенные.\n\n"
            "Запрет хранится в Windows и останется, даже если закрыть "
            "программу. Снять его: выбрать другую реакцию или нажать "
            '"Восстановить систему".\n\n'
            "Запретить все съёмные диски?",
            icon="warning", default="no"):
        return False
    state.S.set("reaction", value)
    policy.sync_policy()
    journal.add(f"Реакция: {REACTIONS[value]}.")
    return True


def mode_note(parent, test_text, admin_text):
    """Плашка, если настройки сейчас не действуют."""
    if state.S.get("mode", "test") != "protection":
        badge(parent, test_text, "warn").pack(anchor="w", pady=(0, 10))
    elif not security.IS_ADMIN:
        badge(parent, admin_text, "danger").pack(anchor="w", pady=(0, 10))


def show_reaction():
    """Режим, реакция и звук - одна страница "Защита"."""
    content = page(REACTION_SCREEN, "Защита",
                   "Режим работы и что делать, когда подключают "
                   "недоверенный накопитель или телефон.")
    mode_note(content, "Тестовый режим: работает только экран блокировки",
              "Нет прав администратора: запрет дисков недоступен")
    body = scroll_area(content)
    lbl(body, "Режим работы", 9, MUTED, bold=True).pack(
        anchor="w", pady=(0, 2))
    radio_group(body, [(value, title, MODE_INFO[value])
                       for value, title in MODE_NAMES.items()],
                state.S.get("mode", "test"), change_mode)
    lbl(body, "Реакция на устройство", 9, MUTED, bold=True).pack(
        anchor="w", pady=(12, 2))
    def reaction_options():
        options = []
        for value, title in REACTIONS.items():
            text = REACTION_INFO[value]
            if value == "policy":
                text += " Сейчас: " + ("включён." if policy.policy_is_set()
                                       else "выключен.")
            options.append((value, title, text))
        return options
    radio_group(body, reaction_options, state.S.get("reaction", "screen"),
                set_reaction)

    lbl(body, "Звук при блокировке", 9, MUTED, bold=True).pack(
        anchor="w", pady=(12, 2))
    radio_group(body, [(value, title, text)
                       for value, (title, text) in SOUND_INFO.items()],
                state.S.get("block_sound", "1"), set_sound)


# Значения совпадают с lockscreen.SOUNDS
SOUND_INFO = {
    "1": ("Тихий сигнал из колонок",
          "Два мягких тона примерно на 18% громкости Windows."),
    "beep": ("Системный сигнал (Beep)",
             "Классический писк компьютера. В Windows XP и Vista звучит "
             "из динамика в корпусе, в Windows 7 и новее Windows "
             "направляет его в колонки. Громкость не регулируется."),
    "0": ("Без звука", "Только экран блокировки."),
}


def set_sound(value):
    if value == state.S.get("block_sound", "1"):
        return False
    state.S.set("block_sound", value)
    journal.add("Звук при блокировке: " + SOUND_INFO[value][0] + ".")
    return True


RESTRICTION_INFO = {
    "restrict_taskmgr": (
        "Запретить диспетчер задач",
        "Не открывается диспетчер задач, в том числе по Ctrl+Shift+Esc."),
    "restrict_cmd": (
        "Запретить командную строку",
        "Не запускаются cmd и файлы .bat/.cmd."),
    "restrict_powershell": (
        "Запретить PowerShell",
        "Не запускаются powershell.exe и powershell_ise.exe. "
        "Надёжнее - \"PowerShell везде\" в запрещённых программах."),
    "restrict_regedit": (
        "Запретить редактор реестра",
        "Не открывается regedit."),
    "restrict_gpedit": (
        "Запретить редактор групповой политики",
        "Не открывается gpedit.msc."),
    "restrict_control_panel": (
        'Запретить панель управления и "Параметры"',
        "Нельзя менять сеть, учётные записи, программы, дату и "
        "оформление. Запреты темы и фона с ним не нужны."),
    "restrict_network": (
        "Запретить настройки сети",
        "Нельзя менять свойства подключений, IP и DNS. Переключаться "
        "между сетями Wi-Fi можно."),
    "restrict_autorun": (
        "Запретить автозапуск с флешек и дисков",
        "Программы с накопителя не запускаются сами при подключении."),
    "restrict_theme": (
        "Запретить смену темы",
        'Недоступен раздел "Темы" в персонализации.'),
    "restrict_wallpaper": (
        "Запретить смену фона рабочего стола",
        'Недоступен раздел "Фон" в персонализации.'),
    "restrict_run": (
        'Запретить окно "Выполнить"',
        'Не открывается Win+R и пункт "Выполнить".'),
    "restrict_msi": (
        "Запретить установку программ (.msi)",
        "Не запускаются установщики .msi. Установщики .exe требуют прав "
        "администратора - их закрывает только обычная учётная запись."),
    "restrict_devmgr": (
        "Запретить диспетчер устройств",
        'Не открываются диспетчер устройств и "Управление компьютером": '
        "через них можно включить отключённое оборудование."),
    "restrict_desktop": (
        "Запретить создавать файлы на рабочем столе",
        "Нельзя сохранить файл, создать папку или ярлык на рабочем "
        "столе. Существующие ярлыки работают. Работы сохраняются на "
        "дисках, например на D:."),
    "restrict_desktop_delete": (
        "Запретить удалять, переименовывать и менять ярлыки",
        "Ярлыки и файлы на рабочем столе нельзя удалить, переименовать, "
        "унести с рабочего стола или изменить в свойствах. Не действует "
        "на учётную запись администратора без UAC."),
    "restrict_desktop_layout": (
        "Запретить переставлять значки",
        "Перетащенный значок сразу возвращается на место. Запоминается "
        "расположение на момент включения: чтобы расставить значки "
        "по-новому, выключите запрет, расставьте и включите снова."),
    "restrict_desktop_hide": (
        "Скрыть все значки рабочего стола",
        "Значки выключаются сразу и не включаются обратно через "
        '"Вид". После перезахода в Windows не работает и щелчок правой '
        "кнопкой по рабочему столу."),
    "restrict_recycle": (
        "Запретить очищать корзину",
        "Удалённое остаётся в корзине: очистить её или удалить из неё "
        "файл нельзя. Восстановить файл из корзины тоже нельзя - это "
        "делает администратор, сняв запрет. Shift+Delete удаляет мимо "
        "корзины."),
}

RESTRICTION_GROUPS = [
    ("Чем можно закрыть программу или обойти запреты",
     ["restrict_taskmgr", "restrict_cmd", "restrict_powershell",
      "restrict_run", "restrict_regedit", "restrict_gpedit",
      "restrict_devmgr"]),
    ("Настройки системы и установка программ",
     ["restrict_control_panel", "restrict_network", "restrict_autorun",
      "restrict_msi"]),
    ("Рабочий стол и оформление",
     ["restrict_desktop", "restrict_desktop_delete",
      "restrict_desktop_layout", "restrict_desktop_hide",
      "restrict_theme", "restrict_wallpaper"]),
]


def toggle_restriction(name):
    if state.S.get(name, "0") == "1":
        state.S.set(name, "0")
    elif not security.IS_ADMIN:
        messagebox.showerror(APP_NAME, "Нужны права администратора.")
        show_restrictions()             # вернуть ползунок как было
        return
    else:
        state.S.set(name, "1")
    policy.sync_restrictions()
    journal.add(RESTRICTION_INFO[name][0] + ": "
                + ("да." if state.S.get(name) == "1" else "нет."))


def show_restrictions():
    body = page(RESTRICT_SCREEN, "Ограничения Windows",
                "Запреты для учеников. Действуют для всех учётных "
                "записей, включая администратора.")
    mode_note(body, "Тестовый режим: ограничения включатся только в режиме "
                    "защиты", "Нет прав администратора: ограничения не "
                              "работают")
    rows = scroll_area(body)
    for group, names in RESTRICTION_GROUPS:
        lbl(rows, group, 9, MUTED, bold=True).pack(anchor="w", pady=(4, 6))
        box = card(rows, 16)
        box.pack(fill="x", pady=(0, 12))
        for name in names:
            title, text = RESTRICTION_INFO[name]
            if not policy.restriction_available(name):
                row = plain(box)
                row.pack(fill="x", pady=7)
                badge(row, "Нет в этой Windows").pack(side="right")
                lbl(row, title, 10, MUTED, bold=True).pack(anchor="w")
                lbl(row, "На этом компьютере нет редактора групповой "
                         "политики (Windows Home).", 9, MUTED).pack(anchor="w")
                continue
            # Включено, должно действовать, но в реестре его нет
            failed = (policy.restriction_wanted(name) and security.IS_ADMIN
                      and not policy.restriction_is_set(name))
            toggle_row(box, title, text, state.S.get(name, "0") == "1",
                       lambda _on, n=name: toggle_restriction(n), wrap=400,
                       note=("Не применено", "warn") if failed else None)
    programs_section(rows)
    box = card(rows, 16)
    box.pack(fill="x", pady=(0, 12))
    make_button(box, "Открыть", disks.show_disks, "secondary",
                small=True).pack(side="right")
    lbl(box, "Видимость дисков", 10, bold=True).pack(anchor="w")
    lbl(box, "Скрыть диски или запретить их открывать.", 9,
        MUTED).pack(anchor="w")
    lbl(rows, 'Снять все ограничения сразу: "Восстановить систему" на '
              'экране "Обзор".', 9, MUTED).pack(anchor="w", pady=(0, 6))


def programs_section(parent):
    lbl(parent, "Запрещённые программы", 9, MUTED, bold=True).pack(
        anchor="w", pady=(4, 6))
    box = card(parent, 16)
    box.pack(fill="x", pady=(0, 12))
    lbl(box, "Программы не запустятся ни из Проводника, ни из командной "
             "строки, ни из PowerShell, в любой папке. Встроенные команды "
             "(del, copy, Stop-Process) так запретить нельзя - их "
             "закрывает только запрет самой командной строки и PowerShell. "
             "Может понадобиться перезаход в Windows.", 9, MUTED,
        wraplength=600).pack(anchor="w", pady=(0, 6))
    blocked = set(policy.blocked_programs())
    for title, text, files in PROGRAM_PRESETS:
        toggle_row(box, title, text, set(files) <= blocked,
                   lambda _on, f=files: toggle_programs(f), wrap=400)

    preset_files = {f for _, _, files in PROGRAM_PRESETS for f in files}
    custom = sorted(blocked - preset_files)
    if custom:
        lbl(box, "Добавлены вручную:", 9, MUTED).pack(anchor="w",
                                                      pady=(8, 2))
    for name in custom:
        row = plain(box)
        row.pack(fill="x", pady=2)
        make_button(row, "Убрать",
                    lambda n=name: toggle_programs([n], refresh=True),
                    "ghost", small=True).pack(side="right")
        lbl(row, name, 10).pack(side="left")

    add = plain(box)
    add.pack(fill="x", pady=(10, 0))
    var = ui.StringVar()
    entry = make_entry(add, var)
    make_button(add, "Запретить", lambda: add_program(var.get()),
                "secondary", small=True).pack(side="right", padx=(8, 0))
    entry.pack(side="left", fill="x", expand=True, ipady=4)
    entry.bind("<Return>", lambda e: add_program(var.get()))
    lbl(box, "Имя файла программы, например taskkill.exe", 8,
        MUTED).pack(anchor="w", pady=(2, 0))


def save_programs(names, refresh=False):
    state.S.set(BLOCKED_PROGRAMS, ",".join(sorted(names)))
    policy.sync_restrictions()
    if refresh:
        show_restrictions()


def toggle_programs(files, refresh=False):
    blocked = set(policy.blocked_programs())
    if set(files) <= blocked:
        blocked -= set(files)
        journal.add("Разрешены программы: " + ", ".join(files) + ".")
    else:
        if not security.IS_ADMIN:
            messagebox.showerror(APP_NAME, "Нужны права администратора.")
            show_restrictions()         # вернуть ползунок как было
            return
        blocked |= set(files)
        journal.add("Запрещены программы: " + ", ".join(files) + ".")
    save_programs(blocked, refresh)


def add_program(text):
    name = text.strip().strip('"').lower()
    name = name.replace("\\", "/").split("/")[-1]       # путь -> имя файла
    if not re.fullmatch(r"[\w.\-]+\.(exe|com|bat|cmd|vbs|js|msc|hta)",
                        name):
        messagebox.showerror(APP_NAME, "Укажите имя файла программы, "
                                       "например taskkill.exe.")
        return
    if name in PROTECTED_PROGRAMS:
        messagebox.showerror(APP_NAME, f"{name} нельзя запретить: без неё "
                                       "не работает Windows или сама "
                                       "программа.")
        return
    if name in policy.blocked_programs():
        show_restrictions()             # уже запрещена
    else:
        toggle_programs([name], refresh=True)


MODE_INFO = {
    "test": "Работает только экран блокировки. Извлечение, запрет дисков "
            "и ограничения Windows не включаются. Можно сбросить все "
            "настройки.",
    "protection": "Для компьютеров учеников. Работают выбранная реакция "
                  "и ограничения Windows.",
}


def show_mode():
    show_reaction()                 # режим - на странице "Защита"
