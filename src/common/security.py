"""Пароль, права администратора, единственный экземпляр."""

import os
import sys
import hashlib
import secrets
import time
import hmac
import subprocess
import ctypes
from ctypes import wintypes

from src.common import autostart
from src.common import instance_lock
from src.common import journal
from src.common import logs
from src.common import state
from src.common.config import APP_NAME, ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS, FAIL_LOCK_SEC, LEGACY_ITER, MAX_FAILS, PBKDF2_ITER
from src.common.winapi import K32, SHELL32


fail_count = 0
fail_until = 0.0            # до этого момента пароль не проверяется
_instance_mutex = None    # хэндл должен жить до конца процесса


def already_running():
    """Для запуска без прав: не показывать лишнее окно UAC."""
    if K32 is None:
        return False
    try:
        return instance_lock.is_held()
    except OSError:
        logs.log_error("single instance")
        return False


def acquire_single_instance():
    """False, если программа уже запущена. Не удалось проверить - True:
    лучше вторая копия, чем компьютер без защиты."""
    if K32 is None:
        return True
    if not IS_ADMIN:
        return _acquire_unprotected()
    try:
        return instance_lock.acquire()
    except OSError:
        logs.log_error("single instance")
        return True


def _acquire_unprotected():
    """Без прав администратора защищённую метку не создать."""
    global _instance_mutex
    K32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL,
                                 wintypes.LPCWSTR]
    K32.CreateMutexW.restype = wintypes.HANDLE
    handle = K32.CreateMutexW(None, False,
                              f"{APP_NAME}_single_instance")
    error = ctypes.get_last_error()
    if not handle:
        return error != ERROR_ACCESS_DENIED
    _instance_mutex = handle
    return error != ERROR_ALREADY_EXISTS


def release_single_instance():
    global _instance_mutex
    if K32 is not None:
        instance_lock.release()
    if _instance_mutex:
        K32.CloseHandle(_instance_mutex)
        _instance_mutex = None


START_TOKEN = "PCROOMGUARD_START_TOKEN"
_started_event = None       # хэндл должен жить до конца процесса


def start_copy(exe):
    """Возвращает (процесс, метка)."""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("_MEI", "_PYI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    token = secrets.token_hex(8)
    env[START_TOKEN] = token
    return subprocess.Popen([str(exe)], close_fds=True, env=env), token


def _event_name(token):
    return f"{APP_NAME}_started_{token}"


def signal_started():
    global _started_event
    token = os.environ.pop(START_TOKEN, "")
    if not token or K32 is None:
        return
    K32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL,
                                 wintypes.BOOL, wintypes.LPCWSTR]
    K32.CreateEventW.restype = wintypes.HANDLE
    _started_event = K32.CreateEventW(None, True, True, _event_name(token))


def copy_started(token):
    if K32 is None:
        return True
    K32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL,
                               wintypes.LPCWSTR]
    K32.OpenEventW.restype = wintypes.HANDLE
    handle = K32.OpenEventW(0x00100000, False, _event_name(token))
    if not handle:
        return False
    K32.CloseHandle(handle)
    return True


def is_initialized():
    return state.S.get("initialized", "0") == "1"


def hash_password(password, salt=None, iterations=PBKDF2_ITER):
    if salt is None:
        salt = secrets.token_bytes(32)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return salt.hex(), digest.hex()


def save_password(password):
    salt, digest = hash_password(password)
    state.S.set_many(dict(password_salt=salt, password_hash=digest, password_iter=PBKDF2_ITER))


def lockout_left():
    return max(0, int(fail_until - time.monotonic() + 0.999))


def _password_params():
    """(соль, хеш, итерации) или None."""
    salt_hex = state.S.get("password_salt")
    stored = state.S.get("password_hash")
    if not salt_hex or not stored:
        return None
    try:
        return (bytes.fromhex(salt_hex), stored,
                int(state.S.get("password_iter", LEGACY_ITER)))
    except ValueError:
        return None


def _accept(password, calc, stored, iterations):
    global fail_count
    if not hmac.compare_digest(calc, stored):
        register_failure("Неверный пароль")
        return False
    fail_count = 0
    if iterations != PBKDF2_ITER:       # пароль от версии 0.6 - пересчитаем
        save_password(password)
    return True


def verify_password(password):
    """Пауза после MAX_FAILS ошибок подряд."""
    params = None if lockout_left() else _password_params()
    if params is None:
        return False
    salt, stored, iterations = params
    _, calc = hash_password(password, salt, iterations)
    return _accept(password, calc, stored, iterations)


_checking = False


def check_password(password, callback):
    """Как verify_password, но хеш считается в фоне: окно не замирает.
    callback(ok) - в главном потоке. Повторный вызов во время проверки
    игнорируется."""
    global _checking
    from src.common import network
    if _checking:
        return
    params = None if lockout_left() else _password_params()
    if params is None:
        callback(False)
        return
    salt, stored, iterations = params
    _checking = True

    def done(result):
        global _checking
        _checking = False
        ok, calc = result
        callback(bool(ok) and _accept(password, calc, stored, iterations))
    network.run_async(lambda: hash_password(password, salt, iterations)[1],
                      done)


def register_failure(what):
    global fail_count, fail_until
    fail_count += 1
    journal.add(what + ".")
    if fail_count >= MAX_FAILS:
        fail_count = 0
        fail_until = time.monotonic() + FAIL_LOCK_SEC
        journal.add(f"Слишком много неверных попыток, пауза "
                    f"{FAIL_LOCK_SEC} сек.")


# Без похожих символов (0/O, 1/I/L)
RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def normalize_code(code):
    return "".join(c for c in code.upper() if c in RECOVERY_ALPHABET)


def new_recovery_code():
    """Новый код вида XXXX-XXXX-XXXX-XXXX."""
    raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(16))
    salt, digest = hash_password(raw)
    state.S.set_many(dict(recovery_salt=salt, recovery_hash=digest))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def has_recovery_code():
    return bool(state.S.get("recovery_hash"))


def verify_recovery_code(code):
    global fail_count
    if lockout_left():
        return False
    salt_hex = state.S.get("recovery_salt")
    stored = state.S.get("recovery_hash")
    if not salt_hex or not stored:
        return False
    _, calc = hash_password(normalize_code(code), bytes.fromhex(salt_hex))
    if not hmac.compare_digest(calc, stored):
        register_failure("Неверный код восстановления")
        return False
    fail_count = 0
    return True


def password_error(code=False):
    left = lockout_left()
    if left:
        return f"Слишком много попыток. Подождите {left} сек."
    return "Неверный код." if code else "Неверный пароль."


def is_admin():
    try:
        return SHELL32 is not None and bool(SHELL32.IsUserAnAdmin())
    except Exception:
        return False


IS_ADMIN = is_admin()


def relaunch_as_admin():
    if SHELL32 is None:
        return False
    # pythonw.exe - без лишнего окна консоли
    exe, *args = autostart._launch_args()
    args += sys.argv[1:]
    SHELL32.ShellExecuteW.argtypes = [
        ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    SHELL32.ShellExecuteW.restype = ctypes.c_void_p
    result = SHELL32.ShellExecuteW(None, "runas", exe,
                                   subprocess.list2cmdline(args), None, 1)
    return (result or 0) > 32
