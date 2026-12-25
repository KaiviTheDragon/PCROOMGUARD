"""Подпись обновлений: RSA-2048, PKCS#1 v1.5, SHA-256."""

import hashlib
import hmac
import json
import math
import secrets

KEY_BITS = 2048
PUBLIC_EXPONENT = 65537
# Начало DigestInfo для SHA-256 (RFC 8017, раздел 9.2)
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def _small_primes(limit=2000):
    sieve = bytearray([1]) * limit
    sieve[0:2] = b"\x00\x00"
    for i in range(2, int(limit ** 0.5) + 1):
        if sieve[i]:
            sieve[i * i::i] = bytearray(len(sieve[i * i::i]))
    return [i for i in range(limit) if sieve[i]]


SMALL_PRIMES = _small_primes()


def _is_probable_prime(n, rounds=40):
    """Тест Миллера - Рабина."""
    if n < 2:
        return False
    for p in SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _random_prime(bits):
    while True:
        candidate = (secrets.randbits(bits) | (3 << (bits - 2)) | 1)
        if _is_probable_prime(candidate):
            return candidate


def generate_keys():
    """На старом ПК может занять до минуты."""
    while True:
        p = _random_prime(KEY_BITS // 2)
        q = _random_prime(KEY_BITS // 2)
        phi = (p - 1) * (q - 1)
        if p == q or math.gcd(PUBLIC_EXPONENT, phi) != 1:
            continue
        n = p * q
        if n.bit_length() == KEY_BITS:
            return {"n": n, "e": PUBLIC_EXPONENT,
                    "d": pow(PUBLIC_EXPONENT, -1, phi), "p": p, "q": q}


def public_part(key):
    return {"n": key["n"], "e": key["e"]}


def key_to_text(key):
    return json.dumps({k: format(v, "x") for k, v in key.items()})


def key_from_text(text):
    try:
        return {k: int(v, 16) for k, v in json.loads(text).items()}
    except (ValueError, TypeError, AttributeError):
        return None


def _encode(message, length):
    digest = SHA256_PREFIX + hashlib.sha256(message).digest()
    padding = b"\xff" * (length - len(digest) - 3)
    return b"\x00\x01" + padding + b"\x00" + digest


def sign(private, message):
    """Подпись (hex)."""
    n, d, p, q = private["n"], private["d"], private["p"], private["q"]
    length = (n.bit_length() + 7) // 8
    m = int.from_bytes(_encode(message, length), "big")
    m1 = pow(m, d % (p - 1), p)
    m2 = pow(m, d % (q - 1), q)
    h = (pow(q, -1, p) * (m1 - m2)) % p
    return (m2 + h * q).to_bytes(length, "big").hex()


def verify(public, message, signature):
    try:
        n, e = public["n"], public["e"]
        s = int(signature, 16)
    except (KeyError, TypeError, ValueError):
        return False
    if not 0 < s < n:
        return False
    length = (n.bit_length() + 7) // 8
    decoded = pow(s, e, n).to_bytes(length, "big")
    return hmac.compare_digest(decoded, _encode(message, length))


def update_message(version, sha256):
    """Подписываются версия и хэш вместе."""
    return f"PCROOMGUARD-UPDATE|{version}|{sha256}".encode("utf-8")
