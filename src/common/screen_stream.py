"""Трансляция экрана ученика: одно постоянное соединение на экран.

Ученик сам присылает кадры, как только экран изменился, - запросов на
каждый кадр нет. Приходят только изменившиеся полосы. Администратор
подтверждает показанные кадры; без подтверждения в пути не больше
IN_FLIGHT кадров, поэтому задержка не накапливается. Мышь и клавиатура
идут в обратную сторону сразу, без ожидания ответа.

Записи: 4 байта длины + AES-GCM (ключ класса). Номер записи входит в
проверяемые данные - подменить, повторить или переставить записи нельзя.
"""
import json
import queue
import socket
import struct
import threading
import time
import zlib

from src.common import journal, network, screenshot, transport_crypto
from src.common.network import protocol

COMMAND = "screen_stream"
STRIP = 16                  # высота полосы сравнения, строк
IN_FLIGHT = 2               # кадров без подтверждения
IDLE_SLEEP = 0.015          # экран не менялся - следующая проверка
IDLE_MAX = 0.1              # то же для редких кадров (миниатюры)
PING_SEC = 4                # тишина дольше - короткий сигнал "жив"
DEAD_SEC = 20               # ничего не приходит - соединение потеряно
MAX_RECORD = 16 << 20
MOVE_EVERY = 0.008          # движение мыши - не чаще 120 раз в секунду

HELLO, FRAME, PING, ACK, INPUT, SIZE = b"H", b"F", b"P", b"A", b"I", b"S"
_FRAME = struct.Struct("!IHHHHiiH")     # номер, w, h, sw, sh, sx, sy, полос
_STRIP = struct.Struct("!HHI")          # y, высота, длина данных


class _Channel:
    """Зашифрованные записи в обе стороны одного сокета."""

    def __init__(self, conn, key, nonce, outgoing, incoming, rest=b"",
                 purpose=b"screen"):
        self.conn, self.key, self.purpose = conn, key, purpose
        self.out_ctx = nonce.encode("ascii") + outgoing
        self.in_ctx = nonce.encode("ascii") + incoming
        self.sent = self.received = 0
        self.buffer = bytearray(rest)
        self.send_lock = threading.Lock()
        self.last_sent = time.monotonic()

    def send(self, payload):
        with self.send_lock:
            context = self.out_ctx + struct.pack("!Q", self.sent)
            record = transport_crypto.seal(self.key, payload, self.purpose,
                                           context)
            self.conn.sendall(struct.pack("!I", len(record)) + record)
            self.sent += 1
            self.last_sent = time.monotonic()

    def _read(self, size):
        while len(self.buffer) < size:
            chunk = self.conn.recv(max(65536, size - len(self.buffer)))
            if not chunk:
                raise ConnectionError("соединение закрыто")
            self.buffer.extend(chunk)
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def receive(self):
        size = struct.unpack("!I", self._read(4))[0]
        if not 28 <= size <= MAX_RECORD:
            raise ConnectionError("неверная длина записи")
        context = self.in_ctx + struct.pack("!Q", self.received)
        payload = transport_crypto.open_sealed(self.key, self._read(size),
                                               self.purpose, context)
        self.received += 1
        return payload[:1], payload[1:]


def _changed(old, new, w, h):
    """[[y, конец)] изменившихся полос; соседние объединены."""
    row = w * 3
    regions = []
    for y in range(0, h, STRIP):
        a, b = y * row, min(h, y + STRIP) * row
        if new[a:b] != old[a:b]:
            end = min(h, y + STRIP)
            if regions and regions[-1][1] == y:
                regions[-1][1] = end
            else:
                regions.append([y, end])
    return regions


def accept(conn, key, msg, rest, purpose, data=None):
    """У ученика: подтвердить команду и перейти к записям канала."""
    reply, _ = protocol.pack(key, {"t": "result", "reply_to": msg["nonce"],
                                   "ok": True, "data": data or {"stream": 1}})
    conn.settimeout(DEAD_SEC)
    conn.sendall(reply + b"\n")
    return _Channel(conn, key, msg["nonce"], b">", b"<", rest, purpose)


def refuse(conn, key, msg, text):
    reply, _ = protocol.pack(key, {"t": "result", "reply_to": msg["nonce"],
                                   "ok": False, "data": text})
    conn.sendall(reply + b"\n")


def open_channel(ip, command, args, purpose):
    """У администратора: (канал, данные ответа ученика)."""
    key = network.class_key()
    if key is None:
        raise RuntimeError("ключ класса не задан")
    conn = network.connect(ip)
    try:
        conn.settimeout(DEAD_SEC)
        challenge = (protocol.read_line(conn) or b"").decode("ascii")
        packet, nonce = protocol.pack(key, {
            "t": "cmd", "cmd": command, "challenge": challenge,
            "args": args})
        conn.sendall(packet + b"\n")
        line, rest = protocol.read_head(conn)
        msg = protocol.unpack(key, line) if line else None
        if not msg or msg.get("reply_to") != nonce:
            raise RuntimeError("нет ответа или неверная подпись")
        if not msg.get("ok"):
            raise RuntimeError(str(msg.get("data")))
    except Exception:
        conn.close()
        raise
    return (_Channel(conn, key, nonce, b"<", b">", rest, purpose),
            msg.get("data"))


def encode_frame(seq, bgr, w, h, sw, sh, sx, sy, regions):
    row = w * 3
    parts = [FRAME, _FRAME.pack(seq, w, h, sw, sh, sx, sy, len(regions))]
    for y, end in regions:
        data = zlib.compress(bgr[y * row:end * row], 1)
        parts += [_STRIP.pack(y, end - y, len(data)), data]
    return b"".join(parts)


def decode_frame(body):
    """Запись кадра -> {"seq", "w", "h", ..., "strips": [(y, h, RGB)]}."""
    seq, w, h, sw, sh, sx, sy, count = _FRAME.unpack_from(body)
    offset, strips = _FRAME.size, []
    for _ in range(count):
        y, height, size = _STRIP.unpack_from(body, offset)
        offset += _STRIP.size
        bgr = zlib.decompress(body[offset:offset + size])
        offset += size
        if len(bgr) != w * height * 3:
            raise ValueError("неверный размер полосы")
        strips.append((y, height, screenshot.bgr_to_rgb(bgr)))
    return {"seq": seq, "w": w, "h": h, "sw": sw, "sh": sh, "sx": sx,
            "sy": sy, "strips": strips}


def serve(conn, key, msg, rest):
    """Обработчик команды screen_stream: соединение переходит к трансляции
    и закрывается, когда администратор закрыл окно или пропал."""
    args = msg.get("args") or {}
    control = bool(args.get("control"))
    channel = accept(conn, key, msg, rest, b"screen")
    if args.get("start"):
        text = ("Администратор открыл экран этого ПК"
                + (" с управлением" if control else "") + ".")
        network.run_in_main_async(lambda: journal.add(text))
    _Server(channel, args, control).run()


class _Server:
    def __init__(self, channel, args, control):
        self.channel = channel
        self.control = control
        self.size = (int(args.get("w", 320)), int(args.get("h", 180)))
        self.interval = 1 / max(0.1, min(60.0, float(args.get("fps", 30))))
        self.cursor = not control       # при управлении виден свой курсор
        self.alive = True
        self.acked = 0
        self.force_full = True
        self.cond = threading.Condition()

    def run(self):
        reader = threading.Thread(target=self._read_loop, daemon=True,
                                  name="screen-stream-in")
        reader.start()
        grabber = screenshot.Grabber()
        try:
            self._send_loop(grabber)
        except (OSError, ValueError, ConnectionError):
            pass
        finally:
            self.alive = False
            grabber.close()
            with self.cond:
                self.cond.notify_all()

    def _read_loop(self):
        channel = self.channel
        try:
            while self.alive:
                kind, body = channel.receive()
                if kind == ACK:
                    with self.cond:
                        self.acked = max(self.acked,
                                         struct.unpack("!I", body)[0])
                        self.cond.notify_all()
                elif kind == INPUT and self.control:
                    screenshot.send_input(json.loads(body.decode("utf-8")))
                elif kind == SIZE:
                    w, h, fps = struct.unpack("!HHf", body)
                    with self.cond:
                        self.size = (w, h)
                        self.interval = 1 / max(0.1, min(60.0, fps))
                        self.force_full = True
                        self.cond.notify_all()
        except (OSError, ValueError, ConnectionError, struct.error):
            pass
        finally:
            self.alive = False
            with self.cond:
                self.cond.notify_all()

    def _send_loop(self, grabber):
        channel, seq, last = self.channel, 0, None
        while self.alive:
            with self.cond:
                self.cond.wait_for(lambda: not self.alive
                                   or seq - self.acked < IN_FLIGHT,
                                   timeout=PING_SEC)
                if not self.alive:
                    return
                waiting = seq - self.acked >= IN_FLIGHT
                size, full = self.size, self.force_full
            if waiting:                 # окно администратора занято
                channel.send(PING)
                continue
            started = time.monotonic()
            bgr, w, h, sw, sh, sx, sy = grabber.grab(*size, cursor=self.cursor)
            if full or last is None or len(last) != len(bgr):
                regions = [[0, h]]
            else:
                regions = _changed(last, bgr, w, h)
                if sum(end - y for y, end in regions) > h // 2:
                    regions = [[0, h]]  # одним блоком сжимается лучше
            if not regions:
                if time.monotonic() - channel.last_sent > PING_SEC:
                    channel.send(PING)
                time.sleep(max(IDLE_SLEEP, min(IDLE_MAX, self.interval / 4)))
                continue
            seq += 1
            channel.send(encode_frame(seq, bgr, w, h, sw, sh, sx, sy,
                                      regions))
            with self.cond:
                if self.size == size:
                    self.force_full = False
            last = bgr
            pause = self.interval - (time.monotonic() - started)
            if pause > 0:               # новый размер окна ждать не должен
                with self.cond:
                    self.cond.wait_for(
                        lambda: not self.alive or self.force_full,
                        timeout=pause)


class FrameBuffer:
    """Последнее изображение экрана. Кадры накладываются в сетевом потоке,
    окно забирает только то, что изменилось с прошлого раза."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pixels = bytearray()      # RGB всего экрана
        self._head = None               # размеры и номер последнего кадра
        self._dirty = []                # [[y, конец)] ещё не показанных строк

    def apply(self, frame):
        """False - полосы не к чему приложить: целого кадра ещё не было."""
        w, h, strips = frame["w"], frame["h"], frame["strips"]
        row = w * 3
        if any(y + height > h for y, height, _ in strips):
            raise ValueError("полоса вне кадра")
        head = {key: value for key, value in frame.items() if key != "strips"}
        with self._lock:
            old = self._head
            if old is None or (old["w"], old["h"]) != (w, h):
                if [(y, height) for y, height, _ in strips] != [(0, h)]:
                    return False
                self._pixels = bytearray(h * row)
                self._dirty = []
            for y, height, rgb in strips:
                self._pixels[y * row:(y + height) * row] = rgb
                self._dirty.append([y, y + height])
            self._head = head
        return True

    def take(self):
        """Кадр со всеми непоказанными изменениями или None."""
        with self._lock:
            if not self._dirty:
                return None
            head, row = self._head, self._head["w"] * 3
            regions, self._dirty = _merged(self._dirty, head["h"]), []
            return dict(head, strips=[
                (y, end - y, bytes(self._pixels[y * row:end * row]))
                for y, end in regions])


def _merged(regions, h):
    """Без пересечений; если изменилось больше половины - одним куском."""
    result = []
    for y, end in sorted(regions):
        if result and y <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([y, end])
    if sum(end - y for y, end in result) > h // 2:
        return [[0, h]]
    return result


class Client:
    """Приём одного экрана. take() - кадр {"seq", "w", "h", "sw", "sh", "sx",
    "sy", "strips": [(y, h, RGB)]} или None. Ученик шлёт дальше, только когда
    кадр забрали: невидимый экран сеть и процессор не занимает."""

    def __init__(self, ip, w, h, control=False, fps=30, start=False):
        self.ip, self.control = ip, control
        self.alive = True
        self.error = ""                 # почему соединение закрылось
        self.last_seen = 0.0            # time.monotonic последней записи
        self._buffer = FrameBuffer()
        self._out = queue.Queue()
        self._size = (int(w), int(h), float(fps))
        self._start = start
        self._channel = None
        self._conn = None
        threading.Thread(target=self._run, daemon=True,
                         name="screen-stream").start()

    # Вызывается из главного потока

    def take(self):
        frame = self._buffer.take()
        if frame is not None:
            self._ack(frame["seq"])
        return frame

    def resize(self, w, h, fps=None):
        fps = self._size[2] if fps is None else float(fps)
        if (int(w), int(h), fps) != self._size:
            self._size = (int(w), int(h), fps)
            self._out.put((SIZE, struct.pack("!HHf", int(w), int(h), fps)))

    def send_input(self, events):
        if self.control and events:
            self._out.put((INPUT, events))

    def close(self):
        self.alive = False
        self._out.put(None)
        conn = self._conn
        if conn is not None:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _ack(self, seq):
        self._out.put((ACK, struct.pack("!I", seq)))

    def _run(self):
        try:
            self._connect()
            threading.Thread(target=self._write_loop, daemon=True,
                             name="screen-stream-out").start()
            while self.alive:
                kind, body = self._channel.receive()
                self.last_seen = time.monotonic()
                if kind == FRAME:
                    frame = decode_frame(body)
                    if not self._buffer.apply(frame):
                        self._ack(frame["seq"])     # иначе ученик ждал бы
        except Exception as error:
            if self.alive:
                self.error = _error_text(error)
        finally:
            self.alive = False
            self._out.put(None)
            if self._conn is not None:
                self._conn.close()

    def _connect(self):
        w, h, fps = self._size
        self._channel, _ = open_channel(
            self.ip, COMMAND, {"w": w, "h": h, "fps": fps,
                               "control": self.control, "start": self._start},
            b"screen")
        self._conn = self._channel.conn
        self.last_seen = time.monotonic()
        if not self.alive:
            raise RuntimeError("закрыто")

    def _write_loop(self):
        channel = self._channel
        try:
            while self.alive:
                try:
                    item = self._out.get(timeout=PING_SEC)
                except queue.Empty:
                    channel.send(PING)
                    continue
                if item is None:
                    return
                kind, body = item
                if kind == INPUT:
                    body = self._collect_input(body)
                channel.send(kind + body)
        except (OSError, ValueError):
            pass

    def _collect_input(self, events):
        """Всё, что накопилось, - одной записью; из подряд идущих движений
        мыши нужно только последнее."""
        events = list(events)
        while True:
            try:
                more = self._out.get_nowait()
            except queue.Empty:
                break
            if more is None or more[0] != INPUT:
                self._out.put(more)
                break
            events += more[1]
        events = [e for i, e in enumerate(events)
                  if e[0] != "move" or i + 1 == len(events)
                  or events[i + 1][0] != "move"]
        return json.dumps(events).encode("utf-8")


def _error_text(error):
    text = str(error) or type(error).__name__
    if "неизвестная команда" in text:
        return "программа ученика старая - обновите её"
    if isinstance(error, socket.timeout) or "timed out" in text:
        return "ПК не отвечает"
    return text


class Picture:
    """Изображение экрана в окне: целые кадры и полосы накладываются на
    одну картинку. Только из главного потока."""

    def __init__(self):
        self.image = None
        self.frame = None           # последний показанный кадр (размеры)

    def apply(self, frame):
        from src.common import ui
        w, h = frame["w"], frame["h"]
        strips = frame["strips"]
        whole = len(strips) == 1 and strips[0][0] == 0 and strips[0][1] == h
        if whole or self.image is None or (
                self.image.width(), self.image.height()) != (w, h):
            if not whole:
                return None             # полосы не к чему приложить
            self.image = ui.Bitmap(w, h, strips[0][2])
        else:
            for y, height, rgb in strips:
                self.image.copy_from(ui.Bitmap(w, height, rgb), 0, y)
        self.frame = frame
        return self.image


def register():
    """У ученика: принимать трансляцию."""
    network.stream_handlers[COMMAND] = serve
