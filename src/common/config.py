"""Константы: оформление, пути, режимы, коды Windows."""

import os
import sys
from pathlib import Path

APP_NAME = "PCROOMGUARD"
APP_VERSION = "3.4.0"
PROTOCOL_VERSION = 1
DEVELOPER = "Гайнутдинов С. Ю."

# В exe файлы лежат в sys._MEIPASS
_BASE = (getattr(sys, "_MEIPASS", None)
         or Path(__file__).resolve().parents[2] / "resources" / "assets")
ICON_PATH = Path(_BASE) / "icon.ico"
ICON_OFF_PATH = Path(_BASE) / "icon_off.ico"     # трей: защита выключена

# 32-битная программа получает Program Files (x86)
_PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
INSTALL_DIR = Path(_PROGRAM_FILES) / APP_NAME

ROLE_ADMIN, ROLE_STUDENT = "admin", "student"
ROLE_NAMES = {ROLE_ADMIN: "администратор", ROLE_STUDENT: "ученик"}
EXE_NAMES = {ROLE_ADMIN: APP_NAME + "_Admin.exe",
             ROLE_STUDENT: APP_NAME + "_Student.exe"}

# Оформление: тёмная тема, зелёный акцент = "защищено"
BG = "#0f1216"               # фон окна и содержимого
SIDEBAR = "#151a21"          # боковое меню
CARD = "#1b2129"             # карточки
CARD_HOVER = "#232b36"       # наведение, вторичные кнопки
BORDER = "#2b3440"
INPUT_BG = "#0b0e12"
TEXT = "#e8ecf1"
MUTED = "#9da8b7"
ACCENT = "#2fbf8f"
ACCENT_HOVER = "#45d6a4"
ACCENT_DIM = "#16352c"       # фон выбранного / включённого
ON_ACCENT = "#06120e"        # текст на зелёной кнопке
DANGER = "#ef5b5b"
DANGER_DIM = "#3a1d20"
WARN = "#f2b440"
WARN_DIM = "#3a2f17"
LOCK_BG = "#000000"          # фон экрана блокировки
FONT = "Segoe UI"

DATA_DIR = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / APP_NAME
DB_PATH = DATA_DIR / "config.sqlite3"
ROLE_TITLES = {"admin": "Администратор",
               "student": "Защита ПК (ученик)"}
LOG_PATH = DATA_DIR / "error.log"
LOG_MAX = 256 * 1024
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

MODE_NAMES = {
    "test": "Тестовый режим",
    "protection": "Режим защиты",
}
NAME_TO_MODE = {v: k for k, v in MODE_NAMES.items()}

# Что делать с недоверенным устройством
REACTIONS = {
    "screen": "Экран блокировки",
    "eject": "Извлечь накопитель",
    "policy": "Запретить все съёмные диски",
}

PBKDF2_ITER = 150_000        # для новых паролей (быстрее на старых ПК)
LEGACY_ITER = 300_000        # значение, которое использовала версия 0.6

TICK_MS = 250
SAFETY_SCAN_SEC = 30         # страховочная проверка устройств и политики
RESCAN_DELAYS = (0.5, 2.0)   # буква диска появляется не сразу после события
IDLE_LOCK_SEC = 300          # панель администратора закрывается при простое

MAX_FAILS = 5                # неверных паролей подряд до паузы
FAIL_LOCK_SEC = 30

AUTOSTART_FLAG = "--autostart"
AUTOSTART_FORMAT = "3"       # меняется при изменении способа автозагрузки
DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_CDROM = 2, 3, 5
ERROR_ACCESS_DENIED = 5
ERROR_NOT_READY = 21
ERROR_ALREADY_EXISTS = 183

SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:").upper()
# Внутренние диски: всегда разрешены, не извлекаются
PROTECTED_LETTERS = {"C:", "D:", SYSTEM_DRIVE}

IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
FILE_DEVICE_CD_ROM = 2
# Внешние шины: 1394, USB, SD, MMC
EXTERNAL_BUSES = {4, 7, 12, 13}

# Removable Disks: запрет чтения, записи и запуска
POLICY_PATH = (r"SOFTWARE\Policies\Microsoft\Windows\RemovableStorageDevices"
               r"\{53f5630d-b6bf-11d0-94f2-00a0c91efb8b}")
POLICY_VALUES = ("Deny_Read", "Deny_Write", "Deny_Execute")

# Ограничение -> [(раздел, параметр, значение)], HKLM и HKCU
_POLICIES = r"Software\Microsoft\Windows\CurrentVersion\Policies"
_EXPLORER = _POLICIES + r"\Explorer"
_SYSTEM = _POLICIES + r"\System"
_NETWORK = r"Software\Policies\Microsoft\Windows\Network Connections"
# Оснастка "Редактор объектов групповой политики" для MMC
_MMC = r"Software\Policies\Microsoft\MMC"
_GPEDIT_SNAPIN = _MMC + r"\{8FC0B734-A0E1-11D1-A7D3-0000F87571E3}"
_DEVMGR_SNAPIN = _MMC + r"\{74246bfc-4c96-11d0-abef-0020af6b0b7a}"
_COMPMGMT_SNAPIN = _MMC + r"\{58221C67-EA27-11CF-ADCF-00AA00A80033}"
EXPLORER_POLICIES = _EXPLORER
# Эти ставятся правами на папки, см. policy.py
DESKTOP_RESTRICTIONS = ("restrict_desktop", "restrict_desktop_delete")
# Запрет очистки корзины - тоже правами, на папки корзин
RECYCLE_RESTRICTION = "restrict_recycle"
RESTRICTIONS = {
    "restrict_taskmgr": [(_SYSTEM, "DisableTaskMgr", 1)],
    # закрывает и "Параметры" Windows 8/10
    "restrict_control_panel": [(_EXPLORER, "NoControlPanel", 1)],
    # 1 - запрещены и командная строка, и .bat/.cmd файлы
    "restrict_cmd": [(r"Software\Policies\Microsoft\Windows\System",
                      "DisableCMD", 1)],
    # Свои записи - PCROOMGUARD_*, чужие не трогаем
    "restrict_powershell": [
        (_EXPLORER, "DisallowRun", 1),
        (_EXPLORER + r"\DisallowRun", "PCROOMGUARD_1", "powershell.exe"),
        (_EXPLORER + r"\DisallowRun", "PCROOMGUARD_2", "powershell_ise.exe"),
    ],
    "restrict_regedit": [(_SYSTEM, "DisableRegistryTools", 1)],
    "restrict_gpedit": [(_GPEDIT_SNAPIN, "Restrict_Run", 1)],
    # NC_EnableAdminProhibits - запрет и для администраторов
    "restrict_network": [
        (_EXPLORER, "NoNetworkConnections", 1),
        (_NETWORK, "NC_EnableAdminProhibits", 1),
        (_NETWORK, "NC_LanProperties", 0),
        (_NETWORK, "NC_LanChangeProperties", 0),
        (_NETWORK, "NC_AllowAdvancedTCPIPConfig", 0),
        (_NETWORK, "NC_AddRemoveComponents", 0),
    ],
    # 255 - автозапуск выключен для дисков всех типов
    "restrict_autorun": [(_EXPLORER, "NoDriveTypeAutoRun", 255)],
    "restrict_theme": [(_EXPLORER, "NoThemesTab", 1)],
    "restrict_wallpaper": [(_POLICIES + r"\ActiveDesktop",
                            "NoChangingWallPaper", 1)],
    "restrict_run": [(_EXPLORER, "NoRun", 1)],
    "restrict_msi": [(r"Software\Policies\Microsoft\Windows\Installer",
                      "DisableMSI", 1)],
    "restrict_devmgr": [(_DEVMGR_SNAPIN, "Restrict_Run", 1),
                        (_COMPMGMT_SNAPIN, "Restrict_Run", 1)],
    "restrict_desktop": [],
    "restrict_desktop_delete": [],
    "restrict_desktop_hide": [(_EXPLORER, "NoDesktop", 1)],
    "restrict_recycle": [],
    "restrict_desktop_layout": [(_EXPLORER, "NoSaveSettings", 1)],
}

# Скрытие дисков: настройка (буквы) -> параметр Explorer
DRIVE_POLICIES = {"hidden_drives": "NoDrives",
                  "blocked_drives": "NoViewOnDrive"}

# Переносится при экспорте настроек
CLASS_KEY_SETTING = "class_key"
# Закрытый ключ - у администратора, открытый - у учеников
UPDATE_PRIVATE = "update_private"
UPDATE_PUBLIC = "update_public"
# Запрет программ через SRP
SAFER_PATH = r"SOFTWARE\Policies\Microsoft\Windows\Safer\CodeIdentifiers"
BLOCKED_PROGRAMS = "blocked_programs"       # настройка: "a.exe,b.exe"
# (название, пояснение, файлы)
PROGRAM_PRESETS = [
    ("Завершение программ", "taskkill и tskill: так закрывают и эту "
     "программу.", ["taskkill.exe", "tskill.exe"]),
    ("Изменение реестра", "reg - правка реестра из командной строки.",
     ["reg.exe"]),
    ("Службы", "sc - остановка и настройка служб Windows.", ["sc.exe"]),
    ("Пользователи и общие папки", "net - учётные записи, пароли, службы.",
     ["net.exe", "net1.exe"]),
    ("Выключение компьютера", "shutdown - выключение и перезагрузка из "
     "командной строки.", ["shutdown.exe"]),
    ("Управление системой", "wmic - в том числе завершение программ.",
     ["wmic.exe"]),
    ("Захват чужих файлов", "takeown - присвоить себе права на файлы.",
     ["takeown.exe"]),
    ("Работа с дисками", "diskpart и format - разметка, очистка и "
     "форматирование.", ["diskpart.exe", "format.com"]),
    ("Загрузка Windows", "bcdedit - настройки загрузки.", ["bcdedit.exe"]),
    ("Скрипты", "wscript, cscript и mshta - файлы .vbs, .js, .hta.",
     ["wscript.exe", "cscript.exe", "mshta.exe"]),
    ("PowerShell везде", "Надёжнее запрета PowerShell выше: действует и "
     "при запуске из командной строки.",
     ["powershell.exe", "powershell_ise.exe"]),
]
# Нужны самой программе или Windows
PROTECTED_PROGRAMS = {"icacls.exe", "netsh.exe", "schtasks.exe",
                      "explorer.exe", "pcroomguard.exe", "python.exe",
                      "pythonw.exe", "winlogon.exe", "csrss.exe",
                      "svchost.exe", "services.exe", "lsass.exe"}

EXPORT_KEYS = (["mode", "usb_guard_enabled", "reaction", "allowed_drives",
                "autorun_enabled", "block_sound", CLASS_KEY_SETTING,
                BLOCKED_PROGRAMS, "sites_filter", "blocked_sites",
                "site_block_text", "allowed_sites", "site_category_texts", "site_requests", "site_redirect_url",
                "site_redirect_sec", "site_attempt_limit", "site_schedule",
                "site_page_title", "site_page_color",
                "remote_console"]
               + list(RESTRICTIONS)
               + list(DRIVE_POLICIES))
DRIVE_SCREEN = "Доверенные накопители"
# Ключи накопителей: HW:, VOL:, DEV:, NOID-

# KIND_NET - USB-модем телефона или сетевой USB-адаптер
KIND_DISK, KIND_CD, KIND_PHONE, KIND_NET = "disk", "cd", "phone", "net"
# Экраны, доступные только после ввода пароля
REACTION_SCREEN = "Реакция на устройство"
RESTRICT_SCREEN = "Ограничения Windows"
MODE_SCREEN = "Режим работы"
OVERVIEW_SCREEN = "Панель управления"
DISKS_SCREEN = "Видимость дисков"
LOG_SCREEN = "Журнал событий"
SERVICE_SCREEN = "Обслуживание"
CLASS_SCREEN = "Класс"
REMOTE_SCREEN = "Настройка компьютеров"
SITES_SCREEN = "Сайты"
HEALTH_SCREEN = "Состояние ПК"
DIAGNOSTICS_SCREEN = "Диагностика"
HELP_SCREEN = "Справка"
PRIVATE_SCREENS = {OVERVIEW_SCREEN, REACTION_SCREEN, DRIVE_SCREEN,
                   RESTRICT_SCREEN, MODE_SCREEN, DISKS_SCREEN, LOG_SCREEN,
                   SERVICE_SCREEN, HELP_SCREEN, CLASS_SCREEN,
                   REMOTE_SCREEN, SITES_SCREEN, HEALTH_SCREEN,
                   DIAGNOSTICS_SCREEN}

LOG_LIMIT = 2000            # сколько последних событий хранить
ACTIVITY_LIMIT = 50000      # записей журнала действий
ACTIVITY_KINDS = {"session": "Сеансы", "program": "Программы",
                  "window": "Окна", "site": "Сайты"}

# Сеть класса: поиск компьютеров (UDP), команды (TCP) и срочные события
# (UDP). Порты менять нельзя: по ним обновляются ученики прошлых версий.
NET_UDP_PORT = 47820
NET_TCP_PORT = 47821
NET_ALERT_PORT = 47822
