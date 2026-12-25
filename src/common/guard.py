"""Главный цикл."""

import time

from src.common import activity
from src.student import agent
from src.common import desktop
from src.common import devices
from src.common import eject
from src.common import journal
from src.common import lockscreen
from src.common import logs
from src.common import network
from src.common import policy
from src.common import screens
from src.common import security
from src.common import sites
from src.common import state
from src.student import tools
from src.common import tray
from src.common import widgets
from src.common.config import DRIVE_SCREEN, IDLE_LOCK_SEC, KIND_NET, KIND_PHONE, PRIVATE_SCREENS, RESCAN_DELAYS, ROLE_STUDENT, SAFETY_SCAN_SEC, TICK_MS
from src.common.winapi import USER32


prev_f12 = False
last_emergency = 0.0
scan_times = []             # когда проверить устройства после события
next_safety_scan = 0.0
next_second = 0.0
unknown_present = False     # при прошлой проверке было чужое устройство
stop_requested = False      # выставляется Ctrl+C / Ctrl+Break
eject_attempts = {}         # ключ накопителя -> число попыток извлечения


logged_unknown = set()      # чужие устройства, уже записанные в журнал
unknown_names = []          # их названия - для ПК администратора


def usb_guard_active():
    return state.S.get("usb_guard_enabled", "0") == "1"


def close_unless_teacher():
    if not lockscreen.teacher_lock:
        lockscreen.close_blocker()


def check_usb():
    global unknown_present, unknown_names
    if state.ROLE != ROLE_STUDENT:      # защищает только программа ученика
        return
    if not usb_guard_active():
        unknown_present = False
        unknown_names = []
        close_unless_teacher()
        eject_attempts.clear()
        return

    if widgets.screen_name == DRIVE_SCREEN and state.root.state() == "normal":
        return

    unknown = devices.find_unknown_drives()
    # С чужим устройством - проверка раз в секунду
    unknown_present = bool(unknown)
    for key in list(eject_attempts):
        if key not in unknown:
            del eject_attempts[key]
    # В журнал - один раз на каждое подключение
    for key, (letter, label, _, _) in unknown.items():
        if key not in logged_unknown:
            journal.add("Подключено недоверенное устройство: "
                        + (devices.drive_title(letter, label) or key))
    logged_unknown.intersection_update(unknown)
    logged_unknown.update(unknown)
    unknown_names = [devices.drive_title(letter, label) or key
                     for key, (letter, label, _, _) in unknown.items()]
    if not unknown:
        close_unless_teacher()
        return

    # При извлечении экран - только если извлечь не вышло
    need_screen = True
    if policy.reaction() == "eject":
        need_screen = False
        for key, (letter, label, internal, kind) in unknown.items():
            if internal or kind in (KIND_PHONE, KIND_NET):
                need_screen = True
                continue
            eject_attempts[key] = eject_attempts.get(key, 0) + 1
            eject.eject_in_background(letter)
            if eject_attempts[key] >= 3:
                need_screen = True

    if not need_screen:
        close_unless_teacher()
    elif lockscreen.blocker is None:
        lockscreen.show_blocker()
    else:
        lockscreen.raise_blocker()


# Ctrl+Shift+F12 - вход, Ctrl+Alt+F12 дважды - выход

def key_down(vk):
    return bool(USER32.GetAsyncKeyState(vk) & 0x8000)


def poll_keys():
    global prev_f12
    f12 = USER32.GetAsyncKeyState(0x7B)
    down = bool(f12 & 0x8000)
    pressed = bool(f12 & 1) or (down and not prev_f12)
    prev_f12 = down

    if not pressed or lockscreen.blocker is not None:
        return

    if not key_down(0x11):                          # без Ctrl - не наше
        return
    if key_down(0x12):                              # Ctrl + Alt
        emergency_pressed()
    elif key_down(0x10):                            # Ctrl + Shift
        open_main_window()


def emergency_pressed():
    global last_emergency
    now = time.monotonic()
    if now - last_emergency < 2.0:
        last_emergency = 0.0
        screens.request_shutdown()
    else:
        last_emergency = now


def open_main_window():
    """До первой настройки - мастер настройки."""
    if security.is_initialized():
        screens.show_login()
    else:
        screens.show_setup()


def lock_ui():
    if widgets.screen_name in PRIVATE_SCREENS:
        screens.show_login(show=False)


def on_unmap(event):
    if event.widget is state.root:
        state.root.after_idle(lock_ui)


def check_idle():
    if (widgets.screen_name in PRIVATE_SCREENS
            and time.monotonic() - widgets.last_activity > IDLE_LOCK_SEC):
        lock_ui()
        hide_window()


def on_interrupt(signum, frame):
    global stop_requested
    stop_requested = True


def schedule_scan():
    now = time.monotonic()
    scan_times.extend(now + d for d in RESCAN_DELAYS)


def tick():
    global stop_requested, next_safety_scan, next_second
    if stop_requested:
        stop_requested = False
        # Защита активна - Ctrl+C игнорируем, иначе выходим чисто
        if not usb_guard_active():
            state.root.destroy()
            return
    try:
        network.process_queues()
        if USER32 is not None:
            if not tray.hotkeys_ok:
                poll_keys()
            tray.poll_tray()

        now = time.monotonic()
        scan = unknown_present and now >= next_second
        if any(t <= now for t in scan_times):
            scan_times[:] = [t for t in scan_times if t > now]
            scan = True
        if now >= next_safety_scan and state.ROLE == ROLE_STUDENT:
            next_safety_scan = now + SAFETY_SCAN_SEC
            policy.sync_policy()
            scan = True
        if state.ROLE == ROLE_STUDENT:
            desktop.tick(now)
            activity.tick(now)
            sites.tick()
            tools.demo_tick()
        if now >= next_second:
            next_second = now + 1.0
            check_idle()
            tray.set_status(usb_guard_active())
            agent.update_snapshot()
            if lockscreen.teacher_lock and state.ROLE == ROLE_STUDENT:
                if lockscreen.blocker is None:
                    lockscreen.show_blocker()
                else:
                    lockscreen.raise_blocker()
        if scan:
            check_usb()
    except Exception:
        logs.log_error("tick")
    state.root.after(TICK_MS, tick)


def hide_window():
    # Без горячих клавиш вернуть скрытое окно было бы нечем
    if USER32 is not None:
        state.root.withdraw()
    else:
        state.root.iconify()
