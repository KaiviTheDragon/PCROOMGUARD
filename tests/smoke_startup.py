"""Запуск обеих ролей в главном цикле tkinter с изолированными настройками."""
import sys
from pathlib import Path
from contextlib import ExitStack
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import app, ui, state, widgets


class Settings:
    def __init__(self, path):
        self.closed = False

    def get(self, name, default=None):
        return default

    def close(self):
        self.closed = True


original_loop = ui.Root.mainloop


def short_loop(root):
    root.after(80, root.destroy)
    original_loop(root)


ui.testing = True
with ExitStack() as stack:
    for owner, name in ((app.settings, 'migrate_settings'),
                        (app.settings, 'protect_data_dir'),
                        (app.autostart, 'refresh_autostart'),
                        (app.devices, 'init_drive_errors'),
                        (app.network, 'start'), (app.network, 'start_alerts'),
                        (app.activity, 'start'), (app.policy, 'sync_policy'),
                        (app.journal, 'add'), (app.tray, 'start_tray'),
                        (app.tray, 'remove_tray_icon'),
                        (app, 'disable_local_protection')):
        stack.enter_context(mock.patch.object(owner, name))
    stack.enter_context(mock.patch.object(app.security, 'IS_ADMIN', True))
    stack.enter_context(mock.patch.object(app.security, 'acquire_single_instance', return_value=True))
    stack.enter_context(mock.patch.object(app.security, 'already_running', return_value=False))
    stack.enter_context(mock.patch.object(app.security, 'is_initialized', return_value=True))
    stack.enter_context(mock.patch.object(app.settings, 'Settings', Settings))
    stack.enter_context(mock.patch.object(ui.Root, 'mainloop', short_loop))
    for role in ('admin', 'student'):
        widgets.main_frame = widgets._shown_frame = widgets._shell = None
        widgets._swap_job = widgets._content_job = widgets._window_size = None
        app.main(role)
        assert state.S.closed
        try:
            alive = state.root.winfo_exists()
        except ui.UIError:
            alive = False           # окно уничтожено вместе с Tcl
        assert not alive
        print('Startup/main loop/cleanup:', role, 'OK')
