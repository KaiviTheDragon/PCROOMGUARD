"""Сообщения сети класса: ключ, шифрование, защита от повтора.

Формат не меняется с версии 3.1. Ученики до 3.1 понимают только открытые
подписанные пакеты (legacy) - они нужны для поиска и первого обновления.
"""

import hashlib
import hmac
import json
import secrets
import threading
import time

from src.common import state, transport_crypto
from src.common.config import (
    APP_VERSION, CLASS_KEY_SETTING, PROTOCOL_VERSION, ROLE_ADMIN,
)

SEEN_FOR = 600              # сек: сколько помнить номера сообщений
SEEN_CLEAN_SEC = 30
MAX_MESSAGE = 16 << 20      # включая base64 и шифрование

_seen = {}                  # одноразовые номера -> время, против повтора
_seen_lock = threading.Lock()
_seen_cleaned = 0.0


def class_key():
    """Общий ключ администратора и ученических ПК."""
    if state.S is None:
        return None
    value = state.S.get(CLASS_KEY_SETTING, "")
    if len(value) != 64:
        return None
    try:
        return bytes.fromhex(value)
    except ValueError:
        return None


def new_class_key():
    state.S.set(CLASS_KEY_SETTING, secrets.token_hex(32))


def from_admin(msg):
    """Команды принимаются только от администратора."""
    return msg.get("r") == ROLE_ADMIN and not msg.get("tid")


def pack(key, obj, legacy=False):
    """(пакет, его одноразовый номер)."""
    # Версия и роль защищены аутентифицированным шифрованием
    obj = dict(obj, ts=time.time(), nonce=secrets.token_hex(8),
               v=APP_VERSION, p=PROTOCOL_VERSION, r=state.ROLE)
    if not legacy:
        return transport_crypto.pack(key, obj), obj["nonce"]
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    mac = hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()
    packet = json.dumps({"b": body, "m": mac}, ensure_ascii=False)
    return packet.encode("utf-8"), obj["nonce"]


def _open(key, data, allow_legacy):
    """(сообщение, зашифровано ли) или (None, False)."""
    msg = json.loads(data.decode("utf-8"))
    if msg.get("e") == 1:
        return transport_crypto.unpack(key, msg), True
    if not allow_legacy:
        return None, False
    body = msg["b"]
    mac = hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, msg["m"]):
        return None, False
    return json.loads(body), False


def _first_time(nonce):
    global _seen_cleaned
    now = time.time()
    with _seen_lock:
        if now - _seen_cleaned >= SEEN_CLEAN_SEC:
            for old, seen_at in list(_seen.items()):
                if now - seen_at > SEEN_FOR:
                    del _seen[old]
            _seen_cleaned = now
        if nonce in _seen:
            return False
        _seen[nonce] = now
        return True


def unpack(key, data, any_version=False, allow_legacy=False):
    """Проверенное сообщение или None."""
    try:
        if not data or len(data) > MAX_MESSAGE:
            return None
        obj, encrypted = _open(key, data, allow_legacy)
        if obj is None:
            return None
        if not any_version and (not encrypted
                                or obj.get("p") != PROTOCOL_VERSION):
            return None
        obj["_secure"] = encrypted
        nonce = str(obj["nonce"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return obj if _first_time(nonce) else None


def read_head(conn):
    """(первая строка, остаток) или (None, b"")."""
    buf = bytearray()
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_MESSAGE:
            return None, b""
        if b"\n" in chunk:
            break
    line, _, rest = bytes(buf).partition(b"\n")
    return line or None, rest


def read_line(conn):
    return read_head(conn)[0]


def supports(info, command=None):
    """Может ли ученик с таким состоянием выполнить команду. Номер версии
    exe не важен, важны протокол и список команд."""
    if (info.get("protocol") != PROTOCOL_VERSION
            or info.get("secure") is not True):
        return False
    return command is None or command in info.get("capabilities", [])
