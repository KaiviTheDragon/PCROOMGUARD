"""Редактор настроек ученических ПК."""

from src.common import ui
from src.common.ui import filedialog, messagebox

from src.admin import classroom
from src.admin import settings_diff
from src.common import dashboard
from src.common import journal
from src.common import network
from src.common import screens
from src.common import sites
from src.common import widgets
from src.common.config import APP_NAME, BLOCKED_PROGRAMS, BORDER, DRIVE_POLICIES, FONT, INPUT_BG, MODE_NAMES, MUTED, PROGRAM_PRESETS, REACTIONS, REMOTE_SCREEN, SITES_SCREEN, SYSTEM_DRIVE, TEXT, WARN, WARN_DIM
from src.common.widgets import Switch, badge, card, lbl, make_button, make_entry, option_card, plain, scroll_area

DEFAULTS = {"mode": "test", "usb_guard_enabled": "0", "reaction": "screen",
            "block_sound": "1", "autorun_enabled": "0", "hidden_drives": "",
            "blocked_drives": "", BLOCKED_PROGRAMS: "", "sites_filter": "0",
            "blocked_sites": "", "site_block_text": "",
            "allowed_sites": "", "site_category_texts": "",
            "site_requests": "0", "site_redirect_url": "",
            "site_redirect_sec": "5", "site_attempt_limit": "0",
            "site_schedule": "", "site_page_title": "",
            "site_page_color": "red", "remote_console": "0"}

targets = []                # [(ip, состояние)] - кого настраиваем
baseline = {}               # настройки, загруженные с первого ПК
draft = {}                  # то, что получится после "Применить"
info = {}                   # диски и наличие gpedit на первом ПК
_generation = 0
_load_task = _compare_task = None


def value(key):
    return draft.get(key, DEFAULTS.get(key, "0"))


def open_editor(chosen, tab_name="Защита"):
    """chosen - [(ip, состояние)]."""
    global targets, tab, _generation, _load_task, _compare_task
    _generation += 1
    generation = _generation
    for task in (_load_task, _compare_task):
        if task is not None:
            task.cancel()
    targets = list(chosen)
    if not targets:
        return
    requested = tuple(targets)
    tab = tab_name
    content = dashboard.page(REMOTE_SCREEN, "Настройка компьютеров",
                             "Загрузка настроек...")
    lbl(content, names_text(), 9, MUTED, wraplength=620).pack(anchor="w")
    ip = targets[0][0]
    _load_task = network.run_async(lambda: network.send_command(ip, "get_settings"),
                                  lambda result: loaded(result, generation, requested))


def names_text():
    names = [st.get("name", ip) for ip, st in targets]
    shown = ", ".join(names[:6]) + (f" и ещё {len(names) - 6}"
                                    if len(names) > 6 else "")
    return f"Компьютеры ({len(names)}): {shown}"


def loaded(result, generation=None, requested=None):
    global baseline, draft, info, _compare_task
    if (generation is not None and generation != _generation) or widgets.screen_name != REMOTE_SCREEN:
        return
    ok, data = result
    if not ok:
        messagebox.showerror(APP_NAME, f"Не удалось загрузить настройки:\n"
                                       f"{data}")
        classroom.show_class()
        return
    baseline = dict(DEFAULTS)
    baseline.update(data.get("values", {}))
    draft = Draft(baseline)
    info = data
    differs.clear()
    show_editor()
    chosen = requested or tuple(targets)
    if len(chosen) > 1:
        _compare_task = network.run_async(lambda: collect(chosen[1:]),
                                         lambda result: compared(result, generation))


differs = {}                # параметр -> имена ПК, где он не как у первого
TITLES = {"mode": "Режим работы", "usb_guard_enabled": "Защита от USB",
          "autorun_enabled": "Автозагрузка", "reaction": "Реакция",
          "block_sound": "Звук", "remote_console": "Удалённые команды",
          "sites_filter": "Фильтр сайтов", "blocked_sites": "Список сайтов",
          "allowed_sites": "Исключения сайтов",
          "hidden_drives": "Скрытые диски", "blocked_drives": "Запрет дисков",
          BLOCKED_PROGRAMS: "Запрещённые программы"}


def title_of(key):
    if key in dashboard.RESTRICTION_INFO:
        return dashboard.RESTRICTION_INFO[key][0]
    return TITLES.get(key, "")


def collect(rest):
    """Настройки остальных выбранных ПК - для сравнения с первым."""
    result = []
    names = {ip: pc.get("name", ip) for ip, pc in rest}
    for ip, ok, data in network.send_many(names, "get_settings"):
        if ok:
            result.append((names[ip], data["values"]))
    return result


def compared(result, generation=None):
    if generation is not None and generation != _generation:
        return
    if widgets.screen_name not in (REMOTE_SCREEN, SITES_SCREEN):
        return
    ok, data = result
    if not ok:
        return
    for name, values in data:
        for key in set(values) | set(baseline) | set(DEFAULTS):
            other = values.get(key, DEFAULTS.get(key, "0"))
            if title_of(key) and first(key) != other:
                differs.setdefault(key, []).append(name)
    if differs and not getattr(draft, 'touched', set()):
        show_editor()


def first(key):
    return baseline.get(key, DEFAULTS.get(key, "0"))


def same_for_all():
    """Отправить значения первого ПК по всем отличающимся параметрам."""
    for key in differs:
        draft[key] = draft.get(key, first(key))
    messagebox.showinfo(APP_NAME, "Нажмите \"Применить\": отличающиеся "
                                  "настройки станут как у первого ПК.")


class Draft(dict):
    """Запоминает, что администратор трогал."""

    def __init__(self, values):
        super().__init__(values)
        self.touched = set()
        self.on_change = None

    def __setitem__(self, key, value):
        self.touched.add(key)
        super().__setitem__(key, value)
        if self.on_change is not None:
            self.on_change()


def changed():
    """Один ПК - отличия от него, несколько - всё изменённое."""
    if len(targets) > 1:
        return {k: draft[k] for k in draft.touched}
    return {k: v for k, v in draft.items() if baseline.get(k) != v}


def change_lines():
    """[(название, что станет)] - то, что уйдёт на ПК."""
    many = len(targets) > 1
    return sorted((title_of(key) or settings_diff.TITLES.get(key, key),
                   settings_diff.describe(key, first(key), new, many))
                  for key, new in changed().items())


def show_changes():
    dialog, box = screens.dialog_window("Изменения", 560, 420)
    lbl(box, "Что будет отправлено", 13, bold=True).pack(anchor="w")
    lbl(box, names_text(), 9, MUTED, wraplength=490).pack(
        anchor="w", pady=(2, 10))
    make_button(box, "Закрыть", dialog.destroy, "secondary",
                small=True).pack(side="bottom", anchor="e", pady=(10, 0))
    area = scroll_area(box)
    for title, text in change_lines():
        lbl(area, title, 10, bold=True).pack(anchor="w")
        lbl(area, text, 9, MUTED, wraplength=470).pack(anchor="w",
                                                       pady=(0, 8))


def show_change_count(actions):
    """Слева от кнопок: сколько изменено и что именно."""
    button = make_button(actions, "Показать", show_changes, "ghost",
                         small=True)
    label = lbl(actions, "", 10, MUTED)
    label.pack(side="left")

    def refresh():
        lines = change_lines()
        names = ", ".join(title for title, _ in lines)
        if len(names) > CHANGES_CHARS:
            names = names[:CHANGES_CHARS - 1] + "…"
        label.configure(text=f"Изменено: {len(lines)} ({names})" if lines
                        else "Изменений нет", fg=WARN if lines else MUTED)
        if lines:
            button.pack(side="left", padx=(6, 0))
        else:
            button.pack_forget()
    refresh()
    draft.on_change = refresh


CHANGES_CHARS = 30          # названия рядом с "Изменено", остальное в окне
CONFIRM_LINES = 12
TABS = ["Защита", "Ограничения", "Сайты", "Диски", "Дополнительно"]
tab = "Защита"


def show_editor():
    many = len(targets) > 1
    content = dashboard.page(
        SITES_SCREEN if tab == "Сайты" else REMOTE_SCREEN,
        "Настройка компьютеров",
        "Показаны настройки первого из выбранных. На все выбранные уйдёт "
        "то, что вы меняли." if many else
        "Текущие настройки компьютера. Изменения применятся после "
        "\"Применить\".")
    lbl(content, names_text(), 9, MUTED, wraplength=620).pack(anchor="w",
                                                             pady=(0, 8))
    if differs:
        warn = card(content, 10, bg=WARN_DIM, border=WARN_DIM)
        warn.pack(fill="x", pady=(0, 8))
        make_button(warn, "Сделать у всех как у первого", same_for_all,
                    "secondary", small=True).pack(side="right")
        names = sorted({n for v in differs.values() for n in v})
        lbl(warn, f"У {len(names)} ПК настройки отличаются: "
                  + ", ".join(title_of(k) for k in differs)[:150], 9, TEXT,
            wraplength=400).pack(anchor="w")
    tabs = plain(content)
    tabs.pack(fill="x", pady=(0, 10))
    for name in TABS:
        make_button(tabs, name, lambda n=name: switch_tab(n),
                    "primary" if name == tab else "ghost",
                    small=True).pack(side="left", padx=(0, 6))
    actions = plain(content)
    actions.pack(fill="x", side="bottom", pady=(12, 0))
    make_button(actions, "Применить", apply).pack(side="right")
    make_button(actions, "Отмена", classroom.show_class,
                "secondary").pack(side="right", padx=(0, 8))
    show_change_count(actions)

    body = scroll_area(content)
    {"Защита": protection_tab, "Ограничения": restrictions_tab,
     "Сайты": sites_section, "Диски": drives_section,
     "Дополнительно": extra_tab}[tab](body)


def switch_tab(name):
    global tab
    tab = name
    show_editor()


def protection_tab(body):
    section_radio(body, "Режим работы", "mode",
                  [(k, v, dashboard.MODE_INFO[k])
                   for k, v in MODE_NAMES.items()])
    box = section(body, "Защита")
    switch_row(box, "Защита от USB-устройств",
               "Экран блокировки или выбранная реакция на чужие "
               "устройства.", "usb_guard_enabled")
    switch_row(box, "Автозагрузка", "Запуск программы при входе в Windows.",
               "autorun_enabled")
    section_radio(body, "Реакция на устройство", "reaction",
                  [(k, v, dashboard.REACTION_INFO[k])
                   for k, v in REACTIONS.items()])
    section_radio(body, "Звук при блокировке", "block_sound",
                  [(k, t, d) for k, (t, d) in dashboard.SOUND_INFO.items()])


def restrictions_tab(body):
    for group, names in dashboard.RESTRICTION_GROUPS:
        box = section(body, group)
        for name in names:
            title, text = dashboard.RESTRICTION_INFO[name]
            if name == "restrict_gpedit" and not info.get("gpedit", True):
                text += " На этом ПК редактора нет (Windows Home)."
            switch_row(box, title, text, name)
    box = section(body, "Запрещённые программы")
    for title, text, files in PROGRAM_PRESETS:
        program_row(box, title, text, files)


def extra_tab(body):
    box = section(body, "Удалённое управление")
    switch_row(box, "Удалённые команды", "Запуск программ, консоль, "
               "перезагрузка с ПК администратора (\"Ещё\" - \"Команды\" "
               "в \"Классе\").", "remote_console")


def sites_section(parent):
    box = section(parent, "Запрещённые сайты")
    switch_row(box, "Фильтр сайтов", "Запрещённые сайты не открываются ни "
               "в одном браузере, вместо них - страница блокировки. "
               "Работает в режиме защиты.", "sites_filter")
    row = plain(box)
    row.pack(fill="x", pady=(8, 0))
    count = lbl(row, "", 9, MUTED)
    count.pack(side="left")
    make_button(row, "Изменить список", lambda: edit_sites(count),
                "secondary", small=True).pack(side="right")
    show_count(count)
    row = plain(box)
    row.pack(fill="x", pady=(8, 0))
    count2 = lbl(row, "", 9, MUTED)
    count2.pack(side="left")
    make_button(row, "Исключения", lambda: edit_sites(
        count2, "allowed_sites", "Разрешённые сайты"), "secondary",
        small=True).pack(side="right")
    show_count(count2, "allowed_sites")
    entry_row(box, "Текст на странице блокировки", "site_block_text")
    entry_row(box, "Название вверху страницы (кабинет, учреждение)",
              "site_page_title")
    lbl(box, "Тексты для категорий, по строке \"Категория: текст\" "
             "(категория задаётся в списке сайтов):", 9, MUTED,
        wraplength=560).pack(anchor="w", pady=(8, 2))
    texts = ui.Text(box, height=4, bg=INPUT_BG, fg=TEXT, font=(FONT, 10),
                    bd=0, highlightthickness=1, highlightbackground=BORDER,
                    insertbackground=TEXT, wrap="word")
    texts.insert("1.0", value("site_category_texts"))
    texts.pack(fill="x")
    texts.bind("<KeyRelease>", lambda e: draft.__setitem__(
        "site_category_texts", texts.get("1.0", "end").strip()))
    switch_row(box, "Запрос доступа", "На странице блокировки ученик может "
               "попросить доступ, ответ - в \"Классе\".", "site_requests")
    entry_row(box, "Перенаправлять на адрес (пусто - не перенаправлять)",
              "site_redirect_url")
    entry_row(box, "Через сколько секунд перенаправлять", "site_redirect_sec")
    entry_row(box, "Попыток за день до блокировки ПК (0 - не блокировать)",
              "site_attempt_limit")
    entry_row(box, "Расписание фильтра, например 08:00-15:00 (пусто - "
                   "всегда)", "site_schedule")
    section_radio(parent, "Цвет страницы блокировки", "site_page_color",
                  [("red", "Красный", ""), ("blue", "Синий", ""),
                   ("gray", "Серый", "")])


def entry_row(parent, title, key):
    lbl(parent, title + ":", 9, MUTED).pack(anchor="w", pady=(8, 2))
    var = ui.StringVar(value=value(key))
    var.trace_add("write", lambda *a: draft.__setitem__(key, var.get()))
    make_entry(parent, var).pack(fill="x", ipady=4)


def site_list(text):
    """Строка настройки -> ["vk.com # Соцсети", ...]."""
    return [f"{s} # {c}" if c else s for s, c in sites.parse_lines(text)]


def _site(line):
    return line.split(" # ")[0]


def show_count(label, key="blocked_sites"):
    count = len(site_list(draft.get(key, value(key))))
    label.configure(text=("Запрещено сайтов: " if key == "blocked_sites"
                          else "Исключений: ") + str(count))


def edit_sites(count, key="blocked_sites", title="Запрещённые сайты"):
    dialog, box = screens.dialog_window(title, 640, 600)
    items = site_list(draft.get(key, value(key)))
    lbl(box, title, 13, bold=True).pack(anchor="w")
    lbl(box, "vk.com - сайт со всеми поддоменами. *.io - все сайты на "
             ".io. Исключения сильнее запретов: *.io в запрещённых и "
             "*.github.io в исключениях - github.io откроется."
             if key == "blocked_sites" else
             "Эти сайты открываются, даже если подходят под запрет. "
             "Например *.github.io при запрещённом *.io.",
        9, MUTED, wraplength=580).pack(anchor="w", pady=(2, 8))

    add_row = plain(box)
    add_row.pack(fill="x")
    new = ui.StringVar()
    entry = make_entry(add_row, new)
    entry.pack(side="left", fill="x", expand=True, ipady=4)
    make_button(add_row, "Добавить", lambda: add(), small=True).pack(
        side="right", padx=(8, 0))
    cat_row = plain(box)
    cat_row.pack(fill="x", pady=(6, 0))
    lbl(cat_row, "Категория (необязательно):", 9, MUTED).pack(
        side="left", padx=(0, 8))
    category = ui.StringVar()
    make_entry(cat_row, category).pack(side="left", fill="x", expand=True,
                                       ipady=2)

    find_row = plain(box)
    find_row.pack(fill="x", pady=(8, 0))
    lbl(find_row, "Поиск:", 9, MUTED).pack(side="left", padx=(0, 8))
    query = ui.StringVar()
    make_entry(find_row, query).pack(side="left", fill="x", expand=True,
                                     ipady=2)
    shown = lbl(box, "", 9, MUTED)
    shown.pack(anchor="w", pady=(6, 2))

    buttons = plain(box)
    buttons.pack(fill="x", side="bottom", pady=(10, 0))
    frame = plain(box)
    frame.pack(fill="both", expand=True)
    listbox = ui.Listbox(frame, bg=INPUT_BG, fg=TEXT, font=(FONT, 10),
                         bd=0, highlightthickness=1, activestyle="none",
                         highlightbackground=BORDER, selectmode="extended",
                         selectbackground=BORDER, selectforeground=TEXT)
    listbox.pack(side="left", fill="both", expand=True)

    def fill():
        q = query.get().strip().lower()
        visible = [s for s in items if q in s.lower()]
        listbox.delete(0, "end")
        for site in visible:
            listbox.insert("end", site)
        shown.configure(text=f"Всего: {len(items)}" + (
            f", найдено: {len(visible)}" if q else ""))

    def add(_event=None):
        added, bad = 0, []
        for word in new.get().replace(",", " ").replace(";", " ").split():
            site, wild = sites._clean(word)
            item = ("*." if wild else "") + site
            if not site:
                bad.append(word)
            elif item not in map(_site, items):
                cat = category.get().strip().replace("#", "")
                items.insert(0, item + (f" # {cat}" if cat else ""))
                added += 1
        new.set(" ".join(bad))
        query.set("")
        fill()
        if bad:
            messagebox.showwarning(APP_NAME, "Не похоже на адрес сайта: "
                                   + ", ".join(bad), parent=dialog)
        entry.focus_set()

    def remove(_event=None):
        chosen = {listbox.get(i) for i in listbox.curselection()}
        if not chosen:
            return
        items[:] = [s for s in items if s not in chosen]
        fill()

    def load():
        path = filedialog.askopenfilename(
            parent=dialog, title="Список сайтов",
            filetypes=[("Текст", "*.txt"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                loaded_sites = site_list(f.read())
        except OSError as error:
            messagebox.showerror(APP_NAME, str(error), parent=dialog)
            return
        known = set(map(_site, items))
        items.extend(s for s in loaded_sites if _site(s) not in known)
        fill()

    def clear():
        if items and messagebox.askyesno(
                APP_NAME, f"Убрать все сайты ({len(items)})?", parent=dialog):
            items.clear()
            fill()

    def save():
        draft[key] = "\n".join(items)
        show_count(count, key)
        dialog.destroy()

    entry.bind("<Return>", add)
    listbox.bind("<Delete>", remove)
    query.trace_add("write", lambda *a: fill())
    make_button(buttons, "Готово", save).pack(side="right")
    make_button(buttons, "Отмена", dialog.destroy, "secondary").pack(
        side="right", padx=(0, 8))
    make_button(buttons, "Убрать выбранные", remove, "secondary",
                small=True).pack(side="left")
    make_button(buttons, "Из файла", load, "ghost", small=True).pack(
        side="left", padx=(8, 0))
    make_button(buttons, "Убрать все", clear, "ghost", small=True).pack(
        side="left", padx=(8, 0))
    fill()
    entry.focus_set()


def program_row(parent, title, text, files):
    row = plain(parent)
    row.pack(fill="x", pady=6)

    def toggle(on):
        names = {n for n in value(BLOCKED_PROGRAMS).split(",") if n}
        names = names | set(files) if on else names - set(files)
        draft[BLOCKED_PROGRAMS] = ",".join(sorted(names))

    blocked = set(value(BLOCKED_PROGRAMS).split(","))
    Switch(row, set(files) <= blocked, toggle).pack(side="right",
                                                    padx=(16, 0))
    words = plain(row)
    words.pack(side="left", fill="x", expand=True)
    lbl(words, title, 10, bold=True).pack(anchor="w")
    lbl(words, text, 9, MUTED, wraplength=440).pack(anchor="w")


opened = {"Режим работы", "Защита"}     # остальные разделы свёрнуты


def _header(parent, title, holder):
    lbl(parent, title, 9, MUTED, bold=True).pack(anchor="w", pady=(6, 4))
    holder.pack(fill="x", pady=(0, 8))


def section(parent, title):
    box = card(parent, 14)
    _header(parent, title, box)
    return box


def section_radio(parent, title, key, options):
    holder = plain(parent)
    _header(parent, title, holder)

    def draw():
        for child in holder.winfo_children():
            child.destroy()
        for option, name, text in options:
            option_card(holder, name, text or " ", value(key) == option,
                        lambda o=option: pick(o), wrap=560)

    def pick(option):
        draft[key] = option
        with ui.frozen(holder.winfo_toplevel()):
            draw()

    draw()


def switch_row(parent, title, text, key):
    row = plain(parent)
    row.pack(fill="x", pady=6)
    Switch(row, value(key) == "1",
           lambda on: draft.__setitem__(key, "1" if on else "0")).pack(
        side="right", padx=(16, 0))
    words = plain(row)
    words.pack(side="left", fill="x", expand=True)
    lbl(words, title, 10, bold=True).pack(anchor="w")
    if key in differs:
        badge(words, "По-другому у: " + ", ".join(differs[key])[:60],
              "warn").pack(anchor="w", pady=(2, 2))
    lbl(words, text, 9, MUTED, wraplength=440).pack(anchor="w")


def drives_section(parent):
    box = section(parent, "Видимость дисков")
    drives = info.get("drives", {}) if len(targets) == 1 else {}
    letters = set(drives)
    for setting in DRIVE_POLICIES:
        letters |= set(value(setting))
    if len(targets) > 1:
        letters |= {"C", "D"}
    if not letters:
        lbl(box, "Диски не найдены.", 9, MUTED).pack(anchor="w")
        return
    lbl(box, "Изменения видны после перезахода в Windows.", 9,
        MUTED).pack(anchor="w", pady=(0, 6))
    for letter in sorted(letters):
        row = plain(box)
        row.pack(fill="x", pady=3)
        for setting, text in (("blocked_drives", "Не открывать"),
                              ("hidden_drives", "Скрыть")):
            Switch(row, letter in value(setting),
                   lambda on, s=setting, d=letter: toggle_drive(s, d, on)
                   ).pack(side="right", padx=(6, 14))
            lbl(row, text, 9, MUTED).pack(side="right")
        title = f"{letter}:" + ("  (системный)"
                                if letter + ":" == SYSTEM_DRIVE else "")
        lbl(row, title, 10, bold=True).pack(side="left")
        if len(targets) == 1 and letter not in drives:
            badge(row, "нет на этом ПК").pack(side="left", padx=(8, 0))


def toggle_drive(setting, letter, on):
    letters = set(value(setting))
    if on:
        letters.add(letter)
    else:
        letters.discard(letter)
    draft[setting] = "".join(sorted(letters))


def apply():
    values = changed()
    if not values:
        messagebox.showinfo(APP_NAME, "Ничего не изменено.")
        return
    if "C" in value("blocked_drives") and "C" not in baseline.get(
            "blocked_drives", "") and not messagebox.askyesno(
                APP_NAME, "Запретить открывать системный диск C:?\n\n"
                          'Ученики не смогут открывать "Документы", '
                          '"Рабочий стол" и "Загрузки" через Проводник.',
                icon="warning", default="no"):
        return
    lines = [f"{title}: {text}" for title, text in change_lines()]
    if len(lines) > CONFIRM_LINES:
        lines[CONFIRM_LINES:] = [f"и ещё {len(lines) - CONFIRM_LINES}"]
    if not messagebox.askyesno(
            APP_NAME, f"Применить изменения ({len(values)}) на "
                      f"компьютерах: {len(targets)}?\n\n"
                      + "\n".join(lines)):
        return
    journal.add(f"Отправлены настройки компьютеров класса ({len(targets)}): "
                + ", ".join(sorted(values)))
    classroom.run_many([ip for ip, _ in targets], "apply_settings",
                       values=values)
    classroom.show_class()
