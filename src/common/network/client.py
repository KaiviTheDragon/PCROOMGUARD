"""ПК администратора: команды ученическим ПК."""

import socket
import time
from concurrent.futures import ThreadPoolExecutor

from src.common import diagnostics
from src.common.config import NET_TCP_PORT, ROLE_STUDENT
from src.common.network import protocol

CONNECT_SEC = 2
RETRY_PAUSE_SEC = 0.3
MAX_PARALLEL = 16


def connect(ip, tries=1):
    """Повторяется только соединение: команда при этом ещё не отправлена."""
    for attempt in range(tries):
        try:
            conn = socket.create_connection((ip, NET_TCP_PORT),
                                            timeout=CONNECT_SEC)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return conn
        except OSError:
            if attempt == tries - 1:
                raise
            time.sleep(RETRY_PAUSE_SEC)


class CommandSession:
    """Один TCP-канал для последовательных запросов одного рабочего потока.

    Запросы и ответы зашифрованы, каждый запрос имеет новый challenge.
    Со старым учеником соединение закрывается после каждого ответа.
    """

    def __init__(self, ip):
        self.ip = ip
        self.conn = None
        self.challenge = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self.conn is not None:
            self.conn.close()
        self.conn = self.challenge = None

    def send(self, cmd, timeout=12, **args):
        started = time.monotonic()
        error = None
        key = protocol.class_key()
        if key is None:
            raise RuntimeError("ключ класса не задан")
        try:
            return self._exchange(key, cmd, timeout, args)
        except Exception as exc:
            error = exc
            self.close()
            raise                   # не повторять уже отправленную команду
        finally:
            diagnostics.record("command", cmd, time.monotonic() - started,
                               self.ip, error)

    def _exchange(self, key, cmd, timeout, args):
        if self.conn is None:
            self.conn = connect(self.ip, tries=2)
            self.conn.settimeout(timeout)
            self.challenge = (protocol.read_line(self.conn)
                              or b"").decode("ascii")
        self.conn.settimeout(timeout)
        if not self.challenge:
            raise RuntimeError("соединение закрыто")
        packet, nonce = protocol.pack(key, {
            "t": "cmd", "cmd": cmd, "args": args,
            "challenge": self.challenge, "keepalive": True})
        self.conn.sendall(packet + b"\n")
        data = protocol.read_line(self.conn)
        msg = protocol.unpack(key, data) if data else None
        if (not msg or msg.get("reply_to") != nonce
                or msg.get("r") != ROLE_STUDENT):
            raise RuntimeError("нет ответа или неверная подпись")
        self.challenge = msg.get("next_challenge")
        if not self.challenge:
            self.close()            # ученик без keepalive
        if not msg.get("ok"):
            raise RuntimeError(str(msg.get("data")))
        return msg.get("data")


def send_command(ip, cmd, timeout=12, **args):
    with CommandSession(ip) as session:
        return session.send(cmd, timeout=timeout, **args)


def send_many(ips, cmd, **args):
    """Параллельные команды; результат каждого ПК, включая ошибки."""
    def one(ip):
        try:
            return ip, True, send_command(ip, cmd, **args)
        except Exception as error:
            return ip, False, str(error)

    ips = list(ips)
    if not ips:
        return []
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(ips))) as pool:
        return list(pool.map(one, ips))
