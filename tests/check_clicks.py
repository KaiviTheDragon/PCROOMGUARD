"""Нажать каждую кнопку, переключатель и карточку на каждой странице.

Ловит ошибки (в том числе тихие - logs.log_error), долгие нажатия и
открытые лишние окна. Всё, что меняет Windows, заменено пустышками:
запуск программ, запись реестра, файл hosts, извлечение дисков.
Вопросы получают ответ "нет", окна выбора файлов закрываются.
Запуск: python -u tests/check_clicks.py [часть/частей], например 1/4 -
части независимы, их можно запускать одновременно.
"""
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Ничего не запускать и не писать в реестр - до импорта программы
_done = subprocess.CompletedProcess([], 0, b"", b"")


class _NoProcess:
    def __init__(self, *a, **k):
        self.pid, self.returncode = 0, 0
        self.stdout = self.stdin = None

    def communicate(self, *a, **k):
        return b"", b""

    def wait(self, *a, **k):
        return 0

    def poll(self):
        return 0

    def kill(self):
        pass


subprocess.run = lambda *a, **k: _done
subprocess.call = subprocess.check_call = lambda *a, **k: 0
subprocess.check_output = lambda *a, **k: "" if (k.get("text") or k.get("universal_newlines") or k.get("encoding")) else b""
subprocess.Popen = _NoProcess
os.startfile = lambda *a, **k: None
import winreg  # noqa: E402
for _name in ("SetValueEx", "DeleteValue", "DeleteKey", "CreateKey",
              "CreateKeyEx", "DeleteKeyEx"):
    setattr(winreg, _name, lambda *a, **k: None)

from src.common import ui, state, network, security, diagnostics, logs  # noqa: E402
from src.common import dashboard, infopages, maintenance, widgets, disks  # noqa: E402
from src.common import screens, sites, devices, policy, autostart, guard  # noqa: E402
from src.common import lockscreen  # noqa: E402
from src.common.config import APP_VERSION  # noqa: E402
from src.admin import classroom, peers, health, diagnostics_view  # noqa: E402

diagnostics._persist_enabled = False
errors = []
logs.log_error = lambda where: errors.append(f"log_error[{where}]: "
                                             + traceback.format_exc(limit=4))
sites.write_hosts = lambda *a, **k: None
for name in dir(devices):
    if "eject" in name.lower():
        setattr(devices, name, lambda *a, **k: None)
security.IS_ADMIN = True


class S(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)

    def set(self, k, v):
        self[k] = str(v)

    def set_many(self, d, delete=()):
        self.update({k: str(v) for k, v in d.items()})
        for k in delete:
            self.pop(k, None)

    def delete(self, *keys):
        for k in keys:
            self.pop(k, None)

    def events(self, limit=100):
        return [(time.time() - i, "Запись %d" % i) for i in range(30)]

    def activity(self, *a):
        return [(time.time() - i, "program", "user", "Окно %d" % i) for i in range(50)]

    def close(self):
        pass


state.S = S(initialized="1", class_key="ab" * 32, mode="test")
state.root = ui.Root()
state.root.protocol("WM_DELETE_WINDOW", lambda: None)
state.root.report_callback_exception = lambda *exc: errors.append(
    "".join(traceback.format_exception(*exc, limit=6)))
state.root.destroy_real = state.root.destroy
state.root.destroy = lambda: errors.append("ВЫХОД ИЗ ПРОГРАММЫ по кнопке")


def drain(seconds=0.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        network.process_queues()
        state.root.update()
        time.sleep(0.005)


def clickable(widget):
    """Кнопки, переключатели и всё с обработчиком щелчка."""
    found = []
    stack = [widget]
    while stack:
        w = stack.pop()
        try:
            children = w.winfo_children()
        except ui.UIError:
            continue
        stack.extend(children)
        if isinstance(w, ui.Button) or isinstance(w, (widgets.Switch, widgets.CheckBox)):
            found.append(w)
        elif not isinstance(w, ui.Toplevel) and w.bind("<Button-1>"):
            found.append(w)
    return found


def label(w):
    for attr in ("text",):
        try:
            text = w.cget(attr)
            if text:
                return str(text)[:40]
        except (ui.UIError, AttributeError):
            pass
    for child in getattr(w, "winfo_children", lambda: [])():
        try:
            text = child.cget("text")
            if text:
                return str(text)[:40]
        except (ui.UIError, AttributeError):
            pass
    return type(w).__name__


def press(w):
    if isinstance(w, ui.Button):
        w.invoke()
    elif isinstance(w, (widgets.Switch, widgets.CheckBox)):
        w.click()
    else:
        w.event_generate("<Button-1>", x=2, y=2)


def press_menu(menu, x=0, y=0):
    """Меню не показываем (оно ждало бы щелчка) - жмём каждый пункт."""
    last = menu.index("end")
    for i in range(0 if last is None else last + 1):
        if menu.type(i) != "command" or menu.entrycget(i, "state") == "disabled":
            continue
        text = menu.entrycget(i, "label")
        if text.startswith(("Выход", "Выйти")):
            continue
        print(f"    пункт меню: {text}", flush=True)
        try:
            menu.invoke(i)
        except Exception:
            errors.append(f"пункт меню {text}: " + traceback.format_exc(limit=6))
        drain(0.1)
        close_extra_windows()


def close_extra_windows():
    for w in state.root.winfo_children():
        if isinstance(w, ui.Toplevel):
            try:
                w.destroy()
            except ui.UIError:
                pass


PAGES = []
for role in ("admin", "student"):
    for fn in (dashboard.show_dashboard, dashboard.show_reaction,
               dashboard.show_restrictions, dashboard.show_mode,
               disks.show_disks, maintenance.show_service,
               infopages.show_log, infopages.show_activity,
               infopages.show_help):
        PAGES.append((role, fn))
PAGES += [("admin", classroom.show_class), ("admin", health.show_health),
          ("admin", diagnostics_view.show_page)]

if len(sys.argv) > 1:
    part, parts = map(int, sys.argv[1].split("/"))
    PAGES = PAGES[part - 1::parts]

classroom.searched = True
peers.computers = [("192.0.2.%d" % i, {"name": "ПК-%d" % i, "version": APP_VERSION,
                        "mode": "test", "protocol": 1, "secure": True,
                        "capabilities": [], "device_id": "d%d" % i})
                       for i in range(1, 4)]
report, slow = [], []
patches = [mock.patch.object(network, "run_async"),
           mock.patch.object(network, "Monitor"),
           mock.patch.object(network, "class_key", return_value=bytes(32)),
           mock.patch.object(disks, "present_drives", return_value={}),
           mock.patch.object(security, "has_recovery_code", return_value=True),
           mock.patch.object(lockscreen, "play_block_sound", create=True),
           mock.patch.object(ui.messagebox, "askyesno", return_value=False),
           mock.patch.object(ui.messagebox, "askyesnocancel", return_value=None),
           mock.patch.object(ui.messagebox, "showinfo"),
           mock.patch.object(ui.messagebox, "showwarning"),
           mock.patch.object(ui.messagebox, "showerror",
                             side_effect=lambda t, m, **k: errors.append("showerror: " + str(m)[:200])),
           mock.patch.object(ui.filedialog, "askopenfilename", return_value=""),
           mock.patch.object(ui.filedialog, "askopenfilenames", return_value=()),
           mock.patch.object(ui.filedialog, "asksaveasfilename", return_value=""),
           mock.patch.object(ui.filedialog, "askdirectory", return_value=""),
           mock.patch.object(ui.simpledialog, "askstring", return_value=None),
           mock.patch.object(ui.Toplevel, "wait_window", lambda self, w=None: None),
           mock.patch.object(ui.Root, "wait_window", lambda self, w=None: None),
           mock.patch.object(ui.Toplevel, "grab_set", lambda self: None),
           mock.patch.object(guard, "hide_window"),
           mock.patch.object(ui.Menu, "popup", press_menu),
           mock.patch.object(autostart, "enable_autostart"),
           mock.patch.object(autostart, "disable_autostart")]
for p in patches:
    p.start()
try:
    for role, fn in PAGES:
        state.ROLE = role
        for child in state.root.winfo_children():  # прошлая страница - целиком
            child.destroy()
        widgets.main_frame = widgets._shown_frame = widgets._shell = None
        widgets._swap_job = widgets._content_job = widgets._window_size = None
        errors.clear()
        fn()
        drain()
        if errors:
            report.append((f"{role}:{fn.__name__}", "ОТКРЫТИЕ СТРАНИЦЫ", errors[:]))
        count = len(clickable(state.root))
        for i in range(count):
            fn()
            drain(0.1)
            items = clickable(state.root)
            if i >= len(items):
                break
            w = items[i]
            name = label(w)
            if name.startswith(("Выход", "Выйти")):
                continue
            errors.clear()
            print(f"  жму: {role}:{fn.__name__} / {name}", flush=True)
            started = time.monotonic()
            try:
                press(w)
            except Exception:
                errors.append(traceback.format_exc(limit=6))
            took = time.monotonic() - started
            drain(0.15)
            if took > 0.3:
                slow.append((f"{role}:{fn.__name__}", name, round(took, 2)))
            if errors:
                report.append((f"{role}:{fn.__name__}", name, errors[:]))
                print("  !!! ОШИБКА: " + " | ".join(e.strip().splitlines()[-1]
                                                   for e in errors), flush=True)
            close_extra_windows()
        print(f"{role}:{fn.__name__}: элементов {count}", flush=True)
finally:
    for p in patches:
        p.stop()

print("\n=== ОШИБКИ ===")
for page, name, errs in report:
    print(f"- {page} / {name}")
    for e in errs:
        print("    " + e.strip().replace("\n", "\n    ")[:900])
print("\n=== ДОЛГИЕ НАЖАТИЯ (>0.3 с) ===")
for page, name, took in slow:
    print(f"- {page} / {name}: {took} с")
print(f"\nИТОГО ошибок: {len(report)}, долгих: {len(slow)}")
os._exit(0)
