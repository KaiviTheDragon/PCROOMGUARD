"""Срочные события ученического ПК для администратора (UDP)."""

import socket
import threading
import time

from src.common import logs
from src.common.config import NET_ALERT_PORT, ROLE_STUDENT
from src.common.network import firewall, protocol, tasks

RETRY_SEC = 3

_admin_ip = None            # последний администратор, искавший этот ПК
_started = False


def remember_admin(ip):
    global _admin_ip
    _admin_ip = ip


def alert_admin(kind, text):
    key = protocol.class_key()
    if key is None or not _admin_ip:
        return
    try:
        packet, _ = protocol.pack(key, {"t": "alert", "kind": kind,
                                        "text": text,
                                        "name": socket.gethostname()})
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(packet, (_admin_ip, NET_ALERT_PORT))
    except OSError:
        pass


def start_alerts(callback):
    """Программа администратора: приём срочных событий."""
    global _started
    if _started:
        return
    _started = True
    firewall.open_alert_firewall()
    threading.Thread(target=_loop, args=(callback,), daemon=True,
                     name="network-alerts").start()


def _loop(callback):
    logged = False
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("", NET_ALERT_PORT))
                while True:
                    _receive(sock, callback)
        except OSError:
            if not logged:
                logs.log_error("alert socket")
                logged = True
        time.sleep(RETRY_SEC)


def _receive(sock, callback):
    data, _ = sock.recvfrom(65535)
    key = protocol.class_key()
    msg = protocol.unpack(key, data, any_version=True) if key else None
    if msg and msg.get("t") == "alert" and msg.get("r") == ROLE_STUDENT:
        tasks.ui_queue.put((callback, msg))
