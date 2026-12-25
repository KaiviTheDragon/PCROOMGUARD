"""Обслуживание."""

import json
import os
import subprocess
import shutil
import sys
from ctypes import wintypes
from pathlib import Path
from src.common.ui import filedialog, messagebox

from src.common import autostart
from src.common import dashboard
from src.common import journal
from src.common import lockscreen
from src.common import network
from src.common import policy
from src.common import screens
from src.common import security
from src.common import state
from src.common.config import APP_NAME, APP_VERSION, AUTOSTART_FORMAT, CLASS_KEY_SETTING, DATA_DIR, EXE_NAMES, EXPORT_KEYS, INSTALL_DIR, MUTED, ROLE_ADMIN, ROLE_STUDENT, SERVICE_SCREEN, UPDATE_PUBLIC
from src.common.winapi import K32
from src.common.widgets import card, lbl, make_button, plain, scroll_area, toggle_row


def section(parent, title):
    lbl(parent, title, 9, MUTED, bold=True).pack(anchor="w", pady=(4, 6))
    box = card(parent, 16)
    box.pack(fill="x", pady=(0, 12))
    return box


def action(parent, title, description, button, command, kind="secondary"):
    row = plain(parent)
    row.pack(fill="x", pady=6)
    make_button(row, button, command, kind, small=True).pack(
        side="right", padx=(16, 0))
    text = plain(row)
    text.pack(side="left", fill="x", expand=True)
    lbl(text, title, 10, bold=True).pack(anchor="w")
    lbl(text, description, 9, MUTED, wraplength=440).pack(anchor="w")


def open_help():
    from src.common import infopages
    infopages.show_help()


def admin_pc_section(body):
    """Автозагрузка и уведомления администратора."""
    box = section(body, "Этот компьютер")
    toggle_row(box, "Запускать при входе в Windows",
               "Программа администратора будет открываться сама.",
               state.S.get("autorun_enabled", "0") == "1",
               toggle_admin_autostart)
    action(box, "Ярлык на рабочем столе",
           "Создать ярлык программы на рабочем столе этого ПК.",
           "Создать", create_shortcut)
    if state.ROLE != ROLE_ADMIN:
        return
    from src.admin import classroom
    box = section(body, "Уведомления")
    for key, title, text in classroom.NOTIFY:
        toggle_row(box, title, text or " ", classroom.notify_on(key),
                   lambda on, k=key: state.S.set(k, "1" if on else "0"))


def toggle_admin_autostart(on):
    try:
        if on:
            autostart.enable_autostart()
        else:
            autostart.disable_autostart()
        state.S.set("autorun_enabled", "1" if on else "0")
        journal.add("Автозагрузка " + ("включена." if on else "выключена."))
    except Exception as error:
        messagebox.showerror(APP_NAME, "Не удалось изменить автозагрузку:\n"
                                       f"{error}")
        show_service()


def create_shortcut():
    """Ярлык через WScript.Shell - есть во всех Windows."""
    desktop = policy.desktop_folders()
    if not desktop:
        messagebox.showerror(APP_NAME, "Не найден рабочий стол.")
        return
    if getattr(sys, "frozen", False):
        target, args = sys.executable, ""
    else:
        target = sys.executable.replace("python.exe", "pythonw.exe")
        args = f'"{Path(sys.argv[0]).resolve()}"'
    link = os.path.join(desktop[0], f"{APP_NAME}.lnk")
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut("
              f"'{link}');$s.TargetPath='{target}';"
              f"$s.Arguments='{args}';$s.WorkingDirectory="
              f"'{os.path.dirname(target)}';$s.Save()")
    result = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                            capture_output=True, creationflags=0x08000000)
    if result.returncode != 0 or not os.path.exists(link):
        messagebox.showerror(APP_NAME, "Не удалось создать ярлык:\n"
                             + result.stderr.decode("oem", "replace")[-300:])
        return
    journal.add("Создан ярлык на рабочем столе.")
    messagebox.showinfo(APP_NAME, "Ярлык создан.")


def class_section(body):
    from src.admin import classroom
    from src.admin import updates
    from src.admin import backup
    box = section(body, "Резервная копия ключей")
    action(box, "Сохранить резервную копию",
           "Ключ класса и ключи обновлений в файле с паролем. Без них, "
           "если этот ПК сломается, управлять классом не получится.",
           "Сохранить", backup.save_backup, "primary")
    action(box, "Восстановить из копии",
           "Например, после переустановки Windows на этом ПК.",
           "Восстановить", backup.restore_backup)
    box = section(body, "Сеть класса")
    action(box, "Обновить программу учеников",
           "Отправить новый exe на компьютеры класса (выбранные в "
           "\"Классе\" или все).", "Обновить", updates.start_update,
           "primary")
    action(box, "Файл подключения",
           "Ключи для подключения ученических ПК к этому классу.",
           "Сохранить", classroom.save_connection_file)
    action(box, "Новый ключ класса",
           "Старый ключ перестанет действовать, файл подключения нужно "
           "будет загрузить на все ПК заново.", "Создать",
           classroom.new_key)
    action(box, "Выключить сеть класса на этом ПК",
           "Удалить ключ класса с этого компьютера.", "Выключить",
           classroom.disable_network, "danger")


def show_service():
    content = dashboard.page(
        SERVICE_SCREEN, "Обслуживание",
        "Установка, пароль, сброс и удаление." if state.ROLE == ROLE_ADMIN
        else "Пароль, перенос настроек на другие компьютеры, сброс и "
             "удаление.")
    body = scroll_area(content)

    box = section(body, "Установка")
    if running_installed():
        lbl(box, f"Программа установлена: {installed_exe()}", 9,
            MUTED, wraplength=560).pack(anchor="w")
    else:
        action(box, "Установить на этот компьютер",
               f"Скопировать программу в {INSTALL_DIR} и запускать "
               "оттуда. Ученик с обычной учётной записью не сможет её "
               "удалить или подменить.", "Установить", install, "primary")

    box = section(body, "Пароль")
    action(box, "Сменить пароль", "Нужен текущий пароль.", "Сменить",
           screens.change_password_dialog)
    action(box, "Новый код восстановления",
           "Код нужен, если забыли пароль. Старый код перестанет "
           "действовать." + ("" if security.has_recovery_code()
                             else " Код ещё не создан."),
           "Создать", new_recovery_code,
           "secondary" if security.has_recovery_code() else "primary")

    if state.ROLE == ROLE_STUDENT:
        transfer_section(body)
    else:
        admin_pc_section(body)
    if state.ROLE == ROLE_ADMIN:
        class_section(body)

    box = section(body, "Справка")
    action(box, "Справка и о программе",
           "Как пользоваться программой, горячие клавиши, разработчик.",
           "Открыть", open_help)

    box = section(body, "Сброс и удаление")
    action(box, "Сбросить всё",
           "Удалить пароль, настройки и журнал. Только в тестовом режиме."
           if state.ROLE != ROLE_ADMIN else
           "Удалить пароль, ключи класса и обновлений, журнал.",
           "Сбросить", reset_all_settings, "danger")
    action(box, "Удалить программу с компьютера",
           "Снять все запреты Windows, убрать автозагрузку, удалить "
           "настройки и журнал. Файл программы удалите вручную.",
           "Удалить", uninstall, "danger")


def transfer_section(body):
    box = section(body, "Перенос настроек")
    action(box, "Сохранить настройки в файл",
           "Доверенные накопители, реакция, режим, ограничения, скрытие "
           "дисков, ключ класса. Пароль в файл не попадает. Храните файл "
           "как пароль: с ключом класса можно управлять компьютерами.",
           "Сохранить",
           export_settings)
    action(box, "Загрузить настройки из файла",
           "Заменит настройки этого компьютера. Пароль останется "
           "прежним.", "Загрузить", import_settings)


def installed_exe():
    return INSTALL_DIR / EXE_NAMES[state.ROLE]


def running_installed():
    """Запущена ли установленная копия из Program Files."""
    if not getattr(sys, "frozen", False):
        return False
    try:
        return Path(sys.executable).resolve() == installed_exe().resolve()
    except OSError:
        return False


def install():
    if not getattr(sys, "frozen", False):
        messagebox.showerror(APP_NAME, "Установка работает только для "
                                       "собранного exe-файла программы.")
        return
    if not security.IS_ADMIN:
        messagebox.showerror(APP_NAME, "Нужны права администратора.")
        return
    if not messagebox.askyesno(
            APP_NAME,
            f"Установить программу в {INSTALL_DIR}?\n\n"
            "- Программа будет запускаться оттуда, автозагрузка "
            "переключится на новую копию.\n"
            "- Настройки, пароль и журнал останутся прежними.\n"
            "- Программа перезапустится и будет работать в трее.\n\n"
            f"После этого файл {sys.executable} можно удалить."):
        return
    try:
        INSTALL_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sys.executable, str(installed_exe()))
        autostart.enable_autostart(installed_exe())
        state.S.set("autorun_enabled", "1")
        state.S.set("autorun_format", AUTOSTART_FORMAT)
    except Exception as error:
        messagebox.showerror(APP_NAME, f"Не удалось установить:\n{error}")
        return
    journal.add(f"Программа установлена в {INSTALL_DIR}.")
    messagebox.showinfo(APP_NAME, "Программа установлена и сейчас "
                                  "перезапустится из новой папки.")
    # Иначе новая копия решит, что программа уже запущена
    security.release_single_instance()
    try:
        security.start_copy(installed_exe())
    except OSError as error:
        messagebox.showerror(APP_NAME, "Установка прошла, но новую копию "
                                       f"запустить не удалось:\n{error}")
        return
    state.root.destroy()


def schedule_installed_removal():
    """Запущенный exe удалится при перезагрузке."""
    K32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR,
                                wintypes.DWORD]
    K32.MoveFileExW.restype = wintypes.BOOL
    for path in (installed_exe(), INSTALL_DIR):   # сначала файл, потом папка
        K32.MoveFileExW(str(path), None, 0x4)      # DELAY_UNTIL_REBOOT


def new_recovery_code():
    if security.has_recovery_code() and not messagebox.askyesno(
            APP_NAME, "Создать новый код восстановления?\n\n"
                      "Старый код перестанет действовать."):
        return
    code = security.new_recovery_code()
    journal.add("Создан новый код восстановления.")
    screens.show_recovery_code(code, show_service)


def export_settings():
    path = filedialog.asksaveasfilename(
        parent=state.root, title="Сохранить настройки",
        defaultextension=".json", initialfile="pcroomguard-settings.json",
        filetypes=[("Настройки PCROOMGUARD", "*.json")])
    if not path:
        return
    data = {"app": APP_NAME, "version": APP_VERSION,
            "settings": {k: state.S.get(k) for k in EXPORT_KEYS
                         if state.S.get(k) is not None}}
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError as error:
        messagebox.showerror(APP_NAME, f"Не удалось сохранить файл:\n{error}")
        return
    journal.add(f"Настройки сохранены в файл {path}")
    messagebox.showinfo(APP_NAME, "Настройки сохранены.\n\nНа другом "
                                  'компьютере: "Обслуживание" - "Загрузить '
                                  'настройки из файла".')


def import_settings():
    path = filedialog.askopenfilename(
        parent=state.root, title="Загрузить настройки",
        filetypes=[("Настройки PCROOMGUARD", "*.json")])
    if not path:
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        values = data["settings"]
        if data.get("app") != APP_NAME or not isinstance(values, dict):
            raise ValueError("это не файл настроек PCROOMGUARD")
    except (OSError, ValueError, KeyError, TypeError) as error:
        messagebox.showerror(APP_NAME, f"Не удалось прочитать файл:\n{error}")
        return
    if set(values) <= {CLASS_KEY_SETTING, UPDATE_PUBLIC}:
        question = ("Подключить этот компьютер к классу?\n\n"
                    "После этого им можно будет управлять с компьютера "
                    "администратора. Остальные настройки не изменятся.")
    else:
        question = ("Загрузить настройки из файла?\n\n"
                    "Текущие настройки этого компьютера будут заменены. "
                    "Пароль останется прежним.")
    if not messagebox.askyesno(APP_NAME, question):
        return

    # Ключ обновлений - только если его ещё нет
    public = values.get(UPDATE_PUBLIC)
    if public and not state.S.get(UPDATE_PUBLIC):
        state.S.set(UPDATE_PUBLIC, str(public))
        journal.add("Получен ключ проверки обновлений из файла.")
    problem = apply_values(values)
    if problem:
        messagebox.showerror(APP_NAME, problem)
        return
    journal.add(f"Настройки загружены из файла {path}")
    messagebox.showinfo(APP_NAME, "Настройки загружены.")
    dashboard.show_dashboard()


def apply_values(values):
    """Сохраняет набор атомарно; при ошибке применения возвращает настройки."""
    values = {k: str(v) for k, v in values.items() if k in EXPORT_KEYS}
    autorun_before = state.S.get("autorun_enabled", "0")
    previous = {key: state.S.get(key) for key in values}
    state.S.set_many(values)
    try:
        policy.sync_policy()
        network.start()
        if state.S.get('autorun_enabled', '0') != autorun_before:
            if state.S.get('autorun_enabled') == '1':
                autostart.enable_autostart()
            else:
                autostart.disable_autostart()
    except Exception as error:
        state.S.set_many({key: value for key, value in previous.items() if value is not None},
                         delete=[key for key, value in previous.items() if value is None])
        try:
            policy.sync_policy()
            if 'autorun_enabled' in values:
                (autostart.enable_autostart if autorun_before == '1' else autostart.disable_autostart)()
        except Exception as rollback_error:
            return f'Настройки возвращены. Проверьте ограничения Windows: {error}; {rollback_error}'
        return f'Изменения отменены: {error}'
    return None


def reset_all_settings():
    if state.S.get("mode", "test") != "test":
        messagebox.showerror(APP_NAME, "Сбросить всё можно только в "
                                       'тестовом режиме: раздел "Защита".')
        return
    if not messagebox.askyesno(
            APP_NAME,
            "Полностью сбросить PCROOMGUARD?\n\n"
            "Будут удалены пароль, код восстановления, все настройки и "
            "журнал.", icon="warning", default="no"):
        return
    try:
        state.S.set("usb_guard_enabled", "0")
        policy.sync_policy()            # снимет всё, что ставила программа
        state.S.clear()
        state.S.clear_events()
        lockscreen.close_blocker()
        try:
            autostart.disable_autostart()
        except Exception:
            pass
        messagebox.showinfo(
            APP_NAME, "Настройки удалены. Откроется первоначальная настройка.")
        screens.show_setup()
    except Exception as error:
        messagebox.showerror(APP_NAME, f"Не удалось выполнить сброс:\n{error}")


def uninstall():
    if not security.IS_ADMIN:
        messagebox.showerror(APP_NAME, "Нужны права администратора.")
        return
    if not messagebox.askyesno(
            APP_NAME,
            "Удалить PCROOMGUARD с этого компьютера?\n\n"
            "- Будут сняты запрет съёмных дисков, все ограничения Windows "
            "и скрытие дисков.\n"
            "- Будет убрана автозагрузка.\n"
            "- Будут удалены настройки, пароль и журнал.\n"
            "- Установленная копия в Program Files удалится (если "
            "запущена она - при перезагрузке).\n\n"
            "Программа закроется. Если запускали exe с другого диска, "
            "его удалите вручную.", icon="warning", default="no"):
        return

    problems = []
    state.S.set("usb_guard_enabled", "0")
    state.S.set("mode", "test")
    lockscreen.close_blocker()
    for step, run in (("запрет дисков", lambda: policy.set_policy(False)),
                      ("ограничения", policy.remove_all_restrictions),
                      ("автозагрузка", autostart.disable_autostart),
                      ("брандмауэр", network.close_firewall)):
        try:
            run()
        except Exception as error:
            problems.append(f"{step}: {error}")
    state.S.close()
    shutil.rmtree(DATA_DIR, ignore_errors=True)
    if DATA_DIR.exists():
        problems.append(f"не удалось удалить папку {DATA_DIR}")
    if running_installed():
        schedule_installed_removal()
    elif INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR, ignore_errors=True)
        if INSTALL_DIR.exists():
            problems.append(f"не удалось удалить папку {INSTALL_DIR}")

    text = "Программа удалена с компьютера."
    if running_installed():
        text += ("\n\nФайл программы в Program Files удалится при "
                 "следующей перезагрузке.")
    if problems:
        text += "\n\nНе всё получилось:\n" + "\n".join(problems)
    messagebox.showinfo(APP_NAME, text)
    state.root.destroy()
