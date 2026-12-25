"""Страница "Класс"."""

import json
from src.common import ui
from src.common.ui import filedialog, messagebox

from src.admin import peers
from src.admin import remote
from src.admin import updates
from src.admin.class_list import PeerList
from src.common import dashboard
from src.common import journal
from src.common import network
from src.common import records
from src.common import screens
from src.common import state
from src.common import widgets
from src.common.config import APP_NAME, APP_VERSION, CLASS_KEY_SETTING, CLASS_SCREEN, PRIVATE_SCREENS
from src.common.config import UPDATE_PUBLIC
from src.common.config import ACCENT, BG, DANGER, FONT, MUTED, TEXT, WARN_DIM
from src.common.records_view import RecordsView
from src.common.widgets import card, lbl, make_button, plain

JOURNAL_ROWS = 500          # столько последних записей просить у ПК
ACTIVITY_ROWS = 3000
LINE_CHARS = 105            # строка состояния не переносится: список на месте

selected = set()            # ID выбранных галочкой
busy = set()                # (ip, команда), ждущие ответа
searched = False
search_error = ""
last_error = ""
last_action = ""
_monitor = None
_view = {}                  # то, что можно обновить без перестройки страницы


def show_class():
    content = dashboard.page(
        CLASS_SCREEN, "Класс",
        "Отметьте компьютеры галочкой - сверху появятся действия для них. "
        "Двойной щелчок - экран, \"...\" - действия с одним ПК.")
    _view.clear()
    if network.class_key() is None:
        show_setup_card(content)
        return

    show_actions(content)

    # Высота обеих строк постоянна: текст не двигает список
    _view["status"] = lbl(content, "", 9, MUTED)
    _view["status"].pack(fill="x")
    _view["result"] = lbl(content, "", 9, MUTED)
    _view["result"].pack(fill="x", pady=(0, 6))
    widgets.tooltip(_view["result"], lambda: result_text()[0]
                    if len(result_text()[0]) > LINE_CHARS else "")
    # Запросы - под списком, чтобы он не уезжал вниз
    _view["requests"] = plain(content)
    _view["requests"].pack(side="bottom", fill="x")
    _view["asked"] = []
    _view["list"] = PeerList(content, _ListActions)
    start_monitor()
    update_view()


def show_actions(content):
    """Строка кнопок. Отмечены ПК - в той же строке кнопки для них: высота
    не меняется, список остаётся на месте."""
    row = plain(content)
    row.pack(fill="x", pady=(0, 8))
    _view["toggle"] = make_button(row, "", toggle_all, "ghost", small=True)
    _view["toggle"].pack(side="left")
    _view["more"] = make_button(row, "Ещё", lambda: more_menu(
        _view["more"]), "secondary", small=True)
    _view["more"].pack(side="right")
    widgets.tooltip(_view["more"], "Команды, экраны класса, обновление "
                                   "программы учеников")
    _view["lock"] = make_button(row, "Заблокировать",
                                lambda: run_chosen(lock_command()),
                                "danger", small=True)
    _view["lock"].pack(side="right", padx=(0, 4))
    everyone = _view["everyone"] = plain(row)
    make_button(everyone, "Разблокировать", lambda: run_chosen("unlock"),
                "secondary", small=True).pack(side="right")
    chosen = _view["chosen"] = plain(row)
    for title, command in (("Настроить", configure_chosen),
                           ("Файлы", open_files),
                           ("Сообщение", send_message),
                           ("Экран", watch_chosen)):
        make_button(chosen, title, command, "secondary", small=True).pack(
            side="right", padx=(4, 0))
    _view["shown"] = None


def lock_command():
    """Все отмеченные уже заблокированы - кнопка снимает блокировку."""
    if not selected:
        return "lock"
    infos = [peers.info_of(ip) for ip in targets()]
    return ("unlock" if infos and all(info.get("teacher_lock")
                                      for info in infos) else "lock")


def update_actions():
    _set(_view["toggle"], text="Снять все" if selected else "Выбрать все")
    _set(_view["lock"], text="Заблокировать" if lock_command() == "lock"
         else "Разблокировать")
    shown = "chosen" if selected else "everyone"
    if shown == _view["shown"]:
        return
    hidden = "everyone" if selected else "chosen"
    with ui.frozen(state.root):
        _view[hidden].pack_forget()
        _view[shown].pack(side="right", padx=(0, 4))
    _view["shown"] = shown


class _ListActions:
    """Что делают строки списка."""

    @staticmethod
    def select(identity, on):
        if on:
            selected.add(identity)
        else:
            selected.discard(identity)
        update_view()

    @staticmethod
    def menu(event, identity):
        ip = peers.address_of(identity)
        if ip:
            row_menu(event, ip, peers.info_of(ip))

    @staticmethod
    def open(identity):
        ip = peers.address_of(identity)
        if ip and same_version(peers.info_of(ip)):
            open_screen(ip, peers.info_of(ip))

    @staticmethod
    def forget(identity):
        peers.forget(identity)
        selected.discard(identity)
        update_view()


def show_requests():
    """Запросы доступа к сайтам; полоса меняется, только если они другие."""
    asked = [(ip, info.get("name", ip), rid, site, reason)
             for ip, info in peers.computers
             for rid, site, reason in info.get("requests", [])]
    if asked == _view["asked"]:
        return
    _view["asked"] = asked
    holder = _view["requests"]
    for child in holder.winfo_children():
        child.destroy()
    for ip, name, rid, site, reason in asked:
        bar = ui.Frame(holder, bg=WARN_DIM, padx=12, pady=8)
        bar.pack(fill="x", pady=(6, 0))
        for title, minutes in (("Отказать", 0), ("45 мин", 45),
                               ("15 мин", 15)):
            make_button(bar, title, lambda i=ip, r=rid, m=minutes: run(
                i, "site_answer", id=r, minutes=m),
                "ghost" if not minutes else "secondary",
                small=True).pack(side="right", padx=(6, 0))
        ui.Label(bar, text=f"{name} просит {site}: {reason}"[:90],
                 bg=WARN_DIM, fg=TEXT, font=(FONT, 10),
                 anchor="w").pack(side="left")
    if not asked:                   # пустая рамка сама не сжимается
        holder.configure(height=1)


def more_menu(button):
    word = chosen_word()
    menu = widgets.dark_menu()
    if selected:                    # остальное для выбранных - на кнопках
        menu.add_command(label=f"Заблокировать: {word}",
                         command=lambda: run_chosen("lock"))
        menu.add_command(label=f"Разблокировать: {word}",
                         command=lambda: run_chosen("unlock"))
    else:
        menu.add_command(label=f"Настроить: {word}", command=configure_chosen)
        menu.add_command(label=f"Файлы: {word}", command=open_files)
        menu.add_command(label=f"Сообщение: {word}", command=send_message)
    menu.add_command(label=f"Команды: {word}", command=open_console)
    menu.add_command(label="Экраны класса", command=open_screens)
    menu.add_separator()
    menu.add_command(label=f"Обновить программу учеников: {word}",
                     command=updates.start_update)
    menu.add_command(label="Обновить список", command=scan)
    menu.popup(button.winfo_rootx(),
                  button.winfo_rooty() + button.winfo_height())


def row_menu(event, ip, info):
    menu = widgets.dark_menu()
    if same_version(info):
        if info.get("teacher_lock"):
            menu.add_command(label="Разблокировать",
                             command=lambda: run(ip, "unlock"))
        else:
            menu.add_command(label="Заблокировать",
                             command=lambda: run(ip, "lock"))
        if info.get("unknown"):
            menu.add_command(label="Разрешить устройство",
                             command=lambda: allow(ip, info))
        protected = peers.protection_state(info) == "on"
        menu.add_command(
            label="Выключить защиту" if protected else "Включить защиту",
            command=lambda: set_protection(ip, info, not protected))
        menu.add_separator()
        menu.add_command(label="Смотреть экран",
                         command=lambda: open_screen(ip, info, False))
        menu.add_command(label="Управлять",
                         command=lambda: open_screen(ip, info, True))
        menu.add_command(label="Команды", command=lambda: open_console(
            [(ip, info)]))
        menu.add_command(label="Настроить", command=lambda: remote.open_editor(
            [(ip, info)]))
        menu.add_separator()
        menu.add_command(label="Журнал", command=lambda: show_journal(ip, info))
        menu.add_command(label="Действия",
                         command=lambda: show_activity(ip, info))
    else:
        menu.add_command(label="Другая версия: обновите программу",
                         state="disabled")
    menu.popup(event.x_root, event.y_root)


def open_screen(ip, info, control=None):
    """control=None - как выбрано в окне экранов (просмотр или управление)."""
    from src.admin import screens_view
    if control is None:
        control = state.S.get("screens_mode", "view") == "control"
    screens_view.open_view(ip, info, control)


def status_text():
    if not searched:
        return "Поиск компьютеров..."
    online = others()
    if not online:
        return "Компьютеры не найдены."
    versions = {ip: info.get("version") for ip, info in peers.computers}
    old = sum(1 for ip in online if versions[ip] != APP_VERSION)
    return (f"В сети: {len(online)}, нет связи: {len(peers.missing())}. "
            + (f"С другой версией: {old} (здесь {APP_VERSION}). " if old
               else "") + f"Кнопки сверху - для: {chosen_word()}.")


def result_text():
    """(текст, ошибка ли это) - итог последнего действия."""
    if busy:
        return "Выполняется команда...", False
    if last_error or search_error:
        return (last_error or search_error).replace("\n", " "), True
    return last_action, False


def chosen_word():
    return f"выбранные ({len(targets())})" if selected else "все"


def update_view():
    """Обновить уже построенную страницу, меняя только изменившееся."""
    if "list" not in _view or not _view["list"].alive():
        return
    text, failed = result_text()
    if len(text) > LINE_CHARS:
        text = text[:LINE_CHARS - 1] + "…"
    _set(_view["status"], text=status_text())
    _set(_view["result"], text=text, fg=DANGER if failed else MUTED)
    update_actions()
    _view["list"].update(selected, searched)
    show_requests()


def _set(widget, **options):
    changed = {name: value for name, value in options.items()
               if str(widget.cget(name)) != value}
    if changed:
        widget.configure(**changed)


def show_setup_card(content):
    box = card(content, 20)
    box.pack(fill="x")
    lbl(box, "Сеть класса не настроена", 12, bold=True).pack(anchor="w")
    lbl(box, "1. Нажмите \"Создать ключ класса\" ниже. Программа сразу "
             "предложит сохранить файл подключения - сохраните его на "
             "флешку.\n"
             "2. На каждом ученическом компьютере: \"Обслуживание\" - "
             "\"Загрузить настройки из файла\" - выбрать этот файл.\n"
             "3. Компьютеры появятся здесь сами.\n\n"
             "В файле только ключи, настройки учеников он не меняет. "
             "Храните его как пароль. Сохранить файл ещё раз: "
             "\"Обслуживание\" - \"Файл подключения\".", 9, MUTED,
        wraplength=600).pack(anchor="w", pady=(6, 14))
    make_button(box, "Создать ключ класса", create_key).pack(anchor="w")


def others():
    return peers.others()


def targets():
    """Адреса выбранных, а если ничего не выбрано - всех. Выбранные без
    связи не превращаются во "всех"."""
    return [ip for ip in others()
            if not selected or peers.identity_at(ip) in selected]


def same_version(info):
    return network.supports(info)


def compatible(ips, command=None):
    return peers.compatible(ips, command)


def toggle_all():
    if selected:
        selected.clear()
    else:
        selected.update(peers.identity_at(ip) for ip in others())
    update_view()


def manageable(ips):
    """[(ip, состояние)] тех, кем можно управлять."""
    return [(ip, peers.info_of(ip)) for ip in compatible(ips)]


def open_screens():
    start_monitor()
    if searched and not manageable(others()) and not peers.missing():
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    from src.admin import screens_view
    screens_view.open_grid()


def watch_chosen():
    """Один отмеченный ПК - его экран, несколько - окно экранов, где они
    выделены."""
    chosen = manageable(targets())
    if not chosen:
        messagebox.showinfo(APP_NAME, "Отмеченные компьютеры не отвечают.")
    elif len(chosen) == 1:
        open_screen(*chosen[0])
    else:
        from src.admin import screens_view
        screens_view.open_grid([peers.identity_at(ip) for ip, _ in chosen])


def send_message():
    ips = compatible(targets(), "message")
    if not ips:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    from src.admin import screens_view
    text = screens_view.ask_text(state.root, "Сообщение",
                                 f"Текст для: {chosen_word()}")
    if text:
        run_many(ips, "message", text=text)


def open_sites():
    chosen = manageable(others())
    if not chosen:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены. "
                                      "Откройте \"Класс\" и обновите список.")
        return
    remote.open_editor(chosen, "Сайты")


def open_files():
    chosen = manageable(targets())
    if not chosen:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    from src.admin import files_view
    files_view.open_files(chosen)


def open_console(chosen=None):
    chosen = chosen or manageable(targets())
    if not chosen:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    from src.admin import console_view
    console_view.open_console(chosen)


def configure_chosen():
    chosen = manageable(targets())
    if not chosen:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    remote.open_editor(chosen)


def set_protection(ip, info, on):
    if not on or messagebox.askyesno(
            APP_NAME, f"Включить защиту на {info.get('name', ip)}?\n\n"
                      "Режим защиты и USB-защита: начнут действовать "
                      "реакция, ограничения и скрытие дисков."):
        run(ip, "protection", on=on)


def refresh_page():
    if widgets.screen_name == CLASS_SCREEN:
        update_view()


def start_monitor():
    """Постоянный поиск в фоне - один на всю программу."""
    global _monitor
    if _monitor is None:
        _monitor = network.Monitor(scanned)
        _monitor.addresses = peers.addresses()


def scan():
    """Искать сейчас, не дожидаясь очередного поиска."""
    start_monitor()
    _monitor.wake()


def scanned(result):
    global searched, search_error
    ok, found = result
    if network.class_key() is None:     # сеть класса выключили во время поиска
        return
    if ok:
        search_error = ""
        previous = peers.observe(found)
        if searched:
            notify(previous, peers.computers)
        searched = True
        _monitor.addresses = peers.addresses()
    else:
        search_error = f"Поиск не удался: {found}"
    refresh_page()


def refresh_peer(ip):
    """Состояние одного ПК прямо сейчас: ждать общего поиска незачем."""
    if not compatible([ip], "status"):
        scan()
        return

    def done(result):
        ok, status = result
        if not ok:
            scan()
            return
        previous = peers.computers
        peers.touch(ip)
        peers.merge(ip, status)
        notify(previous, peers.computers)
        refresh_page()
    network.run_async(lambda: network.send_command(ip, "status", timeout=5),
                      done)


NOTIFY = [("notify_request", "Запрос доступа к сайту",
           "Окно с кнопками \"15 мин\", \"45 мин\", \"Отказать\"."),
          ("notify_device", "Чужое устройство", "Флешка или телефон, "
           "которых нет в доверенных."),
          ("notify_site", "Попытка открыть запрещённый сайт", ""),
          ("notify_lock", "Блокировка после попыток",
           "ПК заблокирован за превышение числа попыток открыть сайты."),
          ("notify_missing", "ПК пропал из сети",
           "Только если на нём была включена защита.")]


def notify_on(key):
    return state.S.get(key, "0" if key == "notify_site" else "1") == "1"


def on_alert(msg):
    """Срочное событие с ученического ПК."""
    kind = msg.get("kind")
    name, text = msg.get("name", ""), msg.get("text", "")
    if kind == "site" and notify_on("notify_site"):
        widgets.toast(f"{name}: {text}")
    elif kind == "lock_limit" and notify_on("notify_lock"):
        widgets.toast(f"{name}: {text}")
    elif kind in ("request", "device"):
        # Без пароля - только окно с ответом, сам пульт не открываем
        if (kind == "request" and notify_on("notify_request")
                and widgets.screen_name in PRIVATE_SCREENS):
            state.root.deiconify()
            if widgets.screen_name != CLASS_SCREEN:
                show_class()
        refresh_peer(next((ip for ip, info in peers.computers
                           if info.get("name") == name), None))


def request_dialog(ip, info, rid, site, reason):
    """Запрос доступа - отдельным окном поверх всех окон."""
    name = info.get("name", ip)
    win = ui.Toplevel(state.root)
    win.title(f"Запрос доступа: {name}")
    win.configure(bg=BG)
    win.attributes("-topmost", True)
    win.resizable(False, False)
    box = card(win, 20)
    box.pack(fill="both", expand=True, padx=12, pady=12)
    lbl(box, f"{name} просит доступ", 13, bold=True).pack(anchor="w")
    lbl(box, site, 12, ACCENT, bold=True).pack(anchor="w", pady=(6, 0))
    lbl(box, "Причина: " + (reason or "не указана"), 10, TEXT,
        wraplength=380).pack(anchor="w", pady=(6, 14))
    row = plain(box)
    row.pack(fill="x")

    def answer(minutes):
        win.destroy()
        run(ip, "site_answer", id=rid, minutes=minutes)
    make_button(row, "15 мин", lambda: answer(15), small=True).pack(
        side="left")
    make_button(row, "45 мин", lambda: answer(45), small=True).pack(
        side="left", padx=(8, 0))
    make_button(row, "Отказать", lambda: answer(0), "danger",
                small=True).pack(side="right")
    win.update_idletasks()
    win.geometry(f"+{(win.winfo_screenwidth() - win.winfo_width()) // 2}"
                 f"+{(win.winfo_screenheight() - win.winfo_height()) // 3}")
    win.lift()
    win.focus_force()


def notify(old, new):
    before = {peers.peer_id(ip, info): info for ip, info in old}
    after = {peers.peer_id(ip, info) for ip, info in new}
    for ip, info in new:
        name = info.get("name", ip)
        was = before.get(peers.peer_id(ip, info), {})
        fresh = set(info.get("unknown") or []) - set(was.get("unknown") or [])
        if fresh and notify_on("notify_device"):
            widgets.toast(f"{name}: подключено чужое устройство: "
                          + ", ".join(sorted(fresh))[:80])
        asked = was.get("requests", [])
        for request in info.get("requests", []):
            if request not in asked and notify_on("notify_request"):
                request_dialog(ip, info, *request)
    if updates.busy:                # перезапуск при обновлении - не пропажа
        return
    for ip, info in old:
        if (peers.peer_id(ip, info) not in after
                and peers.protection_state(info) == "on"
                and notify_on("notify_missing")):
            widgets.toast(f"{info.get('name', ip)} не отвечает. Защита на "
                          "нём была включена.")


def run_many(ips, cmd, **args):
    """Команда каждому ПК отдельно: ответ сразу виден на странице, медленный
    или выключенный ПК не задерживает остальные."""
    global last_error
    ips = [ip for ip in ips if (ip, cmd) not in busy]
    if not ips:
        return
    last_error = ""
    statuses = dict(peers.computers)
    report = {"left": len(ips), "ok": 0, "failed": []}
    label = 'Настройки сохранены' if cmd == 'apply_settings' else 'Команда выполнена'

    def one(ip):
        if not network.supports(statuses.get(ip, {}), cmd):
            raise RuntimeError('команда не поддерживается; обновите программу ученика')
        return network.send_command(ip, cmd, **args)

    def done(ip, result):
        global last_error, last_action
        busy.discard((ip, cmd))
        success, data = result
        if success:
            report["ok"] += 1
            peers.touch(ip)
            if isinstance(data, dict) and "name" in data and "version" in data:
                peers.merge(ip, data)
            elif cmd != "exec":     # после выключения спрашивать некого
                refresh_peer(ip)
        else:
            name = statuses.get(ip, {}).get("name", ip)
            report["failed"].append(f"{name}: {data}")
        report["left"] -= 1
        if report["left"] == 0:
            last_error = ("Не выполнено на: " + "; ".join(report["failed"])
                          if report["failed"] else "")
            last_action = f'{label}: {report["ok"]} из {len(ips)} ПК.'
            journal.add(last_action)
            if report["failed"]:
                scan()
        refresh_page()

    for ip in ips:
        busy.add((ip, cmd))
        network.run_async(lambda ip=ip: one(ip),
                          lambda result, ip=ip: done(ip, result))
    refresh_page()


def run(ip, cmd, **args):
    run_many([ip], cmd, **args)


def run_chosen(cmd):
    ips = compatible(targets(), cmd)
    if not ips:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    if cmd == "lock" and not messagebox.askyesno(
            APP_NAME, f"Заблокировать компьютеры учеников ({len(ips)})?"):
        return
    journal.add(("Блокировка" if cmd == "lock" else "Разблокировка")
                + f" компьютеров класса: {len(ips)}.")
    run_many(ips, cmd)


def allow(ip, info):
    forever = messagebox.askyesnocancel(
        APP_NAME, "Разрешить устройство на компьютере "
                  f"{info.get('name', ip)}: {', '.join(info['unknown'])}?\n\n"
                  "Да - навсегда, Нет - до перезагрузки.")
    if forever is None:
        return
    run(ip, "allow", forever=forever)


def show_journal(ip, info):
    name = info.get("name", ip)

    def done(result):
        ok, data = result
        if not ok:
            messagebox.showerror(APP_NAME, f"Журнал {name} не получен:\n"
                                           f"{data}")
            return
        dialog, box = screens.dialog_window(f"Журнал: {name}", 760, 560)
        lbl(box, f"Журнал: {name}", 13, bold=True).pack(anchor="w",
                                                        pady=(0, 8))
        RecordsView(box, records.from_events(data), records.EVENT_KINDS, name)

    network.run_async(lambda: network.send_command(ip, "journal",
                                                   limit=JOURNAL_ROWS), done)


def show_activity(ip, info):
    name = info.get("name", ip)

    def done(result):
        ok, data = result
        if not ok:
            messagebox.showerror(APP_NAME, f"Действия {name} не получены:\n"
                                           f"{data}")
            return
        dialog, box = screens.dialog_window(f"Действия: {name}", 760, 560)
        lbl(box, f"Действия: {name}", 13, bold=True).pack(anchor="w",
                                                          pady=(0, 8))
        RecordsView(box, data, records.activity_kinds(), name)

    network.run_async(lambda: network.send_command(ip, "activity",
                                                   limit=ACTIVITY_ROWS), done)


def create_key():
    network.new_class_key()
    network.start()
    journal.add("Создан ключ класса.")
    messagebox.showinfo(
        APP_NAME, "Ключ класса создан.\n\nТеперь сохраните файл "
                  "подключения и загрузите его на каждом ученическом "
                  "компьютере.")
    save_connection_file()
    show_class()


def save_connection_file():
    """Файл только с ключами, без настроек этого ПК."""
    path = filedialog.asksaveasfilename(
        parent=state.root, title="Сохранить файл подключения к классу",
        defaultextension=".json", initialfile="pcroomguard-class.json",
        filetypes=[("Настройки PCROOMGUARD", "*.json")])
    if not path:
        return
    data = {"app": APP_NAME, "version": APP_VERSION,
            "settings": {CLASS_KEY_SETTING: state.S.get(CLASS_KEY_SETTING)}}
    if state.S.get(UPDATE_PUBLIC):      # ключ проверки обновлений
        data["settings"][UPDATE_PUBLIC] = state.S.get(UPDATE_PUBLIC)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError as error:
        messagebox.showerror(APP_NAME, f"Не удалось сохранить файл:\n{error}")
        return
    journal.add(f"Сохранён файл подключения к классу: {path}")
    messagebox.showinfo(
        APP_NAME, "Файл подключения сохранён.\n\nНа каждом ученическом "
                  "ПК: \"Обслуживание\" - \"Загрузить настройки из "
                  "файла\". Храните файл как пароль.")


def new_key():
    if not messagebox.askyesno(
            APP_NAME, "Создать новый ключ класса?\n\nВсе ученические "
                      "компьютеры перестанут слушаться этот ПК, пока на них "
                      "не загрузят новый файл настроек.",
            icon="warning", default="no"):
        return
    create_key()


def disable_network():
    if not messagebox.askyesno(
            APP_NAME, "Выключить сеть класса на этом компьютере?\n\n"
                      "Ключ класса будет удалён: этот ПК перестанет "
                      "управлять другими и слушаться их."):
        return
    state.S.set(CLASS_KEY_SETTING, "")
    journal.add("Сеть класса выключена на этом ПК.")
    peers.reset()
    selected.clear()
    show_class()
