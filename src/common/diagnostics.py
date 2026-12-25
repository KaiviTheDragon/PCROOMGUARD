"""Ограниченные по размеру метрики; содержимое команд и ключи не записываются."""
import json
import platform
import queue
import threading
import time
from collections import deque

from src.common.config import APP_VERSION, PROTOCOL_VERSION, DATA_DIR

_lock = threading.Lock()
_events = deque(maxlen=200)
_peers = {}
_disk = queue.Queue(maxsize=100)
_writer_started = False
_persist_enabled = True


def _writer():
    while True:
        event = _disk.get()
        try:
            path = DATA_DIR / 'performance.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 1024*1024:
                path.unlink()
            with path.open('a', encoding='utf-8') as out:
                out.write(json.dumps(event, ensure_ascii=False) + '\n')
        except OSError:
            pass


def record(kind, operation, seconds=0, peer=None, error=None):
    global _writer_started
    event = dict(time=time.time(), kind=kind, operation=str(operation),
                 ms=round(seconds*1000, 2), peer=peer, error=str(error)[:400] if error else '')
    with _lock:
        _events.append(event)
        if peer:
            item = _peers.setdefault(peer, {'ip': peer})
            item.update(last_time=event['time'], operation=operation, ms=event['ms'],
                        error=event['error'])
            if not error:
                item['last_success'] = event['time']
            if operation == 'status' and not error:
                item['response_ms'] = event['ms']
            if len(_peers) > 512:
                del _peers[next(iter(_peers))]
        persist = _persist_enabled and (bool(error) or (kind == 'ui' and seconds >= 0.05))
        if persist and not _writer_started:
            _writer_started = True
            threading.Thread(target=_writer, daemon=True, name='performance-log').start()
    if persist:
        try:
            _disk.put_nowait(event)
        except queue.Full:
            pass


def register(ip, info):
    with _lock:
        item = _peers.setdefault(ip, {'ip': ip})
        for name in ('name', 'device_id', 'version', 'protocol', 'secure'):
            if name in info:
                item[name] = info[name]
        if len(_peers) > 512:
            del _peers[next(iter(_peers))]


def screen(ip, fps, size):
    with _lock:
        _peers.setdefault(ip, {'ip': ip}).update(fps=round(fps, 1), screen_size=list(size))
        if len(_peers) > 512:
            del _peers[next(iter(_peers))]


def snapshot():
    with _lock:
        return dict(app_version=APP_VERSION, protocol=PROTOCOL_VERSION,
                    python=platform.python_version(), windows=platform.platform(),
                    peers=[dict(value) for value in _peers.values()],
                    events=list(_events))
