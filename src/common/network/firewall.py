"""Правила брандмауэра Windows для портов программы."""

import subprocess

from src.common import logs, security, state
from src.common.config import APP_NAME, NET_ALERT_PORT, NET_TCP_PORT, NET_UDP_PORT

NO_WINDOW = 0x08000000


def _netsh(*args):
    result = subprocess.run(["netsh", "advfirewall", "firewall"] + list(args),
                            capture_output=True, creationflags=NO_WINDOW)
    return result.returncode == 0


def _allow(name, proto, port):
    return _netsh("add", "rule", f"name={APP_NAME} {name}", "dir=in",
                  "action=allow", f"protocol={proto}", f"localport={port}")


def _open_once(flag, rules):
    """Правила добавляются один раз, отметка - в настройках."""
    if not security.IS_ADMIN or state.S.get(flag) == "1":
        return
    if all([_allow(*rule) for rule in rules]):
        state.S.set(flag, "1")
    else:
        logs.log_error("firewall rule")


def open_firewall():
    """Ученик: поиск и команды."""
    if security.IS_ADMIN and state.S.get("firewall_rule") != "1":
        close_firewall()            # без дублей после сброса настроек
    _open_once("firewall_rule", [("UDP", "UDP", NET_UDP_PORT),
                                 ("TCP", "TCP", NET_TCP_PORT)])


def open_alert_firewall():
    """Администратор: срочные события."""
    _open_once("alert_firewall", [("alerts", "UDP", NET_ALERT_PORT)])


def close_firewall():
    for proto in ("UDP", "TCP"):
        _netsh("delete", "rule", f"name={APP_NAME} {proto}")
