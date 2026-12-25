"""Команды с ПК администратора."""

import os
import re
import socket
import sys
import time

from src.common import dashboard
from src.common import devices
from src.common import disks
from src.common import guard
from src.common import journal
from src.common import screen_stream
from src.common import lockscreen
from src.common import logs
from src.common import maintenance
from src.common import network
from src.common import policy
from src.student import remote_exec
from src.student import terminal
from src.common import security
from src.common import signing
from src.common import sites
from src.student import tools
from src.common import state
from src.common import widgets
from src.common.config import APP_VERSION, PROTOCOL_VERSION, CLASS_KEY_SETTING, DISKS_SCREEN, EXPORT_KEYS, MODE_SCREEN, OVERVIEW_SCREEN, REACTION_SCREEN, RESTRICT_SCREEN, SERVICE_SCREEN, UPDATE_PUBLIC

RESTART_WAIT_SEC = 60       # сколько ждать, что обновлённая копия запустилась
ROLLBACK_TRIES = 10
_last_unknown = set()
FROM_TEACHER = " (с ПК администратора)"
# Удалённо - всё, кроме ключа класса и доверенных накопителей
REMOTE_KEYS = [k for k in EXPORT_KEYS
               if k not in (CLASS_KEY_SETTING, "allowed_drives")]


def update_snapshot():
    """Состояние этого ПК для ответов на поиск. Раз в секунду."""
    snapshot = {
        "name": socket.gethostname(),
        "user": os.environ.get("USERNAME", ""),
        "version": APP_VERSION,
        "protocol": PROTOCOL_VERSION,
        "secure": True,
        "device_id": state.S.get('device_id', ''),
        "capabilities": sorted(set(network.handlers) | set(network.thread_handlers)
                               | set(network.stream_handlers)),
        "update": {'status': state.S.get('update_status', ''),
                   'target': state.S.get('pending_update_version', ''),
                   'error': state.S.get('update_error', '')},
        "guard": guard.usb_guard_active(),
        "mode": state.S.get("mode", "test"),
        "locked": lockscreen.blocker is not None,
        "teacher_lock": lockscreen.teacher_lock,
        "unknown": list(guard.unknown_names),
        "admin": security.IS_ADMIN,
        "requests": sites.pending(),
    }
    network.set_snapshot(snapshot)
    unknown = set(snapshot["unknown"])
    if unknown - _last_unknown:
        network.alert_admin("device", "чужое устройство")
    _last_unknown.clear()
    _last_unknown.update(unknown)


def refresh_screen():
    if state.root.state() != "normal":
        return
    pages = {
        OVERVIEW_SCREEN: dashboard.show_dashboard,
        REACTION_SCREEN: dashboard.show_reaction,
        RESTRICT_SCREEN: dashboard.show_restrictions,
        MODE_SCREEN: dashboard.show_mode,
        DISKS_SCREEN: disks.show_disks,
        SERVICE_SCREEN: maintenance.show_service,
    }
    page = pages.get(widgets.screen_name)
    if page:
        page()


def cmd_status():
    update_snapshot()
    return network.get_snapshot()


def cmd_lock():
    lockscreen.set_teacher_lock(True)
    lockscreen.close_blocker()
    lockscreen.show_blocker()
    journal.add("Компьютер заблокирован" + FROM_TEACHER + ".")
    return cmd_status()


def cmd_unlock():
    lockscreen.set_teacher_lock(False)
    lockscreen.close_blocker()
    guard.check_usb()               # чужое устройство - экран вернётся
    journal.add("Компьютер разблокирован" + FROM_TEACHER + ".")
    return cmd_status()


def cmd_protection(on):
    """Вкл - режим защиты и USB-защита, выкл - тестовый режим."""
    state.S.set_many({'mode': 'protection' if on else 'test', 'usb_guard_enabled': '1' if on else '0'})
    policy.sync_policy()
    if not on and not lockscreen.teacher_lock:
        lockscreen.close_blocker()
    journal.add("Защита " + ("включена" if on else "выключена")
                + " полностью" + FROM_TEACHER + ".")
    refresh_screen()
    return cmd_status()


def cmd_guard(on):
    """Только USB-защита."""
    state.S.set("usb_guard_enabled", "1" if on else "0")
    policy.sync_policy()
    if not on and not lockscreen.teacher_lock:
        lockscreen.close_blocker()
    journal.add("USB-защита " + ("включена" if on else "выключена")
                + FROM_TEACHER + ".")
    refresh_screen()
    return cmd_status()


def cmd_allow(forever):
    names, unreadable = lockscreen.allow_unknown(bool(forever), FROM_TEACHER)
    if not unreadable and not lockscreen.teacher_lock:
        lockscreen.close_blocker()
    return {"allowed": names, "unreadable": unreadable}


def cmd_get_settings():
    """Всё, что нужно редактору настроек на ПК администратора."""
    return {
        "values": {k: state.S.get(k) for k in REMOTE_KEYS
                   if state.S.get(k) is not None},
        "drives": disks.present_drives(),
        "gpedit": policy.gpedit_available(),
        "allowed": len(devices.get_allowed()),
    }


def cmd_apply_settings(values):
    values = {k: v for k, v in dict(values).items() if k in REMOTE_KEYS}
    problem = maintenance.apply_values(values)
    if problem:
        raise RuntimeError(problem)
    journal.add(f"Получены настройки ({len(values)})" + FROM_TEACHER + ".")
    refresh_screen()
    return {"applied": len(values), "problem": problem}


def cmd_journal(limit=100):
    return [[ts, text] for ts, text in state.S.events(int(limit))]


def cmd_activity(limit=500, kinds=None):
    return [list(row) for row in state.S.activity(int(limit), kinds)]


def cmd_site_answer(id, minutes):
    return {"ok": sites.answer(int(id), int(minutes))}


def cmd_set_update_key(public):
    """Ключ принимается, только если его ещё нет."""
    if state.S.get(UPDATE_PUBLIC):
        return {"set": False}
    if not signing.key_from_text(public):
        raise ValueError("неверный ключ")
    state.S.set(UPDATE_PUBLIC, public)
    journal.add("Получен ключ проверки обновлений" + FROM_TEACHER + ".")
    return {"set": True}



def version_tuple(version):
    return tuple(int(part) for part in version.split("."))


def update_check(version, sha256, signature):
    """Возвращает (путь для файла, None) или (None, причина)."""
    if not getattr(sys, "frozen", False):
        return None, "обновление работает только для собранного exe"
    public = signing.key_from_text(state.S.get(UPDATE_PUBLIC, ""))
    if not public:
        return None, "на этом ПК нет ключа проверки обновлений"
    try:
        newer = version_tuple(version) > version_tuple(APP_VERSION)
    except ValueError:
        return None, "неверный номер версии"
    if not newer:
        return None, (f"версия {version} не новее установленной "
                      f"{APP_VERSION}")
    if not re.fullmatch("[0-9a-f]{64}", sha256):
        return None, "неверный хэш файла"
    if not signing.verify(public, signing.update_message(version, sha256),
                          signature):
        return None, "подпись неверна"
    return sys.executable + ".new", None


def update_install(new_path, version):
    """Подмена exe: старый -> .old, новый на его место."""
    target = sys.executable
    old = target + ".old"
    state.S.set_many({'pending_update_version': version, 'update_status': 'installing', 'update_error': ''})
    try:
        os.remove(old)
    except OSError:
        pass
    try:
        os.rename(target, old)
        try:
            os.rename(new_path, target)
        except OSError:
            os.rename(old, target)
            raise
    except OSError as error:
        state.S.set_many({'update_status': 'failed', 'update_error': str(error)})
        raise
    state.S.set('update_status', 'restarting')
    journal.add(f"Программа обновлена по сети: {APP_VERSION} -> "
                f"{version}.")
    state.root.after(1500, restart)     # сначала ответить администратору
    return {"version": version}


restarting = False          # выход ради обновления: DNS сети не трогать


def restart():
    """Закрыться после запуска новой копии, иначе откат."""
    global restarting
    restarting = True
    network.stop()                      # порты нужны новой копии
    sites.stop_server()
    security.release_single_instance()  # мьютекс тоже
    try:
        child, token = security.start_copy(sys.executable)
    except OSError:
        logs.log_error("restart after update")
        roll_back("не удалось запустить")
        return
    wait_for_copy(child, token, time.time() + RESTART_WAIT_SEC)


def wait_for_copy(child, token, deadline):
    if security.copy_started(token):
        state.root.destroy()
        return
    if child.poll() is None and time.time() < deadline:
        state.root.after(1000, wait_for_copy, child, token, deadline)
        return
    try:
        child.kill()
    except OSError:
        pass
    roll_back("не запустилась" if child.poll() is not None
              else f"не ответила за {RESTART_WAIT_SEC} с")


def roll_back(reason, attempt=0):
    """Вернуть exe этой версии из .old."""
    target = sys.executable
    try:
        if os.path.exists(target):
            bad = target + ".bad"
            if os.path.exists(bad):
                os.remove(bad)
            os.rename(target, bad)
        os.rename(target + ".old", target)
    except OSError:
        if attempt < ROLLBACK_TRIES:
            state.root.after(2000, roll_back, reason, attempt + 1)
            return
        logs.log_error("roll back update")
        state.S.set_many({'update_status': 'rollback_failed',
                          'update_error': 'Не удалось восстановить прежний EXE: ' + reason})
        security.acquire_single_instance()
        network.start()
        resume_sites()
        journal.add('Не удалось восстановить прежний EXE после неудачного обновления. Требуется ручная проверка.')
        return
    security.acquire_single_instance()
    state.S.set_many({'update_status': 'rolled_back', 'update_error': reason})
    network.start()
    resume_sites()
    journal.add(f"Новая версия {reason}. Оставлена версия {APP_VERSION}.")


def resume_sites():
    """Обновление не состоялось - эта копия работает дальше: сервер
    страницы блокировки был остановлен перед перезапуском, вернуть."""
    global restarting
    restarting = False
    try:
        sites.sync()
    except Exception:
        logs.log_error("sites after rollback")


network.update_handlers.update({"check": update_check,
                                "install": update_install})
screen_stream.register()
terminal.register()
network.stream_handlers[tools.DEMO_COMMAND] = tools.serve_demo
network.thread_handlers.update({
    "exec": remote_exec.cmd_exec,
    "inventory": tools.cmd_inventory, "file_put": tools.cmd_file_put,
    "file_list": tools.cmd_file_list, "file_read": tools.cmd_file_read,
})
network.handlers.update({
    "status": cmd_status, "lock": cmd_lock, "unlock": cmd_unlock,
    "protection": cmd_protection, "guard": cmd_guard, "allow": cmd_allow,
    "get_settings": cmd_get_settings, "apply_settings": cmd_apply_settings,
    "journal": cmd_journal, "activity": cmd_activity,
    "set_update_key": cmd_set_update_key, "site_answer": cmd_site_answer,
    "message": tools.cmd_message,
})
