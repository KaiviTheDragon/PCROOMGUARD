"""Автозагрузка: задача планировщика или запись в реестре."""

import sys
import subprocess
from xml.sax.saxutils import escape as xml_escape
from pathlib import Path

try:
    import winreg
except ImportError:
    winreg = None

from src.common import logs
from src.common import security
from src.common import state
from src.common.config import APP_NAME, AUTOSTART_FLAG, AUTOSTART_FORMAT, DATA_DIR, RUN_KEY



def _launch_args():
    if getattr(sys, "frozen", False):
        return [sys.executable]
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")      # без консольного окна
    entry = Path(sys.argv[0]).resolve()     # main_admin.py / main_student.py
    return [str(pyw if pyw.exists() else exe), str(entry)]


def _schtasks(*args):
    return subprocess.run(["schtasks"] + list(args), capture_output=True,
                          creationflags=0x08000000)   # без окна консоли


# Без лимита 72 часа и запрета от батареи
TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled></LogonTrigger>
    <TimeTrigger>
      <StartBoundary>2020-01-01T00:00:00</StartBoundary>
      <Repetition><Interval>PT5M</Interval></Repetition>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <GroupId>S-1-5-32-545</GroupId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowHardTerminate>false</AllowHardTerminate>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def task_name():
    """Имя задачи планировщика и записи автозагрузки."""
    return APP_NAME


def _remove_run_key():
    if winreg is None:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, task_name())
    except FileNotFoundError:
        pass


def enable_autostart(exe=None):
    """exe - какой файл запускать, по умолчанию текущий."""
    if winreg is None:
        raise RuntimeError("Автозагрузка доступна только в Windows.")
    args = ([str(exe)] if exe else _launch_args()) + [AUTOSTART_FLAG]
    command = subprocess.list2cmdline(args)

    if security.IS_ADMIN:
        xml_path = DATA_DIR / "task.xml"
        xml = TASK_XML.format(
            command=xml_escape(args[0]),
            arguments=xml_escape(subprocess.list2cmdline(args[1:])))
        xml_path.write_text(xml, encoding="utf-16")
        try:
            result = _schtasks("/Create", "/TN", task_name(),
                               "/XML", str(xml_path), "/F")
        finally:
            xml_path.unlink()
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode("oem", "replace").strip())
        _remove_run_key()
    else:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, task_name(), 0, winreg.REG_SZ,
                              command)


def disable_autostart():
    if security.IS_ADMIN:
        _schtasks("/Delete", "/TN", task_name(), "/F")
    _remove_run_key()


def task_points_here():
    """Задача запускает именно эту программу."""
    result = _schtasks("/Query", "/TN", task_name(), "/XML")
    if result.returncode != 0:
        return False
    text = result.stdout.decode("utf-16", "replace") \
        if result.stdout[:2] in (b"\xff\xfe", b"\xfe\xff") \
        else result.stdout.decode("oem", "replace")
    return _launch_args()[0].lower() in text.lower()


def refresh_autostart():
    """Пересоздать задачу старой версии или чужую."""
    if not security.IS_ADMIN or state.S.get("autorun_enabled", "0") != "1":
        return
    if state.S.get("autorun_format") == AUTOSTART_FORMAT:
        try:
            if task_points_here():
                return
        except Exception:
            return
    try:
        enable_autostart()
        state.S.set("autorun_format", AUTOSTART_FORMAT)
    except Exception:
        logs.log_error("autostart")
