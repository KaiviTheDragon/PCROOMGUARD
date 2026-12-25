"""Все режимы окна экранов по-настоящему: программа ученика (agent.py) и окно
администратора в одном процессе, связь через сеть этого ПК.

То, что меняет Windows или закрывает экран (блокировка, выключение,
настройки, сообщение, показ демонстрации), заменено записью вызова.
Запуск: python -u tests/check_modes.py (на экране появятся окна - не
закрывайте их, проверка закроет сама).
"""
import base64
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import ui, state, network, security, diagnostics, settings, widgets  # noqa: E402
from src.common import lockscreen, guard, policy, screen_stream  # noqa: E402
from src.common.network import protocol  # noqa: E402
from src.common.config import CLASS_SCREEN, REMOTE_SCREEN  # noqa: E402

diagnostics._persist_enabled = False
security.IS_ADMIN = False               # без netsh и брандмауэра

calls = []
tmp = tempfile.mkdtemp()
state.ROLE = "student"
state.S = settings.Settings(Path(tmp) / "t.sqlite3")
state.S.set_many({"class_key": "ab" * 32, "remote_console": "1",
                  "initialized": "1", "device_id": "check-modes"})

from src.student import agent, tools, remote_exec   # noqa: E402  регистрирует команды
from src.admin import classroom, demo, peers, remote, screens_view  # noqa: E402

lockscreen.show_blocker = lambda *a, **k: calls.append("blocker")
lockscreen.close_blocker = lambda *a, **k: calls.append("close_blocker")
guard.check_usb = lambda *a, **k: None
policy.sync_policy = lambda *a, **k: None
remote_exec.POWER = {k: ["cmd.exe", "/c", "rem", k] for k in remote_exec.POWER}
network.handlers["message"] = lambda text: (calls.append(("message", text)),
                                            {"ok": True})[1]


def fake_demo_tick():
    frames = tools._demo["frames"]
    if frames is not None and not frames.empty():
        calls.append("demo_frame")


tools.demo_tick = fake_demo_tick

# Роль в пакете: ответы сервера - от ученика, запросы - от администратора
orig_pack = protocol.pack


def pack(key, obj, legacy=False):
    frame, server = sys._getframe(1), False
    while frame is not None:
        if frame.f_code.co_name in ("serve", "accept", "refuse", "_answer_probes"):
            server = True
            break
        frame = frame.f_back
    saved = state.ROLE
    state.ROLE = "student" if server else "admin"
    try:
        return orig_pack(key, obj, legacy)
    finally:
        state.ROLE = saved


protocol.pack = pack
network.start()
time.sleep(0.4)
agent.update_snapshot()
state.ROLE = "admin"
state.root = ui.Root()
state.root.protocol("WM_DELETE_WINDOW", lambda: None)


def pump(seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        network.process_queues()
        state.root.update()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until is None


for _ in range(10):                     # порт мог освобождаться после прошлого запуска
    found = network.discover(addresses=("127.0.0.1",))
    peers.computers = [(ip, info) for ip, info in found
                           if info.get("device_id") == "check-modes"]
    if peers.computers:
        break
    time.sleep(0.5)
if not peers.computers:
    print("FAIL: ученик не найден поиском")
    os._exit(1)
ip = peers.computers[0][0]
results = []


def watchdog(name):
    """Режим не должен останавливать программу."""
    done = threading.Event()

    def bark():
        if not done.wait(15):
            print(f"FAIL: ЗАВИСАНИЕ в режиме {name}")
            traceback.print_stack(sys._current_frames()[threading.main_thread().ident])
            os._exit(2)
    threading.Thread(target=bark, daemon=True).start()
    return done


def window(word):
    return lambda: any(isinstance(w, ui.Toplevel) and word in w.title()
                       for w in state.root.winfo_children())


checks = {
    "view": window("просмотр"), "control": window("управление"),
    "terminal": window("терминал"), "files": window("файлы"),
    "settings": lambda: widgets.screen_name == REMOTE_SCREEN and bool(remote.info),
    "message": lambda: ("message", "Привет, класс") in calls,
    "demo": lambda: "demo_frame" in calls,
    "lock": lambda: "blocker" in calls,
    "unlock": lambda: calls.count("close_blocker") >= 2,
    "restart": lambda: "Команда выполнена" in classroom.last_action,
    "shutdown": lambda: "Команда выполнена" in classroom.last_action,
    "journal": window("Журнал"), "activity": window("Действия"),
}

widgets.screen_name = CLASS_SCREEN
with mock.patch.object(classroom, "scan"), \
     mock.patch.object(peers, "others",       # свой ПК окно не показывает
                       return_value=[i for i, _ in peers.computers]), \
     mock.patch.object(screens_view, "ask_text", return_value="Привет, класс"), \
     mock.patch.object(screens_view.messagebox, "askyesno", return_value=True):
    grid = screens_view.Grid()
    grid.win.protocol("WM_DELETE_WINDOW", lambda: None)
    pump(1)
    for key, _, _ in screens_view.MODES:
        if not key:
            continue
        classroom.last_action = ""
        grid.set_mode(key)
        done = watchdog(key)
        started = time.monotonic()
        try:
            grid.act("check-modes")
            ok, extra = pump(8, checks[key]), ""
        except Exception as error:
            ok, extra = False, repr(error)
        done.set()
        if key == "demo":
            demo.stop()
        results.append((key, ok, round(time.monotonic() - started, 2),
                        extra or classroom.last_error[:80]))
        for w in list(state.root.winfo_children()):
            if isinstance(w, ui.Toplevel) and w is not grid.win:
                try:
                    w.destroy()
                except ui.UIError:
                    pass
        widgets.screen_name = CLASS_SCREEN
        pump(0.3)
    grid.close()

# Файлы: 1 МБ туда и обратно во временную папку
payload = os.urandom(1 << 20)
folder = os.path.join(tmp, "получено")
started = time.monotonic()
try:
    network.send_command(ip, "file_put", folder=folder, name="тест.bin", offset=0,
                         data=base64.b64encode(payload).decode(), last=True)
    listed = network.send_command(ip, "file_list", folder=folder)["files"]
    back = base64.b64decode(network.send_command(
        ip, "file_read", folder=folder, name="тест.bin", offset=0)["data"])
    results.append(("files transfer", back == payload
                    and listed == [["тест.bin", len(payload)]],
                    round(time.monotonic() - started, 2), ""))
except Exception as error:
    results.append(("files transfer", False, 0, repr(error)))
try:
    out = network.send_command(ip, "exec", kind="shell", command="echo привет")
    results.append(("console exec", "привет" in out["output"], 0, ""))
except Exception as error:
    results.append(("console exec", False, 0, repr(error)))

# Без разрешения удалённых команд: терминал и файлы - отказ, питание - можно
state.S.set("remote_console", "0")
for name, action in (
        ("terminal refused", lambda: screen_stream.open_channel(ip, "terminal", {}, b"terminal")),
        ("files refused", lambda: network.send_command(ip, "file_list", folder=folder))):
    try:
        action()
        results.append((name, False, 0, "выполнилось без разрешения"))
    except Exception as error:
        results.append((name, "выключены" in str(error), 0, str(error)[:60]))
try:
    network.send_command(ip, "exec", kind="restart")
    results.append(("power without console", True, 0, ""))
except Exception as error:
    results.append(("power without console", False, 0, str(error)[:60]))

for key, ok, sec, extra in results:
    print(("OK  " if ok else "FAIL"), key, f"{sec}s", extra)
print("FAILED:", sum(1 for r in results if not r[1]))
network.stop()
os._exit(0)
