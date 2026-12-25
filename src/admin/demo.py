"""Демонстрация экрана администратора на ПК учеников.

Экран снимается один раз, изменившиеся полосы сжимаются один раз и
уходят всем ученикам по их каналам. ПК, который не успевает, пропускает
кадры и потом получает целый кадр - остальных он не задерживает.
"""
import struct
import threading
import time
import zlib

from src.common import screen_stream, screenshot

COMMAND = "demo_stream"
FPS = 15
IN_FLIGHT = 2
MAX_SIZE = (1920, 1080)

_lock = threading.Lock()
_session = None


class _Target:
    def __init__(self, ip, name, channel, size):
        self.ip, self.name, self.channel, self.size = ip, name, channel, size
        self.seq = self.acked = 0
        self.need_full = True
        self.alive = True
        threading.Thread(target=self._read, daemon=True,
                         name="demo-in").start()

    def _read(self):
        try:
            while self.alive:
                kind, body = self.channel.receive()
                if kind == screen_stream.ACK:
                    self.acked = max(self.acked, struct.unpack("!I", body)[0])
        except (OSError, ValueError, ConnectionError, struct.error):
            pass
        self.alive = False

    def send(self, payload):
        try:
            self.channel.send(payload)
        except (OSError, ValueError):
            self.alive = False

    def close(self):
        self.alive = False
        try:
            self.channel.conn.close()
        except OSError:
            pass


class _Session:
    def __init__(self, chosen):
        self.chosen = chosen            # [(ip, info)]
        self.targets = []
        self.failed = []                # [(имя, причина)]
        self.alive = True
        self.connecting = True
        threading.Thread(target=self._run, daemon=True,
                         name="demo").start()

    def _connect(self, ip, info):
        try:
            channel, data = screen_stream.open_channel(ip, COMMAND, {},
                                                       b"demo")
            size = (int(data.get("sw", 1920)), int(data.get("sh", 1080)))
            target = _Target(ip, info.get("name", ip), channel, size)
            with _lock:
                if self.alive:
                    self.targets.append(target)
                    return
            target.close()
        except Exception as error:
            self.failed.append((info.get("name", ip),
                                screen_stream._error_text(error)))

    def _run(self):
        threads = [threading.Thread(target=self._connect, args=item,
                                    daemon=True) for item in self.chosen]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.connecting = False
        grabber = screenshot.Grabber()
        last, last_ping = None, time.monotonic()
        try:
            while self.alive:
                started = time.monotonic()
                with _lock:
                    targets = [t for t in self.targets if t.alive]
                if not targets:
                    time.sleep(0.2)
                    continue
                # Кадр под самый маленький экран среди учеников
                w = min([MAX_SIZE[0]] + [t.size[0] for t in targets])
                h = min([MAX_SIZE[1]] + [t.size[1] for t in targets])
                bgr, fw, fh, sw, sh, sx, sy = grabber.grab(w, h)
                same_size = last is not None and len(last) == len(bgr)
                regions = (screen_stream._changed(last, bgr, fw, fh)
                           if same_size else [[0, fh]])
                if sum(end - y for y, end in regions) > fh // 2:
                    regions = [[0, fh]]
                full_body = delta_body = None
                for target in targets:
                    if target.seq - target.acked >= IN_FLIGHT:
                        target.need_full = True     # не успевает - догонит
                        continue
                    if target.need_full or not same_size:
                        if full_body is None:
                            full_body = _strips(bgr, fw, [[0, fh]])
                        body, count = full_body
                    elif regions:
                        if delta_body is None:
                            delta_body = _strips(bgr, fw, regions)
                        body, count = delta_body
                    else:
                        continue
                    target.seq += 1
                    target.need_full = False
                    target.send(screen_stream.FRAME + screen_stream._FRAME.pack(
                        target.seq, fw, fh, sw, sh, sx, sy, count) + body)
                last = bgr
                now = time.monotonic()
                if now - last_ping > screen_stream.PING_SEC:
                    last_ping = now
                    for target in targets:
                        target.send(screen_stream.PING)
                pause = 1 / FPS - (now - started)
                if pause > 0:
                    time.sleep(pause)
        finally:
            grabber.close()

    def stop(self):
        self.alive = False
        with _lock:
            targets, self.targets = self.targets, []
        for target in targets:
            target.close()

    def count(self):
        with _lock:
            return sum(1 for t in self.targets if t.alive)


def _strips(bgr, w, regions):
    row, parts = w * 3, []
    for y, end in regions:
        data = zlib.compress(bgr[y * row:end * row], 1)
        parts += [screen_stream._STRIP.pack(y, end - y, len(data)), data]
    return b"".join(parts), len(regions)


def start(chosen):
    """chosen - [(ip, info)]. Прежняя демонстрация останавливается."""
    global _session
    stop()
    _session = _Session(list(chosen))


def stop():
    global _session
    if _session is not None:
        _session.stop()
        _session = None


def running():
    return _session is not None and _session.alive


def status():
    """Текст для окна экранов или пустая строка."""
    if not running():
        return ""
    if _session.connecting:
        return "Демонстрация: подключение..."
    text = f"Идёт демонстрация на {_session.count()} ПК"
    if _session.failed:
        text += f", не удалось: {len(_session.failed)}"
    return text
