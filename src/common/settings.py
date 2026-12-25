"""Настройки (SQLite)."""

import os
import sqlite3
import subprocess
import threading
import time
import uuid

from src.common import logs
from src.common import security
from src.common import state
from src.common.config import ACTIVITY_LIMIT, DATA_DIR, LOG_LIMIT


class Settings:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.owner = threading.current_thread()     # SQLite - только этот поток
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS settings "
            "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS events "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "text TEXT NOT NULL)"
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS activity "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "kind TEXT NOT NULL, user TEXT NOT NULL, text TEXT NOT NULL)"
        )
        self.db.commit()
        self.activity_added = 0
        self.cache = dict(self.db.execute("SELECT key, value FROM settings"))
        self.closed = False
        if not self.get('device_id'):
            self.set('device_id', uuid.uuid4().hex)

    def close(self):
        """После закрытия запись игнорируется."""
        if not self.closed:
            self.closed = True
            self.db.close()

    def get(self, key, default=None):
        return self.cache.get(key, default)

    def set(self, key, value):
        return self.set_many({key: value})

    def _elsewhere(self, write, *args):
        """Запись из фонового потока: SQLite её не примет. Выполняем в
        главном потоке; True - запись отложена."""
        if threading.current_thread() is self.owner:
            return False
        from src.common import network
        network.run_in_main_async(lambda: write(*args))
        return True

    def set_many(self, values, delete=()):
        """Одна транзакция; кэш изменяется только после успешного commit.
        Из фонового потока кэш меняется сразу, запись на диск - в главном."""
        if self.closed:
            return False
        if threading.current_thread() is not self.owner:
            values = {key: str(value) for key, value in values.items()}
            self.cache.update(values)
            for key in delete:
                if key not in values:
                    self.cache.pop(key, None)
            self._elsewhere(self._save, values, list(delete), True)
            return True
        return self._save(values, delete)

    def _save(self, values, delete=(), force=False):
        """force - отложенная запись из фонового потока: кэш уже обновлён,
        сравнивать с ним нельзя."""
        if self.closed:
            return False
        supplied = set(values)
        values = {key: str(value) for key, value in values.items()
                  if force or self.cache.get(key) != str(value)}
        removed = [key for key in delete
                   if (force or key in self.cache) and key not in supplied]
        if not values and not removed:
            return True
        with self.db:
            self.db.executemany('INSERT OR REPLACE INTO settings (key,value) VALUES (?,?)', values.items())
            self.db.executemany('DELETE FROM settings WHERE key=?', [(key,) for key in removed])
        self.cache.update(values)
        for key in removed:
            self.cache.pop(key, None)
        return True

    def delete(self, *keys):
        return self.set_many({}, delete=keys)

    def clear(self):
        # Сброс настроек не превращает этот компьютер в новое устройство.
        return self.set_many({}, delete=[key for key in self.cache if key != 'device_id'])

    def add_event(self, text):
        if self.closed or self._elsewhere(self.add_event, text):
            return
        self.db.execute("INSERT INTO events (ts, text) VALUES (?, ?)",
                        (time.time(), text))
        # Храним только последние LOG_LIMIT событий
        self.db.execute("DELETE FROM events WHERE id <= "
                        "(SELECT MAX(id) FROM events) - ?", (LOG_LIMIT,))
        self.db.commit()

    def events(self, limit=300):
        return list(self.db.execute(
            "SELECT ts, text FROM events ORDER BY id DESC LIMIT ?", (limit,)))

    def clear_events(self):
        self.db.execute("DELETE FROM events")
        self.db.commit()

    def add_activity(self, kind, user, text):
        if self._elsewhere(self.add_activity, kind, user, text):
            return
        if self.closed:
            return
        self.db.execute("INSERT INTO activity (ts, kind, user, text) "
                        "VALUES (?, ?, ?, ?)", (time.time(), kind, user, text))
        self.activity_added += 1
        if self.activity_added % 200 == 0:
            self.db.execute("DELETE FROM activity WHERE id <= "
                            "(SELECT MAX(id) FROM activity) - ?",
                            (ACTIVITY_LIMIT,))
        self.db.commit()

    def activity(self, limit=500, kinds=None):
        """[(время, вид, пользователь, текст)], новые сверху."""
        if kinds:
            marks = ",".join("?" * len(kinds))
            return list(self.db.execute(
                "SELECT ts, kind, user, text FROM activity WHERE kind IN "
                f"({marks}) ORDER BY id DESC LIMIT ?", (*kinds, limit)))
        return list(self.db.execute(
            "SELECT ts, kind, user, text FROM activity ORDER BY id DESC "
            "LIMIT ?", (limit,)))


def migrate_settings():
    """Переводит настройки версий до 0.8 на режим + реакцию."""
    if state.S.get("mode") == "admin":        # бывший режим = защита выключена
        state.S.set("mode", "protection")
        state.S.set("usb_guard_enabled", "0")
    if state.S.get("reaction") is None and security.is_initialized():
        if state.S.get("strict_policy") == "1":
            state.S.set("reaction", "policy")
        elif state.S.get("auto_eject") == "1":
            state.S.set("reaction", "eject")
        else:
            state.S.set("reaction", "screen")
    state.S.delete("strict_policy", "auto_eject", "block_screen",
                   "auto_repair", "protection_enabled", "settings_enabled")


def protect_data_dir():
    """Папка настроек только для администраторов и SYSTEM."""
    if (not security.IS_ADMIN or os.name != "nt"
            or state.S.get("acl_set") == "1"):
        return

    def icacls(*args):
        return subprocess.run(["icacls"] + list(args), capture_output=True,
                              creationflags=0x08000000)

    # Только на папку: файлы получат права по наследованию
    result = icacls(str(DATA_DIR), "/inheritance:r", "/grant:r",
                    "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F")
    if result.returncode == 0:
        result = icacls(str(DATA_DIR / "*"), "/reset", "/Q")
    if result.returncode == 0:
        state.S.set("acl_set", "1")
    else:
        logs.log_error("icacls: " + result.stderr.decode("oem", "replace"))
