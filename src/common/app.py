"""Запуск программы."""

import os
import sys
import signal
from src.common import ui
from src.common.ui import messagebox

from src.common import activity
from src.common import logs
from src.common import autostart
from src.common import devices
from src.common import guard
from src.common import journal
from src.common import lockscreen
from src.common import network
from src.common import policy
from src.common import screens
from src.common import security
from src.common import settings
from src.common import state
from src.common import tray
from src.common import widgets
from src.common.config import APP_NAME, APP_VERSION, BG, BLOCKED_PROGRAMS, DB_PATH, DRIVE_POLICIES, ICON_PATH, RESTRICTIONS, ROLE_TITLES, ROLE_ADMIN, ROLE_STUDENT, TICK_MS

STARTED_AFTER_MS = 5000
LEFTOVERS_AFTER_MS = 120000


def preload():
    """Все модули - сразу при запуске. В exe PyInstaller модули читаются из
    файла при первом импорте, а при обновлении файл подменяется: поздний
    импорт прочитал бы уже новый exe (zlib error -3)."""
    import importlib
    import pkgutil
    packages = ["src.common", "src.student"]
    if state.ROLE == ROLE_ADMIN:
        packages.append("src.admin")
    for package_name in packages:
        package = importlib.import_module(package_name)
        for module in pkgutil.iter_modules(package.__path__):
            if module.name != "main":
                importlib.import_module(f"{package_name}.{module.name}")
    for name in ("encodings.oem", "encodings.cp866", "encodings.cp1251",
                 "encodings.idna", "encodings.utf_16", "encodings.latin_1",
                 "encodings.ascii", "encodings.utf_8_sig", "json.decoder",
                 "urllib.parse", "concurrent.futures.thread",
                 "tkinter.filedialog", "tkinter.messagebox",
                 "tkinter.commondialog", "tkinter.simpledialog",
                 "tkinter.font"):
        try:
            importlib.import_module(name)
        except ImportError:
            pass


def main(role=ROLE_ADMIN):
    state.ROLE = role
    preload()
    # До UAC, чтобы повторный запуск не показывал окно UAC
    if not security.acquire_single_instance():
        return          # уже запущена - второй экземпляр молча закрывается

    if not security.IS_ADMIN and "--no-elevate" not in sys.argv:
        security.release_single_instance()      # мьютекс нужен новому процессу
        if security.relaunch_as_admin():
            return      # перезапущено с правами администратора
        if not security.acquire_single_instance():
            return

    state.root = ui.Root()
    # Окно открывается по Ctrl+Shift+F12 или из трея
    state.root.withdraw()
    # Ошибка в кнопке - в журнал ошибок, а не молча
    def report_ui_error(*exc):
        logs.log_error('интерфейс')
        if state.root.winfo_exists() and state.root.state() == 'normal':
            messagebox.showerror(APP_NAME, f'Не удалось выполнить действие:\n{exc[1]}')
    state.root.report_callback_exception = report_ui_error
    state.root.configure(bg=BG)
    state.root.title(f"{APP_NAME} - {ROLE_TITLES.get(role, '')}")
    if ICON_PATH.exists():
        try:
            state.root.iconbitmap(default=str(ICON_PATH))
        except ui.UIError:
            pass
    state.root.protocol("WM_DELETE_WINDOW", guard.hide_window)
    state.root.bind("<Unmap>", guard.on_unmap)
    for seq in ("<Key>", "<Button>", "<Motion>"):
        state.root.bind_all(seq, widgets.touch, add="+")

    try:
        state.S = settings.Settings(DB_PATH)
    except Exception as error:
        hint = ("" if security.IS_ADMIN else
                "\n\nПапка настроек доступна только администраторам. "
                "Запустите программу от имени администратора.")
        messagebox.showerror(APP_NAME,
                             f"Не удалось открыть настройки:\n{error}{hint}")
        state.root.destroy()
        return

    remove_update_leftovers()
    settings.migrate_settings()
    if state.S.get('pending_update_version') == APP_VERSION:
        state.S.set_many({'update_status': 'started', 'update_error': ''})
    journal.add("Программа запущена.")
    settings.protect_data_dir()
    devices.init_drive_errors()
    if role == ROLE_ADMIN:
        disable_local_protection()      # свой ПК не ограничивают
    else:
        policy.sync_policy()
    autostart.refresh_autostart()
    if role == ROLE_STUDENT:
        # Блокировка с ПК администратора - и после перезапуска
        lockscreen.teacher_lock = state.S.get("teacher_lock") == "1"
        prepare_snapshot()
    network.start()                 # только у ученика, если задан ключ
    if role == ROLE_ADMIN:
        from src.admin import classroom
        network.start_alerts(classroom.on_alert)
    if role != ROLE_ADMIN:
        activity.start()
    for name in ("SIGINT", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), guard.on_interrupt)

    if security.is_initialized():
        screens.show_login(show=role != ROLE_STUDENT)
    else:
        screens.show_setup()            # первый запуск - мастер настройки

    tray.start_tray()
    state.root.after(TICK_MS, guard.tick)
    state.root.after(15, network.pump)
    # Сигнал старой копии, что обновление запустилось
    state.root.after(STARTED_AFTER_MS, security.signal_started)
    state.root.after(LEFTOVERS_AFTER_MS, remove_update_leftovers)
    try:
        state.root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        tray.remove_tray_icon()
        lockscreen.close_blocker()
        from src.student import agent
        if role == ROLE_STUDENT and not agent.restarting:
            try:
                # Без программы свой DNS не отвечает: прежний DNS на место,
                # иначе у ученика не откроется ни один сайт
                from src.common import sites
                sites.set_local_dns(False)
            except Exception:
                logs.log_error("sites dns on exit")
        state.S.close()


def prepare_snapshot():
    """Состояние готово до первого ответа в сеть. Ошибка здесь не должна
    мешать запуску: сервер ответит краткими сведениями."""
    from src.student import agent
    try:
        agent.update_snapshot()
    except Exception:
        logs.log_error("first snapshot")


def disable_local_protection():
    """Снять с ПК администратора запреты прошлых версий."""
    S = state.S
    values = dict(usb_guard_enabled='0', mode='test')
    values.update({name: '0' for name in RESTRICTIONS})
    values.update({name: '' for name in DRIVE_POLICIES})
    values[BLOCKED_PROGRAMS] = ''
    S.set_many(values)
    policy.sync_policy()


def remove_update_leftovers():
    """Остатки обновления: .old, .new, .bad."""
    if not getattr(sys, "frozen", False):
        return
    for suffix in (".old", ".new", ".bad"):
        try:
            os.remove(sys.executable + suffix)
        except OSError:
            pass
