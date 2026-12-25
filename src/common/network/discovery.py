"""ПК администратора: поиск учеников в сети (UDP)."""

import socket
import threading
import time

from src.common import diagnostics, logs
from src.common.config import NET_UDP_PORT, ROLE_STUDENT
from src.common.network import protocol, tasks

INTERVAL_SEC = 3            # период постоянного поиска
LISTEN_SEC = 0.8            # сколько ждать ответов в одном поиске
EVERYONE = "255.255.255.255"
SUBNETS_FOR = 30            # сек: сетевые карты меняются редко

_subnets = (0.0, frozenset())


def subnets():
    """Начала адресов сетей этого ПК: {"192.168.1."}."""
    global _subnets
    checked, found = _subnets
    if found and time.monotonic() - checked < SUBNETS_FOR:
        return found
    addresses = set()
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            ip = item[4][0]
            if not ip.startswith("127."):
                addresses.add(ip.rsplit(".", 1)[0] + ".")
    except OSError:
        pass
    _subnets = (time.monotonic(), frozenset(addresses))
    return _subnets[1]


def is_local(ip):
    """Адрес из той же сети, что и этот ПК."""
    return ip.startswith(tuple(subnets()))


def _send_probe(sock, key, addresses):
    """Запрос всем адресам. Ученики до 3.1 понимают только открытый
    подписанный запрос. Возвращает номера запросов."""
    nonces = set()
    for legacy in (False, True):
        packet, nonce = protocol.pack(key, {"t": "discover"}, legacy=legacy)
        nonces.add(nonce)
        for address in addresses:
            try:
                sock.sendto(packet, (address, NET_UDP_PORT))
            except OSError:
                pass
    return nonces


def _read_reply(sock, key, nonces, found):
    data, (ip, _) = sock.recvfrom(65535)
    msg = protocol.unpack(key, data, any_version=True, allow_legacy=True)
    if (not msg or msg.get("t") != "here" or msg.get("r") != ROLE_STUDENT
            or msg.get("reply_to") not in nonces):
        return
    secure = bool(msg.get("_secure"))
    if ip in found and not secure:
        return
    info = dict(msg.get("status") or {})
    info.update(secure=secure, protocol=msg.get("p") if secure else None)
    found[ip] = info
    diagnostics.register(ip, info)


def discover(wait=0.6, addresses=()):
    """Все ответившие: [(ip, состояние)]. addresses - известные адреса;
    промолчавшим запрос повторяется в середине ожидания: UDP теряется."""
    key = protocol.class_key()
    if key is None:
        raise RuntimeError("ключ класса не задан")
    known, found = set(addresses), {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        everyone = {EVERYONE} | {net + "255" for net in subnets()}
        nonces = _send_probe(sock, key, everyone | known)
        started = time.monotonic()
        repeated = False
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= wait:
                break
            if not repeated and elapsed >= wait / 2:
                repeated = True
                silent = known - set(found)
                if silent:
                    nonces |= _send_probe(sock, key, silent)
            until = wait if repeated else wait / 2
            sock.settimeout(max(0.001, until - elapsed))
            try:
                _read_reply(sock, key, nonces, found)
            except OSError:         # тайм-аут или ICMP от выключенного ПК
                continue
    return sorted(found.items())


class Monitor:
    """Постоянный поиск в своём потоке, не зависит от занятости пула команд.
    callback((удалось, [(ip, состояние)] или ошибка)) - в главном потоке."""

    def __init__(self, callback):
        self.callback = callback
        self.addresses = ()         # известные адреса, задаёт главный поток
        self._wake = threading.Event()
        self._waiting = False       # прошлый результат ещё не обработан
        self._failing = False       # об ошибке уже записано в журнал
        threading.Thread(target=self._run, daemon=True,
                         name="network-monitor").start()

    def wake(self):
        """Искать сейчас, не дожидаясь срока."""
        self._wake.set()

    def _run(self):
        while True:
            self._wake.clear()
            if protocol.class_key() is not None:
                self._publish(self._search())
            self._wake.wait(INTERVAL_SEC)

    def _search(self):
        try:
            found = discover(LISTEN_SEC, self.addresses)
            self._failing = False
            return True, found
        except Exception as error:
            if not self._failing:
                self._failing = True
                logs.log_error("discover")
            return False, str(error)

    def _publish(self, result):
        # Окно занято - результаты не копятся, придёт следующий
        if not self._waiting:
            self._waiting = True
            tasks.ui_queue.put((self._deliver, result))

    def _deliver(self, result):
        self._waiting = False
        self.callback(result)
