"""AES-256-GCM: аутентифицированные пакеты и блоки файлов.

Ключ класса уже содержит 256 случайных бит. HKDF разделяет ключи пакетов
и файлов; 96-битные случайные nonce создаются независимо на каждом ПК.
"""
import base64
import json
import os
import struct
from functools import lru_cache

from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import HKDF

AAD = b'PCROOMGUARD transport v1'
MAX_BLOCK = 256 * 1024


@lru_cache(maxsize=8)
def _key(secret, purpose):
    if len(secret) != 32:
        raise ValueError('invalid class key')
    return HKDF(secret, 32, b'PCROOMGUARD', SHA256, context=purpose)


def seal(secret, data, purpose=b'packet', context=b''):
    nonce = os.urandom(12)
    cipher = AES.new(_key(secret, purpose), AES.MODE_GCM, nonce=nonce)
    cipher.update(AAD + context)
    encrypted, tag = cipher.encrypt_and_digest(data)
    return nonce + encrypted + tag


def open_sealed(secret, data, purpose=b'packet', context=b''):
    if len(data) < 28:
        raise ValueError('truncated encrypted record')
    cipher = AES.new(_key(secret, purpose), AES.MODE_GCM, nonce=data[:12])
    cipher.update(AAD + context)
    return cipher.decrypt_and_verify(data[12:-16], data[-16:])


def pack(secret, obj):
    body = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return json.dumps({'e': 1, 'c': base64.b64encode(seal(secret, body)).decode('ascii')},
                      separators=(',', ':')).encode('ascii')


def unpack(secret, envelope):
    if envelope.get('e') != 1:
        raise ValueError('unsupported encryption version')
    data = base64.b64decode(envelope['c'], validate=True)
    return json.loads(open_sealed(secret, data).decode('utf-8'))


def send_block(conn, secret, data, transfer, index):
    if not data or len(data) > MAX_BLOCK:
        raise ValueError('invalid block size')
    context = transfer.encode('ascii') + struct.pack('!Q', index)
    record = seal(secret, data, b'file', context)
    conn.sendall(struct.pack('!I', len(record)) + record)


def _read_exact(conn, size):
    result = bytearray()
    while len(result) < size:
        chunk = conn.recv(size-len(result))
        if not chunk:
            raise ConnectionError('соединение разорвано при передаче файла')
        result.extend(chunk)
    return bytes(result)


def receive_block(conn, secret, transfer, index):
    size = struct.unpack('!I', _read_exact(conn, 4))[0]
    if not 28 < size <= MAX_BLOCK+28:
        raise ValueError('invalid encrypted block length')
    context = transfer.encode('ascii') + struct.pack('!Q', index)
    return open_sealed(secret, _read_exact(conn, size), b'file', context)
