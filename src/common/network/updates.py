"""Передача обновления: приём у ученика и отправка у администратора.

Порядок обмена общий для всех версий, начиная с 3.1:
запрос update -> READY -> зашифрованные блоки -> ответ. Ученику до 3.1 файл
идёт открыто (legacy). Подпись файла проверяется всегда.
"""

import hashlib
import os
import socket
import threading
import time

from src.common import transport_crypto
from src.common.config import NET_TCP_PORT, ROLE_STUDENT
from src.common.network import protocol, tasks

MAX_UPDATE = 64 * 1024 * 1024
CONNECT_SEC = 5
CONNECT_TRIES = 3
CONNECT_PAUSE_SEC = 2

update_handlers = {}        # check и install (agent.py)
_update_lock = threading.Lock()
_install_pending = threading.Event()


def receive(conn, msg, rest):
    if not _update_lock.acquire(blocking=False):
        return False, "обновление уже выполняется"
    try:
        if _install_pending.is_set():
            return False, "предыдущее обновление ещё устанавливается"
        return _receive_locked(conn, msg, rest)
    finally:
        _update_lock.release()


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _receive_locked(conn, msg, rest):
    try:
        version = str(msg["version"])
        sha256 = str(msg["sha256"]).lower()
        size = int(msg["size"])
        signature = str(msg["signature"])
    except (KeyError, ValueError, TypeError):
        return False, "неполный запрос"
    if not 0 < size <= MAX_UPDATE or "check" not in update_handlers:
        return False, "неверный размер файла"
    new_path, problem = update_handlers["check"](version, sha256, signature)
    if problem:
        return False, problem
    if not msg.get("_secure") or rest:
        return False, "нужна защищённая передача обновления"
    conn.settimeout(30)
    installed = False
    try:
        conn.sendall(b"READY\n")
        if _receive_file(conn, msg["nonce"], new_path, size) != sha256:
            return False, "файл пришёл с ошибкой"
        result, installed = _install(new_path, version)
        return result
    except (OSError, ValueError) as error:
        return False, f"передача обновления прервана: {error}"
    finally:
        if not installed:
            _remove(new_path)


def _receive_file(conn, transfer, path, size):
    """Принять файл блоками. Возвращает его SHA-256."""
    digest, received, index = hashlib.sha256(), 0, 0
    with open(path, "wb") as f:
        while received < size:
            chunk = transport_crypto.receive_block(
                conn, protocol.class_key(), transfer, index)
            if len(chunk) > size - received:
                raise ValueError("неверный размер блока")
            f.write(chunk)
            digest.update(chunk)
            received += len(chunk)
            index += 1
    return digest.hexdigest()


def _install(new_path, version):
    """((удалось, ответ), занят ли файл установкой)."""
    began, finished = threading.Event(), threading.Event()

    def install():
        began.set()
        try:
            return update_handlers["install"](new_path, version)
        finally:
            _remove(new_path)
            finished.set()
            _install_pending.clear()

    _install_pending.set()
    result = tasks.call_in_main(install, "update")
    if not began.is_set():
        _install_pending.clear()
    return result, result[0] or (began.is_set() and not finished.is_set())


class TransferCancelled(RuntimeError):
    pass


class UpdateUnconfirmed(RuntimeError):
    pass


def _connect(ip, port, check_cancel):
    """До отправки запроса повторять соединение безопасно."""
    for attempt in range(CONNECT_TRIES):
        check_cancel()
        try:
            return socket.create_connection((ip, port), timeout=CONNECT_SEC)
        except OSError:
            if attempt == CONNECT_TRIES - 1:
                raise
            time.sleep(CONNECT_PAUSE_SEC)


def send_update(ip, path, version, sha256, signature, key=None,
                port=NET_TCP_PORT, legacy=False, progress=None, cancel=None):
    """Отправить обновление на ученический ПК."""
    key = key or protocol.class_key()
    if key is None:
        raise RuntimeError("ключ класса не задан")
    size = os.path.getsize(path)
    if not 0 < size <= MAX_UPDATE:
        raise ValueError("недопустимый размер обновления")

    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise TransferCancelled("передача отменена")

    def notify(stage, percent=0, message=""):
        if progress:
            progress(stage, percent, message)

    notify("connecting", 0, "Соединение")
    with _connect(ip, port, check_cancel) as conn:
        conn.settimeout(15)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        challenge = (protocol.read_line(conn) or b"").decode("ascii", "replace")
        check_cancel()
        packet, nonce = protocol.pack(key, {
            "t": "update", "version": version, "sha256": sha256,
            "size": size, "signature": signature,
            "challenge": challenge}, legacy=legacy)
        conn.sendall(packet + b"\n")
        notify("checking", 0, "Проверка подписи и версии")
        line = protocol.read_line(conn)
        if line == b"READY":
            conn.settimeout(5)
            _send_file(conn, key, path, size, nonce, legacy, check_cancel,
                       notify)
            conn.settimeout(15)
            notify("installing", 100, "Проверка файла и установка")
            line = _read_confirmation(conn)
    msg = (protocol.unpack(key, line, any_version=True, allow_legacy=legacy)
           if line else None)
    if (not msg or msg.get("reply_to") != nonce
            or msg.get("r") != ROLE_STUDENT):
        raise RuntimeError("нет ответа или неверная подпись")
    if not msg.get("ok"):
        raise RuntimeError(str(msg.get("data")))
    return msg.get("data")


def _send_file(conn, key, path, size, nonce, legacy, check_cancel, notify):
    sent = index = 0
    with open(path, "rb") as f:
        while sent < size:
            check_cancel()
            chunk = f.read(min(transport_crypto.MAX_BLOCK, size - sent))
            if not chunk:
                raise OSError("файл изменился во время передачи")
            if legacy:
                conn.sendall(chunk)
            else:
                transport_crypto.send_block(conn, key, chunk, nonce, index)
            sent += len(chunk)
            index += 1
            notify("sending", int(sent * 100 / size), "Передача файла")


def _read_confirmation(conn):
    try:
        line = protocol.read_line(conn)
    except OSError as error:
        raise UpdateUnconfirmed(
            "файл отправлен; ответ об установке не получен") from error
    if not line:
        raise UpdateUnconfirmed(
            "файл отправлен; соединение закрыто до подтверждения")
    return line
