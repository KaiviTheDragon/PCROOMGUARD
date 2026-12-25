"""Экран блокировки."""

import io
import math
import struct
import threading
from src.common import ui
import wave

from src.common import devices
from src.common import journal
from src.common import security
from src.common import state
from src.common.config import BORDER, DANGER, LOCK_BG, MUTED
from src.common.winapi import USER32
from src.common.widgets import card, lbl, make_button, make_entry, plain, shield_logo


blocker = None
teacher_lock = False        # заблокировано с ПК администратора


def set_teacher_lock(on):
    """Блокировка сохраняется: переживает перезапуск и обновление."""
    global teacher_lock
    teacher_lock = on
    try:
        state.S.set("teacher_lock", "1" if on else "0")
    except Exception:
        pass
_beep = None                # звук, собранный в памяти


def _make_beep():
    """Два тихих тона."""
    rate, volume = 22050, 0.18
    frames = []
    for freq in (660, 880):
        count = int(rate * 0.12)
        for i in range(count):
            fade = min(1.0, i / 400, (count - i) / 400)
            sample = math.sin(2 * math.pi * freq * i / rate)
            frames.append(int(sample * fade * volume * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    return buf.getvalue()


def soft_beep():
    """Звук в колонки, в отдельном потоке."""
    global _beep
    try:
        import winsound
    except ImportError:
        return
    if _beep is None:
        _beep = _make_beep()

    def play():
        try:
            winsound.PlaySound(_beep, winsound.SND_MEMORY
                               | winsound.SND_NODEFAULT)
        except Exception:
            pass
    threading.Thread(target=play, daemon=True).start()


def system_beep():
    """Стандартный Beep Windows."""
    try:
        import winsound
    except ImportError:
        return

    def play():
        try:
            winsound.Beep(1000, 150)
            winsound.Beep(1300, 150)
        except Exception:
            pass
    threading.Thread(target=play, daemon=True).start()


SOUNDS = {"1": soft_beep, "beep": system_beep, "0": None}


def play_block_sound():
    sound = SOUNDS.get(state.S.get("block_sound", "1"))
    if sound:
        sound()


def close_blocker():
    global blocker
    if blocker is not None:
        try:
            blocker.destroy()
        except ui.UIError:
            pass
        blocker = None


def screen_layout():
    if USER32 is None:
        w, h = state.root.winfo_screenwidth(), state.root.winfo_screenheight()
        return f"{w}x{h}+0+0", (w // 2, h // 2)
    m = USER32.GetSystemMetrics
    x, y, w, h = m(76), m(77), m(78), m(79)     # SM_*VIRTUALSCREEN
    center = (m(0) // 2 - x, m(1) // 2 - y)     # SM_CXSCREEN, SM_CYSCREEN
    return f"{w}x{h}{x:+d}{y:+d}", center


def place_blocker(top):
    geometry, (cx, cy) = screen_layout()
    if getattr(top, "layout", None) == geometry:
        return
    top.layout = geometry
    top.geometry(geometry)
    top.box.place(x=cx, y=cy, anchor="center")


def allow_unknown(forever, who=""):
    """forever=False - до перезапуска программы."""
    unknown = devices.find_unknown_drives()
    allowed = devices.get_allowed()
    names = []
    for key, (letter, label, internal, _) in unknown.items():
        if not devices.can_trust(key, internal):
            continue
        title = devices.drive_title(letter, label)
        names.append(title)
        if forever:
            allowed[key] = title
        else:
            devices.session_allowed.add(key)
    if forever:
        devices.set_allowed(allowed)
    if names:
        journal.add(("Разрешено навсегда" if forever else
                     "Разрешено до перезагрузки") + who + ": "
                    + ", ".join(names))
    return names, bool(devices.find_unknown_drives())


def show_blocker():
    global blocker
    top = ui.Toplevel(state.root)
    blocker = top
    top.overrideredirect(True)
    top.configure(bg=LOCK_BG)
    top.attributes("-topmost", True)
    top.protocol("WM_DELETE_WINDOW", lambda: None)

    box = card(top, 34)
    top.box = box
    place_blocker(top)

    shield_logo(box, 64, DANGER).pack()
    if teacher_lock:
        title = "Компьютер заблокирован администратором"
        text = "Подождите, администратор разблокирует компьютер."
        hint = "Для администратора: пароль, чтобы разблокировать"
    else:
        title = "Компьютер заблокирован"
        text = ("Подключено недоверенное устройство. Его содержимое не "
                "открывалось.\nОтключите устройство, чтобы продолжить "
                "работу.")
        hint = ("Для администратора: пароль, чтобы разрешить устройство "
                "или выйти из программы")
    lbl(box, title, 20, bold=True, anchor="center").pack(pady=(12, 6))
    lbl(box, text, 11, MUTED, justify="center",
        anchor="center").pack(pady=(0, 22))

    ui.Frame(box, bg=BORDER, height=1).pack(fill="x", pady=(0, 16))
    lbl(box, hint, 9, MUTED).pack(anchor="w")
    var = ui.StringVar()
    entry = make_entry(box, var, show="●")
    entry.pack(fill="x", ipady=7, pady=(6, 4))
    err = lbl(box, "", 9, DANGER)
    err.pack(anchor="w")

    def with_password(action):
        """action() - только после верного пароля; проверка в фоне."""
        def checked(ok):
            if ok:
                action()
            elif err.winfo_exists():
                err.config(text=security.password_error())
                var.set("")
        security.check_password(var.get(), checked)

    def unlock(forever):
        with_password(lambda: _unlock(forever))

    def _unlock(forever):
        _, unreadable = allow_unknown(forever)
        if unreadable:
            err.config(text="Накопитель не читается (не отформатирован "
                            "или повреждён), разрешить его нельзя. "
                            "Отключите устройство.")
            var.set("")
            return
        close_blocker()

    def unlock_teacher():
        with_password(_unlock_teacher)

    def _unlock_teacher():
        set_teacher_lock(False)
        journal.add("Блокировка администратором снята паролем на этом ПК.")
        close_blocker()

    def quit_app():
        """Выход без добавления устройства в доверенные."""
        with_password(_quit_app)

    def _quit_app():
        journal.add("Выход из программы с экрана блокировки.")
        state.root.destroy()

    if teacher_lock:
        buttons = plain(box)
        buttons.pack(fill="x", pady=(10, 0))
        make_button(buttons, "Разблокировать", unlock_teacher).pack(
            side="left")
        entry.bind("<Return>", lambda e: unlock_teacher())
    else:
        lbl(box, "Разрешить устройство:", 9, MUTED).pack(anchor="w",
                                                         pady=(8, 4))
        buttons = plain(box)
        buttons.pack(fill="x")
        make_button(buttons, "Навсегда", lambda: unlock(True)).pack(
            side="left")
        make_button(buttons, "До перезагрузки", lambda: unlock(False),
                    "secondary").pack(side="left", padx=(8, 0))
        entry.bind("<Return>", lambda e: unlock(False))
    make_button(buttons, "Выйти из программы", quit_app, "ghost").pack(
        side="right")
    err.configure(wraplength=460)
    top.entry = entry
    top.update_idletasks()
    entry.focus_force()
    play_block_sound()


def raise_blocker():
    """Вернуть экран наверх (Win+D, Alt+Tab)."""
    try:
        place_blocker(blocker)          # подключили или сняли монитор
        blocker.deiconify()
        blocker.lift()
        blocker.attributes("-topmost", True)
        if blocker.focus_get() is None:     # фокус у чужого окна
            blocker.entry.focus_force()
    except (ui.UIError, KeyError):
        pass
