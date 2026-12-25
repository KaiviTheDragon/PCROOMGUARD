"""Резервная копия ключей, версия в exe, журналы, список изменений."""

import base64
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "resources" / "packaging"))

from src.admin import backup, exe_info, remote, settings_diff, updates
from src.common import records
from src.common.config import APP_VERSION, BLOCKED_PROGRAMS

VALUES = {"class_key": "ab" * 32}
PASSWORD = "пароль123"
# Сохранено программой 3.3.0
OLD_BACKUP = (
    '{"pcroomguard_backup": 1, "salt": "G23mVCnyswZ2i6OrLVlkyA==", "dat'
    'a": "Sp60hqQ6QKu5DqqJHe9E/cCTG3yG1eIznwC1rP21ne6CrmxaJRrVEHu1CYpAR'
    'hm7otbNhjQfbsVMPOYgnJIBE3k1VP3RI961sQtBbw3hmPLT", "tag": "srfrn4ly'
    'zr+gfuIH+rIhFyxaQs3iPqvYoTGOBlMSlWM="}')


class BackupTests(unittest.TestCase):
    def test_round_trip(self):
        text = backup.pack(VALUES, PASSWORD)
        self.assertEqual(json.loads(text)["pcroomguard_backup"], 2)
        self.assertNotIn(VALUES["class_key"], text)
        self.assertEqual(backup.unpack(text, PASSWORD), VALUES)
        self.assertNotEqual(text, backup.pack(VALUES, PASSWORD))

    def test_old_backup_still_opens(self):
        self.assertEqual(backup.unpack(OLD_BACKUP, PASSWORD), VALUES)
        self.assertIsNone(backup.unpack(OLD_BACKUP, "другой"))

    def test_wrong_password_and_damage(self):
        text = backup.pack(VALUES, PASSWORD)
        self.assertIsNone(backup.unpack(text, "другой"))
        for name in ("salt", "nonce", "data", "tag"):
            box = json.loads(text)
            raw = bytearray(base64.b64decode(box[name]))
            raw[0] ^= 1
            box[name] = base64.b64encode(raw).decode()
            self.assertIsNone(backup.unpack(json.dumps(box), PASSWORD), name)
        for bad in ("", "[]", "{}", "1", '{"pcroomguard_backup": 9}',
                    text.replace(": 2,", ": 3,")):
            self.assertIsNone(backup.unpack(bad, PASSWORD), bad[:30])


class ExeInfoTests(unittest.TestCase):
    def stamped(self, folder, name):
        """Копия настоящего exe с нашими сведениями о версии."""
        import version_info
        from PyInstaller.utils.win32 import versioninfo
        import PyInstaller
        source = next(Path(PyInstaller.__file__).parent.glob(
            "bootloader/Windows-*/runw.exe"))
        path = Path(folder) / (name + ".exe")
        path.write_bytes(source.read_bytes())
        versioninfo.write_version_info_to_executable(
            str(path), version_info.build(name))
        return str(path)

    def test_version_and_role(self):
        with tempfile.TemporaryDirectory() as folder:
            student = self.stamped(folder, "PCROOMGUARD_Student")
            admin = self.stamped(folder, "PCROOMGUARD_Admin")
            self.assertEqual(exe_info.read(student), (APP_VERSION, "student"))
            self.assertEqual(updates.version_of(student), APP_VERSION)
            with mock.patch.object(updates.messagebox, "showerror") as error:
                self.assertIsNone(updates.version_of(admin))
            error.assert_called_once()

    def test_foreign_and_old_files(self):
        self.assertIsNone(exe_info.read(sys.executable))
        self.assertIsNone(exe_info.read(__file__))
        with mock.patch.object(updates.simpledialog, "askstring",
                               return_value=" 3.3.0 "):
            self.assertEqual(updates.ask_version("C:/PCROOMGUARD_Student.exe"),
                             "3.3.0")


class RecordsTests(unittest.TestCase):
    def setUp(self):
        self.now = time.mktime((2026, 12, 25, 12, 0, 0, 0, 0, -1))
        self.rows = [
            (self.now, "site", "Иванов",
             "Попытка открыть запрещённый сайт: video.example"),
            (self.now - 60, "site", "Иванов", "Разрешён доступ: a.example"),
            [self.now - 86400, "program", "Петров",
             "Открыта программа: paint.exe"]]

    def test_select(self):
        def count(**options):
            return len(records.select(self.rows, **options))
        self.assertEqual(count(), 3)
        self.assertEqual(count(kind="site"), 2)
        self.assertEqual(count(kind=records.DENIED_SITE), 1)
        self.assertEqual(count(query="VIDEO иванов"), 1)
        self.assertEqual(count(query="paint иванов"), 0)
        self.assertEqual(count(day="2026-12-24"), 1)

    def test_days(self):
        self.assertEqual(records.days(self.rows), ["2026-12-25", "2026-12-24"])
        self.assertEqual(records.day_title("2026-12-25", self.now),
                         "Сегодня, 25.12.2026")
        self.assertEqual(records.day_title("2026-12-24", self.now),
                         "Вчера, 24.12.2026")

    def test_event_kinds(self):
        for text, kind in (
                ("Подключено недоверенное устройство: E:", "alert"),
                ("Слишком много неверных попыток, пауза 60 сек.", "alert"),
                ("Разрешено навсегда: E:", "device"),
                ("Режим: Режим защиты.", "settings"),
                ("Защита включена.", "settings"),
                ("Команда на ПК класса (3): dir", "class"),
                ("Программа запущена.", "")):
            self.assertEqual(records.event_kind(text), kind, text)


class SettingsDiffTests(unittest.TestCase):
    def test_one_computer(self):
        def text(key, old, new):
            return settings_diff.describe(key, old, new, many=False)
        self.assertEqual(text("sites_filter", "0", "1"),
                         "выключено → включено")
        self.assertEqual(text("hidden_drives", "", "CD"), "нет → C:, D:")
        self.assertEqual(text("blocked_sites", "a.ru\nb.ru", "b.ru\nc.ru"),
                         "добавлено: c.ru; убрано: a.ru")
        self.assertEqual(text(BLOCKED_PROGRAMS, "", "a.exe"),
                         "добавлено: a.exe")
        self.assertEqual(text("site_schedule", "", "08:00-15:00"),
                         'пусто → "08:00-15:00"')

    def test_several_computers_replace_the_list(self):
        self.assertEqual(settings_diff.describe(
            "blocked_sites", "a.ru", "a.ru\nb.ru", many=True),
            "станет одинаковым, записей: 2")

    def test_change_lines_follow_draft(self):
        calls = []
        with mock.patch.multiple(remote, targets=[("192.0.2.1", {})],
                                 baseline=dict(remote.DEFAULTS),
                                 draft=remote.Draft(remote.DEFAULTS)):
            remote.draft.on_change = lambda: calls.append(1)
            remote.draft["sites_filter"] = "1"
            self.assertEqual(remote.change_lines(),
                             [("Фильтр сайтов", "выключено → включено")])
            remote.draft["sites_filter"] = "0"
            self.assertEqual(remote.change_lines(), [])
        self.assertEqual(len(calls), 2)

    def test_every_setting_has_a_title(self):
        for key in remote.DEFAULTS:
            self.assertTrue(remote.title_of(key)
                            or key in settings_diff.TITLES, key)


if __name__ == "__main__":
    unittest.main()
