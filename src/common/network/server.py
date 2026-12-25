"""Ученический ПК: ответы на поиск (UDP) и выполнение команд (TCP)."""

import secrets
import socket
import threading

from src.common import logs, state
from src.common.config import (
    APP_VERSION, NET_TCP_PORT, NET_UDP_PORT, PROTOCOL_VERSION, ROLE_STUDENT,
)
from src.common.network import alerts, firewall, protocol, tasks, updates

BIND_RETRY_SEC = 3          # порт ещё занят (старая копия не закрылась)
REOPEN_SEC = 1              # пауза перед заменой отказавшего сокета
CONN_TIMEOUT = 15

handlers = {}               # команда -> функция, главный поток (agent.py)
thread_handlers = {}        # то же, но выполняется в сетевом потоке
stream_handlers = {}        # команда забирает соединение себе (трансляция)

_snapshot = {}              # состояние этого ПК (обновляет главный поток)
_stop = None                # threading.Event текущего запуска приёма
_sockets = []
_sockets_lock = threading.Lock()


def set_snapshot(value):
    global _snapshot
    _snapshot = value


def get_snapshot():
    return _snapshot


def _status():
    """Состояние для ответа на поиск. Пустым не бывает: ответ без имени и
    ID администратор принял бы за ещё один компьютер."""
    if _snapshot.get("name"):
        return dict(_snapshot)
    return {
        "name": socket.gethostname(), "version": APP_VERSION,
        "protocol": PROTOCOL_VERSION, "secure": True,
        "device_id": state.S.get("device_id", ""),
        "capabilities": sorted(set(handlers) | set(thread_handlers)
                               | set(stream_handlers)),
        "mode": state.S.get("mode", "test"),
    }


def start():
    """Приём команд и поиск. Повторный вызов ничего не делает."""
    global _stop
    if (_stop is not None or state.ROLE != ROLE_STUDENT
            or protocol.class_key() is None):
        return
    _stop = threading.Event()
    firewall.open_firewall()
    for kind, port, work in (
            (socket.SOCK_DGRAM, NET_UDP_PORT, _answer_probes),
            (socket.SOCK_STREAM, NET_TCP_PORT, _accept)):
        threading.Thread(target=_listen, args=(kind, port, work, _stop),
                         daemon=True, name=f"network-{port}").start()


def stop():
    """Освободить порты (перед запуском обновлённой копии)."""
    global _stop
    if _stop is not None:
        _stop.set()
        _stop = None
    with _sockets_lock:
        sockets, _sockets[:] = list(_sockets), []
    for sock in sockets:
        _close(sock)


def _close(sock):
    try:
        sock.close()
    except OSError:
        pass


def _bind(kind, port, stop_event):
    logged = False
    while not stop_event.is_set():
        sock = socket.socket(socket.AF_INET, kind)
        try:
            sock.bind(("", port))
        except OSError:
            _close(sock)
            if not logged:
                logs.log_error(f"bind {port}")
                logged = True
            stop_event.wait(BIND_RETRY_SEC)
            continue
        with _sockets_lock:
            if not stop_event.is_set():     # не остановили, пока открывали
                _sockets.append(sock)
                return sock
        _close(sock)
    return None


def _listen(kind, port, work, stop_event):
    """Держать порт открытым: отказавший сокет заменяется новым."""
    while not stop_event.is_set():
        sock = _bind(kind, port, stop_event)
        if sock is None:
            return
        try:
            work(sock, stop_event)
        except Exception:
            if not stop_event.is_set():
                logs.log_error(f"listen {port}")
        with _sockets_lock:
            if sock in _sockets:
                _sockets.remove(sock)
        _close(sock)
        stop_event.wait(REOPEN_SEC)


def _answer_probes(sock, stop_event):
    while not stop_event.is_set():
        try:
            data, addr = sock.recvfrom(65535)
        except ConnectionResetError:
            continue                # прошлый ответ не дошёл, сокет исправен
        key = protocol.class_key()
        # Отвечаем любой версии - для обновления
        msg = protocol.unpack(key, data, any_version=True) if key else None
        if (not msg or msg.get("t") != "discover"
                or not protocol.from_admin(msg)):
            continue
        alerts.remember_admin(addr[0])
        reply, _ = protocol.pack(key, {"t": "here", "reply_to": msg["nonce"],
                                       "status": _status()})
        try:
            sock.sendto(reply, addr)
        except OSError:
            pass


def _accept(server, stop_event):
    server.listen(16)
    while not stop_event.is_set():
        try:
            conn, _ = server.accept()
        except ConnectionResetError:
            continue                # клиент передумал до приёма
        try:
            threading.Thread(target=serve, args=(conn,), daemon=True,
                             name="network-serve").start()
        except RuntimeError:        # Windows не дала создать поток
            logs.log_error("serve thread")
            _close(conn)


def serve(conn):
    """Одно соединение: команды по очереди, каждая со своим challenge."""
    with conn:
        try:
            conn.settimeout(CONN_TIMEOUT)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if protocol.class_key() is None:
                return
            challenge = secrets.token_hex(16)
            conn.sendall(challenge.encode("ascii") + b"\n")
            while challenge:
                challenge = _serve_one(conn, challenge)
                conn.settimeout(CONN_TIMEOUT)
        except OSError:
            pass


def _serve_one(conn, challenge):
    """Выполнить один запрос. Возвращает challenge следующего или None."""
    data, rest = protocol.read_head(conn)
    key = protocol.class_key()
    msg = protocol.unpack(key, data, any_version=True) if key and data else None
    if (not msg or msg.get("challenge") != challenge
            or not protocol.from_admin(msg)):
        return None
    if msg.get("t") == "update":
        ok, result = updates.receive(conn, msg, rest)
        keepalive = False
    elif msg.get("t") == "cmd" and msg.get("p") == PROTOCOL_VERSION:
        cmd = msg.get("cmd")
        if cmd in stream_handlers:
            stream_handlers[cmd](conn, key, msg, rest)
            return None
        ok, result = _execute(str(cmd), msg.get("args") or {})
        keepalive = msg.get("keepalive") is True
    else:
        return None
    following = secrets.token_hex(16) if keepalive else None
    reply, _ = protocol.pack(key, {"t": "result", "reply_to": msg["nonce"],
                                   "ok": ok, "data": result,
                                   "next_challenge": following})
    conn.sendall(reply + b"\n")
    return following


def _execute(cmd, args):
    if not isinstance(args, dict):
        return False, "неизвестная команда"
    if cmd in thread_handlers:      # долгие команды: окно не ждёт
        try:
            return True, thread_handlers[cmd](**args)
        except Exception as error:
            return False, str(error)
    handler = handlers.get(cmd)
    if handler is None:
        return False, "неизвестная команда"
    return tasks.call_in_main(lambda: handler(**args), cmd)
