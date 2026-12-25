
from src.common import ui
from src.common.ui import messagebox

from src.common import dashboard
from src.common import devices
from src.common import journal
from src.common import policy
from src.common import security
from src.common import state
from src.common.config import ACCENT, APP_NAME, BG, DANGER, DRIVE_SCREEN, INPUT_BG, KIND_CD, KIND_NET, KIND_PHONE, MODE_NAMES, MUTED, ROLE_ADMIN
from src.common.widgets import Switch, badge, card, lbl, make_button, make_entry, open_screen, option_card, plain, scroll_area


shutdown_dialog = None
MIN_PASSWORD = 6


def password_problem(first, second):
    if len(first) < MIN_PASSWORD:
        return f"Пароль должен быть не короче {MIN_PASSWORD} символов."
    if first != second:
        return "Пароли не совпадают."
    return None


def dialog_window(title, width, height):
    """Небольшое окно поверх главного, в стиле программы."""
    dialog = ui.Toplevel(state.root)
    dialog.title(title)
    sw, sh = dialog.winfo_screenwidth(), dialog.winfo_screenheight()
    dialog.geometry(f"{width}x{height}+{(sw - width) // 2}"
                    f"+{max(0, (sh - height) // 3)}")
    dialog.attributes("-topmost", True)
    dialog.configure(bg=BG)
    dialog.resizable(False, False)
    box = card(dialog, 22)
    box.pack(fill="both", expand=True, padx=16, pady=16)
    return dialog, box


def request_shutdown():
    global shutdown_dialog
    if not security.is_initialized():        # пароль ещё не задан
        state.root.destroy()
        return
    if shutdown_dialog is not None:
        try:
            shutdown_dialog.lift()
            return
        except ui.UIError:
            shutdown_dialog = None

    dialog, box = dialog_window("Выход из программы", 380, 240)
    shutdown_dialog = dialog
    lbl(box, "Выход из программы", 13, bold=True).pack(anchor="w")
    lbl(box, "После выхода защита перестанет работать.", 9,
        MUTED).pack(anchor="w", pady=(2, 12))

    var = ui.StringVar()
    entry = make_entry(box, var, show="●")
    entry.pack(fill="x", ipady=7)
    entry.focus_force()
    err = lbl(box, "", 9, DANGER)
    err.pack(anchor="w", pady=(4, 0))

    def close():
        global shutdown_dialog
        shutdown_dialog = None
        dialog.destroy()

    def confirm():
        def checked(ok):
            if ok:
                journal.add("Выход из программы.")
                state.root.destroy()
            elif entry.winfo_exists():
                err.config(text=security.password_error())
                var.set("")
                entry.focus_set()
        security.check_password(var.get(), checked)

    buttons = plain(box)
    buttons.pack(fill="x", side="bottom")
    make_button(buttons, "Выйти", confirm, "danger").pack(side="right")
    make_button(buttons, "Отмена", close, "secondary").pack(
        side="right", padx=(0, 8))
    entry.bind("<Return>", lambda e: confirm())
    dialog.protocol("WM_DELETE_WINDOW", close)


def show_recovery_code(code, after=None):
    """Показать код восстановления. after - что открыть потом."""
    dialog, box = dialog_window("Код восстановления", 460, 300)
    lbl(box, "Запишите код восстановления", 13, bold=True).pack(anchor="w")
    lbl(box, "Он нужен, если забудете пароль. Храните его отдельно от "
             "компьютера. Код показывается только сейчас.", 9, MUTED,
        wraplength=360).pack(anchor="w", pady=(2, 14))
    shown = ui.Entry(box, font=("Consolas", 18, "bold"), justify="center",
                     bg=INPUT_BG, fg=ACCENT, relief="flat", bd=0,
                     readonlybackground=INPUT_BG, highlightthickness=0)
    shown.insert(0, code)
    shown.configure(state="readonly")       # можно выделить и скопировать
    shown.pack(fill="x", ipady=12)

    def done():
        dialog.grab_release()
        dialog.destroy()
        if after:
            after()

    make_button(box, "Я записал код", done).pack(fill="x", side="bottom")
    dialog.protocol("WM_DELETE_WINDOW", done)
    dialog.grab_set()
    dialog.focus_force()


def change_password_dialog():
    dialog, box = dialog_window("Смена пароля", 400, 400)
    lbl(box, "Смена пароля", 13, bold=True).pack(anchor="w", pady=(0, 10))
    fields = []
    for caption in ("Текущий пароль", "Новый пароль", "Повторите новый"):
        lbl(box, caption, 9, MUTED).pack(anchor="w", pady=(6, 3))
        var = ui.StringVar()
        make_entry(box, var, show="●").pack(fill="x", ipady=6)
        fields.append(var)
    err = lbl(box, "", 9, DANGER, wraplength=340)
    err.pack(anchor="w", pady=(6, 0))
    current, new, again = fields

    def save():
        if not security.verify_password(current.get()):
            err.config(text=security.password_error())
            current.set("")
            return
        problem = password_problem(new.get(), again.get())
        if problem:
            err.config(text=problem)
            return
        security.save_password(new.get())
        journal.add("Пароль изменён.")
        dialog.destroy()
        messagebox.showinfo(APP_NAME, "Пароль изменён.")

    make_button(box, "Сохранить", save).pack(fill="x", side="bottom")


def show_setup():
    p = open_screen("Первоначальная настройка",
                    "Первоначальная настройка", 520, 680)

    admin = state.ROLE == ROLE_ADMIN
    lbl(p, "Задайте пароль" if admin else "Задайте пароль и режим", 14,
        bold=True).pack(anchor="w")
    lbl(p, "Пароль защищает пульт управления классом." if admin else
           "Защита по умолчанию выключена. Её можно включить после "
           "настройки.", 9, MUTED, wraplength=400).pack(anchor="w",
                                                        pady=(2, 14))

    pwd, conf = ui.StringVar(), ui.StringVar()
    lbl(p, "Пароль администратора", 9, MUTED).pack(anchor="w", pady=(0, 4))
    first = make_entry(p, pwd, show="●")
    first.pack(fill="x", ipady=7)
    lbl(p, "Повторите пароль", 9, MUTED).pack(anchor="w", pady=(10, 4))
    make_entry(p, conf, show="●").pack(fill="x", ipady=7)
    first.focus_set()

    mode = {"value": "test"}
    descriptions = {
        "test": "Только экран блокировки, система не меняется.",
        "protection": "Для компьютеров учеников.",
    }
    cards = plain(p)

    def draw_modes():
        for child in cards.winfo_children():
            child.destroy()
        for value, title in MODE_NAMES.items():
            option_card(cards, title, descriptions[value],
                        mode["value"] == value, lambda v=value: pick(v),
                        wrap=380)

    def pick(value):
        mode["value"] = value
        with ui.frozen(cards.winfo_toplevel()):
            draw_modes()

    if not admin:                       # у пульта администратора режимов нет
        lbl(p, "Режим работы", 9, MUTED).pack(anchor="w", pady=(16, 2))
        cards.pack(fill="x")
        draw_modes()

    def finish():
        problem = password_problem(pwd.get(), conf.get())
        if problem:
            messagebox.showwarning(APP_NAME, problem)
            return
        try:
            security.save_password(pwd.get())
            state.S.set_many(dict(mode=mode['value'], usb_guard_enabled='0', reaction='screen',
                                  autorun_enabled='0', allowed_drives='{}', initialized='1'))
            code = security.new_recovery_code()
        except Exception as error:
            messagebox.showerror(APP_NAME,
                                 f"Не удалось завершить настройку:\n{error}")
            return
        journal.add("Первоначальная настройка завершена.")
        show_recovery_code(code, show_login)

    make_button(p, "Завершить настройку", finish).pack(fill="x", side="bottom")


def show_login(show=True):
    p = open_screen("Вход", "Панель управления", 480, 480, show)

    lbl(p, "Вход", 14, bold=True).pack(anchor="w")
    lbl(p, "Введите пароль администратора.", 9, MUTED).pack(
        anchor="w", pady=(2, 14))

    var = ui.StringVar()
    entry = make_entry(p, var, show="●")
    entry.pack(fill="x", ipady=8)
    entry.focus_set()
    err = lbl(p, "", 9, DANGER, wraplength=340)
    err.pack(anchor="w", pady=(6, 0))

    def login():
        def checked(ok):
            if ok:
                journal.add("Вход в панель управления.")
                dashboard.show_dashboard()
            elif entry.winfo_exists():
                err.config(text=security.password_error())
                var.set("")
                entry.focus_set()
        err.config(text="")
        security.check_password(var.get(), checked)

    make_button(p, "Забыли пароль?", show_recovery, "ghost",
                small=True).pack(side="bottom", pady=(8, 0))
    make_button(p, "Войти", login).pack(fill="x", side="bottom")
    entry.bind("<Return>", lambda e: login())


def show_recovery():
    p = open_screen("Восстановление доступа", "Восстановление доступа",
                    460, 560)
    lbl(p, "Новый пароль по коду", 14, bold=True).pack(anchor="w")
    if not security.has_recovery_code():
        lbl(p, "Код восстановления на этом компьютере не создавался.\n\n"
               "Без пароля и кода сбросить программу может только "
               "администратор этого компьютера.",
            9, MUTED, wraplength=340).pack(anchor="w", pady=(4, 0))
        make_button(p, "Назад", show_login, "secondary").pack(
            fill="x", side="bottom")
        return
    lbl(p, "Введите код восстановления, который программа показала при "
           "настройке, и задайте новый пароль.", 9, MUTED,
        wraplength=340).pack(anchor="w", pady=(2, 12))

    fields = []
    for caption, secret in (("Код восстановления", False),
                            ("Новый пароль", True),
                            ("Повторите пароль", True)):
        lbl(p, caption, 9, MUTED).pack(anchor="w", pady=(6, 3))
        var = ui.StringVar()
        entry = make_entry(p, var, show="●" if secret else None)
        entry.pack(fill="x", ipady=6)
        fields.append(var)
    code, new, again = fields
    err = lbl(p, "", 9, DANGER, wraplength=340)
    err.pack(anchor="w", pady=(6, 0))

    def reset():
        problem = password_problem(new.get(), again.get())
        if problem:
            err.config(text=problem)
            return
        if not security.verify_recovery_code(code.get()):
            err.config(text=security.password_error(code=True))
            return
        security.save_password(new.get())
        fresh = security.new_recovery_code()    # старый код больше не нужен
        journal.add("Пароль сброшен по коду восстановления.")
        show_recovery_code(fresh, dashboard.show_dashboard)

    buttons = plain(p)
    buttons.pack(fill="x", side="bottom")
    make_button(buttons, "Сменить пароль", reset).pack(side="right")
    make_button(buttons, "Назад", show_login, "secondary").pack(side="left")



def show_drive_settings(enabling=False, checked=None):
    content = dashboard.page(
        DRIVE_SCREEN, "Накопители",
        "Отметьте накопители, которые можно подключать. Вставьте нужные "
        'флешки и нажмите "Обновить".' if enabling else
        "Накопители, которые можно подключать без блокировки.")

    allowed = devices.get_allowed()
    present = devices.scan_devices()
    if checked is None:
        checked = set(allowed)
        if enabling:   # внутренние диски отмечаем сразу, можно снять
            checked |= {k for k, v in present.items() if v[2]}

    # Кнопки раньше списка, чтобы список их не вытеснил
    actions = plain(content)
    actions.pack(fill="x", side="bottom", pady=(14, 0))

    if enabling:
        badge(content, 'Защита ещё не включена. Отметьте накопители и '
                       'нажмите "Сохранить и включить защиту".',
              "warn").pack(anchor="w", pady=(0, 10))
    lbl(content, "Внутренние диски C: и D: разрешены всегда. Блокируются "
                 "также USB-приводы CD/DVD, телефоны и USB-модемы. Флешку "
                 "после форматирования нужно разрешить заново. Пока открыт "
                 "этот экран, накопители не блокируются.",
        9, MUTED, wraplength=620).pack(anchor="w", pady=(0, 10))
    legacy = devices.legacy_allowed_count()
    if legacy:
        badge(content, f"Сброшено записей из прошлой версии: {legacy}. "
                       "Вставьте накопители и отметьте заново.",
              "warn").pack(anchor="w", pady=(0, 10))

    switches, names, locked, untrusted = {}, {}, set(), set()
    keys = sorted(set(allowed) | set(present))
    rows = scroll_area(content)

    if not keys:
        empty = card(rows, 18)
        empty.pack(fill="x")
        lbl(empty, "Накопители не найдены. Вставьте флешку и нажмите "
                   '"Обновить".', 10, MUTED).pack(anchor="w")

    for key in keys:
        connected = key in present
        if connected:
            letter, label, internal, kind = present[key]
            names[key] = devices.drive_title(letter, label)
            if kind == KIND_PHONE:
                where = "Телефон"
            elif kind == KIND_NET:
                where = "Сеть USB"
            elif kind == KIND_CD:
                where = "CD/DVD"
            else:
                where = "Внутренний" if internal else "Съёмный"
            if devices.is_protected(letter, internal):
                locked.add(key)
            elif not devices.can_trust(key, internal):
                untrusted.add(key)
        else:
            names[key] = allowed[key]
            where = "Не подключён"

        row = card(rows, 12)
        row.pack(fill="x", pady=(0, 8))
        if key in locked:
            badge(row, "Разрешён всегда", "on").pack(side="right")
        elif key in untrusted:
            badge(row, "Не читается", "danger").pack(side="right")
        else:
            sw = Switch(row, key in checked)
            sw.pack(side="right")
            switches[key] = sw
        badge(row, where, "on" if connected else "off", width=12).pack(
            side="left", anchor="n", padx=(0, 12), pady=2)
        text = plain(row)
        text.pack(side="left", fill="x", expand=True)
        lbl(text, names[key] or "Без названия", 10, bold=True).pack(
            anchor="w")
        lbl(text, "Не отформатирован или повреждён, разрешить нельзя"
            if key in untrusted else devices.key_info(key),
            9, MUTED).pack(anchor="w")

    def current_checked():
        return {k for k, sw in switches.items() if sw.on}

    def save():
        chosen = current_checked()
        if enabling and not chosen and not messagebox.askyesno(
                APP_NAME,
                "Ни один накопитель не отмечен.\n"
                "Блокироваться будут все съёмные накопители.\n\n"
                "Включить защиту?"):
            return

        devices.set_allowed({k: names[k] for k in chosen})
        journal.add(f"Список доверенных накопителей сохранён: {len(chosen)}.")
        if enabling:
            state.S.set("mode", "protection")
            state.S.set("usb_guard_enabled", "1")
            policy.sync_policy()
            journal.add("Защита включена.")
        messagebox.showinfo(
            APP_NAME,
            f"Доверенных накопителей: {len(chosen)}."
            + ("\nЗащита включена." if enabling else ""))
        dashboard.show_dashboard()

    make_button(actions,
                "Сохранить и включить защиту" if enabling
                else "Сохранить", save).pack(side="right")
    make_button(actions, "Обновить",
                lambda: show_drive_settings(enabling, current_checked()),
                "secondary").pack(side="right", padx=(0, 8))
    if enabling:
        make_button(actions, "Отмена", dashboard.show_dashboard,
                    "secondary").pack(side="left")
