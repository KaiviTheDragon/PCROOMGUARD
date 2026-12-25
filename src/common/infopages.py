"""Журнал событий и справка."""

import time
from src.common import ui
from src.common.ui import filedialog, messagebox

from src.common import dashboard
from src.common import journal
from src.common import state
from src.common.config import ACCENT, ACTIVITY_KINDS, APP_NAME, APP_VERSION, BORDER, DEVELOPER, FONT, HELP_SCREEN, INPUT_BG, LOG_SCREEN, MUTED, TEXT
from src.common.widgets import card, lbl, make_button, plain, scroll_area


def show_log():
    content = dashboard.page(LOG_SCREEN, "Журнал событий",
                             "Последние события на этом компьютере, новые "
                             "сверху.")
    actions = plain(content)
    actions.pack(fill="x", side="bottom", pady=(12, 0))
    make_button(actions, "Очистить журнал", clear_log, "secondary").pack(
        side="right")
    make_button(actions, "Обновить", show_log, "secondary").pack(
        side="right", padx=(0, 8))
    if state.ROLE != "admin":
        make_button(actions, "Действия на компьютере", show_activity,
                    "secondary").pack(side="left")

    events = state.S.events(200)
    if not events:
        lbl(content, "Журнал пуст.", 10, MUTED).pack(anchor="w")
        return
    ui.JournalView(content, events).pack(fill="both", expand=True)


def show_activity():
    content = dashboard.page(LOG_SCREEN, "Действия на компьютере",
                             "Входы в Windows, открытые программы и окна. "
                             "Новые сверху.")
    make_button(content, "Журнал программы", show_log, "secondary").pack(
        side="bottom", anchor="e", pady=(12, 0))
    activity_view(content, state.S.activity(3000), "этот компьютер")


def activity_view(parent, rows, name):
    """rows - [(время, вид, пользователь, текст)]."""
    bar = plain(parent)
    bar.pack(fill="x", pady=(0, 8))
    text = ui.Text(parent, bg=INPUT_BG, fg=TEXT, font=(FONT, 9), bd=0,
                   relief="flat", highlightthickness=1, wrap="word",
                   highlightbackground=BORDER, padx=10, pady=8, height=10)
    chosen = {"kind": None}
    buttons = {}

    def fill(kind):
        chosen["kind"] = kind
        for k, button in buttons.items():
            button.configure(fg=ACCENT if k == kind else MUTED)
        shown = [row for row in rows if kind is None or row[1] == kind]
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("end", "\n".join(map(activity_line, shown))
                    or "Записей нет.")
        text.configure(state="disabled")

    for kind, title in [(None, "Все")] + list(ACTIVITY_KINDS.items()):
        buttons[kind] = make_button(bar, title, lambda k=kind: fill(k),
                                    "ghost", small=True)
        buttons[kind].pack(side="left")
    make_button(bar, "Сохранить в файл",
                lambda: save_activity(rows, chosen["kind"], name),
                "secondary", small=True).pack(side="right")
    text.pack(fill="both", expand=True)
    fill(None)


def activity_line(row):
    ts, _, user, text = row
    stamp = time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(ts))
    return f"{stamp}  {user}  {text}"


def save_activity(rows, kind, name):
    path = filedialog.asksaveasfilename(
        parent=state.root, title="Сохранить журнал действий",
        defaultextension=".txt",
        initialfile="Действия " + name.replace(" ", "_") + " "
                    + time.strftime("%Y-%m-%d") + ".txt",
        filetypes=[("Текст", "*.txt")])
    if not path:
        return
    shown = [row for row in rows if kind is None or row[1] == kind]
    head = (f"Журнал действий: {name}\nСохранён: "
            + time.strftime("%d.%m.%Y %H:%M") + "\n\n")
    try:
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(head + "\n".join(map(activity_line, reversed(shown)))
                    + "\n")
    except OSError as error:
        messagebox.showerror(APP_NAME, f"Не удалось сохранить файл:\n{error}")


def clear_log():
    if not messagebox.askyesno(APP_NAME, "Очистить журнал событий?"):
        return
    state.S.clear_events()
    journal.add("Журнал очищен.")
    show_log()


HELP = [
    ("С чего начать",
     "1. На своём компьютере запустите PCROOMGUARD_Admin, задайте пароль "
     "и запишите код восстановления.\n"
     "2. \"Класс\" - \"Создать ключ класса\". Программа предложит "
     "сохранить файл подключения - сохраните его на флешку.\n"
     "3. На каждом компьютере учеников запустите PCROOMGUARD_Student, "
     "задайте пароль, затем \"Обслуживание\" - \"Загрузить настройки из "
     "файла\" и выберите файл подключения.\n"
     "4. Вернитесь к своему компьютеру: через несколько секунд компьютеры "
     "появятся в \"Классе\".\n"
     "5. Выберите все ПК, \"Ещё\" - \"Настроить\", включите режим защиты "
     "и нужные запреты, нажмите \"Применить\".\n"
     "6. \"Обслуживание\" - \"Сохранить резервную копию\" ключей. Храните "
     "её не на этом компьютере."),
    ("Как открыть программу",
     "Ctrl+Shift+F12 или двойной щелчок по значку возле часов. На "
     "компьютерах учеников окно скрыто, открыть его можно только "
     "с паролем."),
    ("Класс: что где",
     "Галочками выбираются ПК, без галочек кнопки действуют на все. "
     "Сверху: \"Заблокировать\", \"Разблокировать\" и \"Ещё\" (настроить, "
     "команды, экраны, файлы, обновить программу учеников). Действия с "
     "одним ПК - кнопка \"...\" или правый щелчок по строке, двойной "
     "щелчок открывает его экран. Цвет точки: зелёный - защита включена, "
     "жёлтый - включена частично, серый - выключена. Серые строки - ПК, "
     "которые сейчас не отвечают."),
    ("Режим защиты и тестовый режим",
     "В тестовом режиме запреты Windows, скрытие дисков, запрет программ "
     "и фильтр сайтов не действуют - удобно проверить настройки. Всё "
     "это работает только в режиме защиты. \"Выключить защиту\" "
     "переводит ПК в тестовый режим и снимает всё сразу."),
    ("Флешки и телефоны",
     "Разрешены только накопители из списка доверенных. На чужую флешку "
     "программа отвечает выбранной реакцией: экран блокировки, "
     "безопасное извлечение или запрет всех съёмных дисков. Разрешить "
     "устройство можно паролем на экране блокировки или из \"Класса\"."),
    ("Запреты Windows и программы",
     "\"Настроить\" - \"Ограничения\": диспетчер задач, командная строка, "
     "реестр, панель управления, рабочий стол и другое. Там же - "
     "запрещённые программы: они не запустятся ни из какой папки."),
    ("Сайты",
     "Меню \"Сайты\". vk.com закрывает сайт со всеми поддоменами, *.io - "
     "все сайты зоны .io. Исключения сильнее запретов. Ученик видит "
     "страницу блокировки и может попросить доступ: вам откроется окно "
     "с кнопками \"15 мин\", \"45 мин\", \"Отказать\". Фильтр работает "
     "только в режиме защиты."),
    ("Экраны",
     "Меню \"Экраны\": миниатюры всех ПК. Двойной щелчок - открыть экран, "
     "только смотреть или управлять. \"Быстрее\" в окне просмотра - "
     "больше кадров в секунду, картинка проще."),
    ("Команды, сообщения и файлы",
     "Сначала на ПК учеников: \"Настроить\" - \"Дополнительно\" - "
     "\"Удалённые команды\". Затем \"Ещё\" - \"Команды\": запуск программ, "
     "консоль, перезагрузка, сообщение ученикам. \"Ещё\" - \"Файлы\": "
     "раздать задания и собрать работы."),
    ("Уведомления",
     "Появляются в правом нижнем углу, без звука. Какие именно "
     "показывать - \"Обслуживание\" - \"Уведомления\"."),
    ("Состояние ПК",
     "Меню \"Состояние\" - \"Проверить все ПК\": память, диски, Windows. "
     "Сначала показаны ПК, где пора что-то делать."),
    ("Обновление программы учеников",
     "Соберите новую версию и выберите её: \"Ещё\" - \"Обновить "
     "программу учеников\". Файл проверяется цифровой подписью. Если "
     "новая версия не запустится, ПК сам вернёт старую."),
    ("Если что-то пошло не так",
     "Снять все запреты на одном ПК: \"Обзор\" - \"Восстановить "
     "систему\". Забыли пароль - \"Забыли пароль?\" и код "
     "восстановления. Сломался ваш ПК - установите программу на другой "
     "и \"Обслуживание\" - \"Восстановить из копии\"."),
    ("Журналы",
     "\"Журнал\" - события программы: устройства, изменения настроек, "
     "команды. \"Действия на компьютере\" - что делал ученик: входы, "
     "программы, окна, попытки открыть сайты. Действия любого ПК можно "
     "открыть из \"Класса\" и сохранить в файл."),
]


def show_help():
    content = dashboard.page(HELP_SCREEN, "Справка",
                             "Начните с первого раздела, остальные - по задачам.")
    rows = scroll_area(content)
    about = card(rows, 14)
    about.pack(fill="x", pady=(0, 8))
    lbl(about, f"{APP_NAME} {APP_VERSION}", 10, bold=True).pack(anchor="w")
    lbl(about, f"Разработчик: {DEVELOPER}", 9, MUTED).pack(anchor="w",
                                                        pady=(2, 0))
    for title, text in HELP:
        box = card(rows, 14)
        box.pack(fill="x", pady=(0, 8))
        lbl(box, title, 10, bold=True).pack(anchor="w")
        lbl(box, text, 9, MUTED, wraplength=600).pack(anchor="w",
                                                      pady=(2, 0))
