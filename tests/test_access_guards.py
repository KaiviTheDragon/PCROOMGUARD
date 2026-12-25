"""Повторный запуск и экраны, закрытые паролем."""
import ctypes
import subprocess
import sys
from pathlib import Path
import unittest
from unittest import mock

from src.admin import classroom, diagnostics_view, health
from src.common import guard, instance_lock, security, state, widgets
from src.common.config import CLASS_SCREEN, PRIVATE_SCREENS, SITES_SCREEN

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "PCROOMGUARD_TEST"
OTHER_COPY = """
import sys
sys.path.insert(0, sys.argv[1])
from src.common import instance_lock
instance_lock.NAMESPACE = sys.argv[2]
print(instance_lock.is_held(), instance_lock.acquire())
"""


def other_copy():
    result = subprocess.run(
        [sys.executable, "-B", "-c", OTHER_COPY, str(ROOT), NAMESPACE],
        stdout=subprocess.PIPE, universal_newlines=True, timeout=30,
        check=True)
    return result.stdout.strip()


@unittest.skipUnless(security.IS_ADMIN, "нужны права администратора")
class InstanceLockTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("NAMESPACE", NAMESPACE), ("_namespace", None),
                            ("_mutex", None)):
            patch = mock.patch.object(instance_lock, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.close)

    def close(self):
        instance_lock.release()
        if instance_lock._namespace:
            instance_lock.K32.ClosePrivateNamespace(
                ctypes.c_void_p(instance_lock._namespace), 0)

    def test_second_copy_is_refused_until_release(self):
        self.assertTrue(security.acquire_single_instance())
        self.assertEqual(other_copy(), "True False")
        security.release_single_instance()
        self.assertEqual(other_copy(), "False True")
        self.assertTrue(security.acquire_single_instance())

    def test_plain_mutex_with_our_name_does_not_stop_program(self):
        name = f"{NAMESPACE}_single_instance"
        with mock.patch.object(security, "APP_NAME", NAMESPACE):
            handle = instance_lock.K32.CreateMutexW(None, False, name)
            self.addCleanup(instance_lock.K32.CloseHandle, handle)
            self.assertFalse(security.already_running())
            self.assertTrue(security.acquire_single_instance())

    def test_failed_check_does_not_leave_computer_unprotected(self):
        with mock.patch.object(instance_lock, "acquire",
                               side_effect=OSError("проверка")), \
             mock.patch.object(security.logs, "log_error") as log:
            self.assertTrue(security.acquire_single_instance())
        log.assert_called_once()


class LockedPanelTests(unittest.TestCase):
    def request(self, screen):
        """Запрос доступа, когда открыт экран screen."""
        root = mock.Mock()
        with mock.patch.object(state, "root", root), \
             mock.patch.object(widgets, "screen_name", screen), \
             mock.patch.object(classroom, "notify_on", return_value=True), \
             mock.patch.object(classroom, "show_class") as show, \
             mock.patch.object(classroom, "refresh_peer") as refresh:
            classroom.on_alert({"kind": "request", "name": "PC-01"})
        refresh.assert_called_once()        # окно с ответом появится
        return root.deiconify.called, show.called

    def test_request_does_not_open_locked_panel(self):
        self.assertEqual(self.request("Вход"), (False, False))

    def test_request_shows_class_in_unlocked_panel(self):
        self.assertEqual(self.request(SITES_SCREEN), (True, True))
        self.assertEqual(self.request(CLASS_SCREEN), (True, False))

    def test_every_admin_page_locks(self):
        for screen in (SITES_SCREEN, health.HEALTH_SCREEN,
                       diagnostics_view.SCREEN):
            self.assertIn(screen, PRIVATE_SCREENS)
            with mock.patch.object(widgets, "screen_name", screen), \
                 mock.patch.object(guard.screens, "show_login") as login:
                guard.lock_ui()
            login.assert_called_once_with(show=False)


if __name__ == "__main__":
    unittest.main()
