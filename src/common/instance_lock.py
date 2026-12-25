"""Метка "программа уже запущена", которую ученик не может занять заранее.

Обычный именованный мьютекс создаст любой процесс, и программа решила бы, что
она уже работает. Поэтому мьютекс лежит в закрытом пространстве имён Windows:
создать его может только процесс с правами администратора, а увидеть - любой.
"""
import ctypes
import os
from ctypes import wintypes

from src.common.config import APP_NAME, ERROR_ALREADY_EXISTS
from src.common.winapi import K32

NAMESPACE = APP_NAME
ADMINISTRATORS = "S-1-5-32-544"
# Администраторы и SYSTEM - полный доступ, остальные - только увидеть
NAMESPACE_ACCESS = "D:(A;;GA;;;BA)(A;;GA;;;SY)(A;;GRGX;;;WD)"
MUTEX_ACCESS = "D:(A;;GA;;;BA)(A;;GA;;;SY)(A;;0x100000;;;WD)"
SYNCHRONIZE = 0x00100000

_namespace = None           # хэндлы должны жить до конца процесса
_mutex = None

if K32 is not None:
    ADVAPI32 = ctypes.WinDLL("advapi32", use_last_error=True)

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD),
                    ("lpSecurityDescriptor", wintypes.LPVOID),
                    ("bInheritHandle", wintypes.BOOL)]

    _SA = ctypes.POINTER(SECURITY_ATTRIBUTES)
    for _dll, _name, _result, _args in (
            (ADVAPI32, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
             wintypes.BOOL, [wintypes.LPCWSTR, wintypes.DWORD,
                             ctypes.POINTER(wintypes.LPVOID),
                             wintypes.LPVOID]),
            (ADVAPI32, "ConvertStringSidToSidW", wintypes.BOOL,
             [wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID)]),
            (K32, "LocalFree", wintypes.LPVOID, [wintypes.LPVOID]),
            (K32, "CreateBoundaryDescriptorW", wintypes.HANDLE,
             [wintypes.LPCWSTR, wintypes.DWORD]),
            (K32, "AddSIDToBoundaryDescriptor", wintypes.BOOL,
             [ctypes.POINTER(wintypes.HANDLE), wintypes.LPVOID]),
            (K32, "DeleteBoundaryDescriptor", None, [wintypes.HANDLE]),
            (K32, "CreatePrivateNamespaceW", wintypes.HANDLE,
             [_SA, wintypes.LPVOID, wintypes.LPCWSTR]),
            (K32, "OpenPrivateNamespaceW", wintypes.HANDLE,
             [wintypes.LPVOID, wintypes.LPCWSTR]),
            (K32, "ProcessIdToSessionId", wintypes.BOOL,
             [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]),
            (K32, "CreateMutexW", wintypes.HANDLE,
             [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]),
            (K32, "OpenMutexW", wintypes.HANDLE,
             [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR])):
        _function = getattr(_dll, _name)
        _function.restype, _function.argtypes = _result, _args


def _check(result):
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result


def _mutex_name():
    """У каждого вошедшего пользователя Windows - своя копия программы."""
    session = wintypes.DWORD()
    _check(K32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)))
    return f"{NAMESPACE}\\session_{session.value}"


def _with_access(access, create):
    """create(атрибуты безопасности) с правами из строки SDDL."""
    descriptor = wintypes.LPVOID()
    _check(ADVAPI32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        access, 1, ctypes.byref(descriptor), None))
    try:
        attributes = SECURITY_ATTRIBUTES(
            ctypes.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
        return create(ctypes.byref(attributes))
    finally:
        error = ctypes.get_last_error()
        K32.LocalFree(descriptor)
        ctypes.set_last_error(error)


def _open_namespace(create):
    """True - пространство имён доступно."""
    global _namespace
    if _namespace:
        return True
    boundary = wintypes.HANDLE(_check(
        K32.CreateBoundaryDescriptorW(NAMESPACE, 0)))
    sid = wintypes.LPVOID()
    try:
        _check(ADVAPI32.ConvertStringSidToSidW(ADMINISTRATORS,
                                               ctypes.byref(sid)))
        _check(K32.AddSIDToBoundaryDescriptor(ctypes.byref(boundary), sid))
        _namespace = K32.OpenPrivateNamespaceW(boundary, NAMESPACE)
        if not _namespace and create:
            _namespace = _with_access(
                NAMESPACE_ACCESS, lambda attributes:
                K32.CreatePrivateNamespaceW(attributes, boundary, NAMESPACE))
            if not _namespace:      # другая копия успела создать первой
                _namespace = _check(
                    K32.OpenPrivateNamespaceW(boundary, NAMESPACE))
    finally:
        K32.LocalFree(sid)
        K32.DeleteBoundaryDescriptor(boundary)
    return bool(_namespace)


def is_held():
    """Метку держит другая копия. Работает и без прав администратора."""
    if not _open_namespace(create=False):
        return False
    handle = K32.OpenMutexW(SYNCHRONIZE, False, _mutex_name())
    if handle:
        K32.CloseHandle(handle)
    return bool(handle)


def acquire():
    """False - программа уже запущена. Нужны права администратора."""
    global _mutex
    if _mutex:
        return True
    _open_namespace(create=True)
    handle = _check(_with_access(MUTEX_ACCESS, lambda attributes:
                                 K32.CreateMutexW(attributes, False,
                                                  _mutex_name())))
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        K32.CloseHandle(handle)
        return False
    _mutex = handle
    return True


def release():
    global _mutex
    if _mutex:
        K32.CloseHandle(_mutex)
        _mutex = None
