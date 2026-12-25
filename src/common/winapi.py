
import os

K32 = USER32 = SHELL32 = None
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    USER32 = ctypes.WinDLL("user32")
    SHELL32 = ctypes.WinDLL("shell32")

    K32.GetLogicalDrives.restype = wintypes.DWORD
    K32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    K32.GetDriveTypeW.restype = wintypes.UINT
    K32.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD,
    ]
    K32.GetVolumeInformationW.restype = wintypes.BOOL
    USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    USER32.GetAsyncKeyState.restype = ctypes.c_short

    K32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    K32.CreateFileW.restype = wintypes.HANDLE
    K32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID]
    K32.DeviceIoControl.restype = wintypes.BOOL
    K32.CloseHandle.argtypes = [wintypes.HANDLE]
    SHELL32.IsUserAnAdmin.restype = wintypes.BOOL
    INVALID_HANDLE = ctypes.c_void_p(-1).value
