"""Удалённые команды: запуск, консоль, питание."""

import subprocess
import threading
import time

from src.common import journal
from src.common import network
from src.common import state

SETTING = "remote_console"
TIMEOUT = 60                # консольная команда дольше - прерывается
MAX_OUTPUT = 20000
POWER = {
    "restart": ["shutdown", "/r", "/t", "0"],
    "shutdown": ["shutdown", "/s", "/t", "0"],
    "logoff": ["shutdown", "/l"],
    "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
}
NO_WINDOW = 0x08000000


_cmd_lock = threading.Lock()


def _start(start):
    """Запуск при запрете cmd: запрет снимается на долю секунды."""
    from src.common import policy
    with _cmd_lock:
        blocked = (policy.restriction_wanted("restrict_cmd")
                   and policy.restriction_is_set("restrict_cmd"))
        if blocked:
            policy.set_restriction("restrict_cmd", False)
        try:
            process = start()
            if blocked:
                time.sleep(0.4)             # cmd успевает прочитать запрет
        finally:
            if blocked:
                policy.set_restriction("restrict_cmd", True)
    return process


def _log(text):
    # SQLite - только из главного потока
    network.call_in_main(lambda: journal.add(text), "journal", 5)


def cmd_exec(kind, command=""):
    # Питание доступно всегда, запуск команд - только с разрешения
    if kind not in POWER and state.S.get(SETTING, "0") != "1":
        raise RuntimeError("удалённые команды на этом ПК выключены")
    command = str(command).strip()
    if kind == "run":
        if not command:
            raise RuntimeError("пустая команда")
        _log(f"Запуск с ПК администратора: {command}")
        _start(lambda: subprocess.Popen(f'start "" {command}', shell=True,
                                        creationflags=NO_WINDOW))
        return {"output": "Запущено."}
    if kind == "shell":
        if not command:
            raise RuntimeError("пустая команда")
        _log(f"Команда консоли с ПК администратора: {command}")
        process = _start(lambda: subprocess.Popen(
            command, shell=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW))
        try:
            out, _ = process.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            return {"output": f"Прервано: дольше {TIMEOUT} секунд.",
                    "code": -1}
        text = out.decode("oem", "replace")
        return {"output": text[-MAX_OUTPUT:] or "(пусто)",
                "code": process.returncode}
    if kind in POWER:
        names = {"restart": "перезагрузка", "shutdown": "выключение",
                 "logoff": "выход из Windows", "lock": "блокировка Windows"}
        _log(f"С ПК администратора: {names[kind]}.")
        subprocess.Popen(POWER[kind], creationflags=NO_WINDOW)
        return {"output": "Выполнено."}
    raise RuntimeError("неизвестный вид команды")
