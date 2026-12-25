"""Создание всех страниц на настоящем tkinter без изменения настроек Windows."""
import itertools
import sys
import time
import traceback
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import ui, state, widgets, screens, dashboard, maintenance
from src.common import infopages, disks, devices, security, network, lockscreen, screenshot
from src.admin import classroom, peers, remote, health, files_view, console_view, screens_view
from src.admin import diagnostics_view, updates
from src.common import diagnostics
from src.common.config import APP_VERSION


class Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = str(value)

    def events(self, limit=100):
        return [(time.time(), 'Тестовая запись')]

    def activity(self, *args):
        return [(time.time(), 'program', 'Тест', 'Тестовое окно')]


ui.testing = True
diagnostics._persist_enabled = False
errors = []
state.S = Settings()
state.root = ui.Root()
# Как в программе: крестик не закрывает главное окно посреди проверки
state.root.protocol('WM_DELETE_WINDOW', lambda: None)
state.root.report_callback_exception = lambda *exc: errors.append(''.join(traceback.format_exception(*exc)))


def drain():
    end = time.monotonic() + 0.04
    while time.monotonic() < end:
        state.root.update()
    if errors:
        raise AssertionError('\n'.join(errors))


def check(name, callback):
    callback()
    drain()
    for top in state.root.winfo_children():
        if isinstance(top, ui.Toplevel):
            top.destroy()
    print('OK:', name)


try:
    with mock.patch.object(network, 'run_async'), \
         mock.patch.object(network, 'Monitor'), \
         mock.patch.object(network, 'class_key', return_value=bytes(range(32))), \
         mock.patch.object(disks, 'present_drives', return_value={}), \
         mock.patch.object(security, 'has_recovery_code', return_value=True), \
         mock.patch.object(lockscreen, 'play_block_sound'):
        classroom.searched = True
        peers.computers = [('192.0.2.1', {'name': 'Тестовый ПК', 'version': APP_VERSION,
                                             'mode': 'test', 'guard': False, 'requests': [],
                                             'protocol': 1, 'secure': True, 'capabilities': [],
                                             'device_id': 'test-pc'})]
        for role in ('admin', 'student'):
            state.ROLE = role
            for function in (screens.show_setup, screens.show_login, screens.show_recovery,
                             dashboard.show_dashboard, dashboard.show_reaction,
                             dashboard.show_restrictions, dashboard.show_mode,
                             disks.show_disks, maintenance.show_service,
                             infopages.show_log, infopages.show_activity, infopages.show_help):
                check(role + ':' + function.__name__, function)
        state.ROLE = 'admin'
        remote.targets = peers.computers[:]
        remote.baseline = dict(remote.DEFAULTS)
        remote.draft = remote.Draft(remote.baseline)
        remote.info = {}
        for tab in remote.TABS:
            remote.tab = tab
            check('remote:' + tab, remote.show_editor)
        check('health', health.show_health)
        diagnostics.register('192.0.2.1', {'name': 'Test', 'secure': True, 'device_id': 'test-pc'})
        diagnostics.record('network', 'status', 0.012, '192.0.2.1')
        check('diagnostics', diagnostics_view.show_page)
        progress = updates.UpdateProgress('test.exe', APP_VERSION, peers.computers, False)
        progress.update('192.0.2.1', 'confirmed', 100, 'Test complete')
        progress.finish([('192.0.2.1', 'confirmed', 'Test complete')])
        drain()
        assert not progress.retry_ips
        progress.close()
        print('OK: update progress')
        check('files', lambda: files_view.Files(peers.computers))
        check('console', lambda: console_view.Console(peers.computers))
        with mock.patch.object(screens_view.screen_stream, 'Client'):
            def grid_modes():
                grid = screens_view.Grid()
                for key, _, _ in screens_view.MODES:
                    if key:
                        grid.set_mode(key)
                grid.select_all()
                assert grid.selection == {'test-pc'}
                grid.close()
            check('screen grid', grid_modes)
        for control in (False, True):
            with mock.patch.object(screens_view.screen_stream, 'Client') as client:
                client.return_value.take.return_value = None
                view = screens_view.View('192.0.2.1', 'Тест', control)
            rgb = bytes([80]) * 320 * 180 * 3
            view.client.take.side_effect = itertools.chain(
                [{'seq': 1, 'w': 320, 'h': 180, 'sw': 320, 'sh': 180,
                  'sx': 0, 'sy': 0, 'strips': [(0, 180, rgb)]}], itertools.repeat(None))
            drain()
            assert view.image is not None
            view.close()
            print('OK: single screen/control:', control)
        check('change password', screens.change_password_dialog)
        check('recovery code', lambda: screens.show_recovery_code('TEST-1234'))
        for locked in (False, True):
            lockscreen.teacher_lock = locked
            check('blocker:' + str(locked), lockscreen.show_blocker)
            lockscreen.blocker = None
        from src.admin import terminal_view
        with mock.patch.object(terminal_view.threading, 'Thread'):
            term = terminal_view.Terminal('192.0.2.1', 'Тест')
        term.incoming.put(('ready', ''))
        term.incoming.put(('out', 'C:\\>'))
        drain()
        term.text.insert('end-1c', 'dir')
        assert term.typed() == 'dir'
        term.incoming.put(('out', 'вывод\r\n'))
        drain()
        assert term.typed() == 'dir', 'вывод не должен попадать в набираемую строку'
        assert 'вывод' in term.text.get('1.0', 'end')
        term.close()
        print('OK: terminal window')

finally:
    state.root.destroy()
