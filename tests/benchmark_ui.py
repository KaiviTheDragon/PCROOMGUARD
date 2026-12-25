"""Локальное измерение переключения страниц без доступа к рабочей БД."""
import cProfile
import pstats
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import ui, state, infopages, dashboard, maintenance, network, security
from src.admin import classroom, peers
from src.common.config import APP_VERSION


class Settings:
    def get(self, key, default=None):
        return default

    def events(self, limit=200):
        return [(time.time()-i, ('Event %d: ' % i) + 'Changed computer settings. '*4)
                for i in range(limit)]

    def activity(self, limit=3000):
        return [(time.time()-i, 'program', 'User', 'Window %d' % i) for i in range(limit)]

    def set(self, key, value):
        pass


def drain():
    end = time.monotonic() + 0.04
    while time.monotonic() < end:
        state.root.update()


if __name__ == '__main__':
    ui.testing = True
    state.root, state.S, state.ROLE = ui.Root(), Settings(), 'admin'
    try:
        profile = cProfile.Profile()
        profile.enable()
        start = time.perf_counter()
        infopages.show_log()
        built = time.perf_counter()
        drain()
        ended = time.perf_counter()
        profile.disable()
        print('Journal create: %.3f s; layout/dispatch: %.3f s' % (built-start, ended-built))
        pstats.Stats(profile).strip_dirs().sort_stats('cumtime').print_stats(16)
        classroom.searched = True
        peers.computers = [('192.0.2.%d' % i, {'name': 'PC-%d' % i,
                                'version': APP_VERSION, 'mode': 'test'}) for i in range(1, 14)]
        with mock.patch.object(network, 'run_async'), \
             mock.patch.object(network, 'Monitor'), \
             mock.patch.object(network, 'class_key', return_value=bytes(range(32))), \
             mock.patch.object(security, 'has_recovery_code', return_value=True):
            for name, action in [('Class (13 PCs)', classroom.show_class),
                                 ('Journal (200 rows)', infopages.show_log),
                                 ('Activity (3000 rows)', infopages.show_activity),
                                 ('Restrictions', dashboard.show_restrictions),
                                 ('Service', maintenance.show_service),
                                 ('Help', infopages.show_help)]:
                start = time.perf_counter()
                action()
                built = time.perf_counter()
                drain()
                print('%s: build %.3f s, layout %.3f s' % (name, built-start, time.perf_counter()-built))
    finally:
        state.root.destroy()
