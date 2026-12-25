"""Терминал ученика: настоящий cmd.exe, ввод и вывод - по каналу.

Администратор печатает в своём окне, строки уходят в cmd.exe этого ПК,
вывод возвращается сразу, по мере появления.
"""
import os
import subprocess
import threading

from src.common import network, screen_stream, state
from src.student import remote_exec

COMMAND = "terminal"
OUT, IN, BREAK, EXIT, PING = b"O", b"I", b"B", b"X", b"P"
NO_WINDOW = 0x08000000
ENCODING = "oem"            # кодировка консоли Windows


def serve(conn, key, msg, rest):
    if state.S.get(remote_exec.SETTING, "0") != "1":
        screen_stream.refuse(conn, key, msg,
                             "удалённые команды на этом ПК выключены")
        return
    channel = screen_stream.accept(conn, key, msg, rest, b"terminal")
    remote_exec._log("Администратор открыл терминал этого ПК.")
    Session(channel).run()


def _kill_tree(process):
    if process.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                       capture_output=True, creationflags=NO_WINDOW)


class Session:
    def __init__(self, channel):
        self.channel = channel
        self.process = None
        self.lock = threading.Lock()
        self.alive = True

    def start_shell(self):
        process = remote_exec._start(lambda: subprocess.Popen(
            ["cmd.exe"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=NO_WINDOW, bufsize=0,
            cwd=os.environ.get("SystemDrive", "C:") + "\\"))
        self.process = process
        threading.Thread(target=self._pump, args=(process,), daemon=True,
                         name="terminal-out").start()

    def _pump(self, process):
        """Вывод cmd.exe - администратору по мере появления."""
        fd = process.stdout.fileno()
        try:
            while True:
                data = os.read(fd, 8192)
                if not data:
                    break
                self.channel.send(OUT + data.decode(ENCODING, "replace")
                                  .encode("utf-8"))
        except (OSError, ValueError):
            pass
        with self.lock:
            current = process is self.process
        if current and self.alive:
            try:
                self.channel.send(EXIT)
            except (OSError, ValueError):
                pass

    def run(self):
        self.start_shell()
        try:
            while True:
                kind, body = self.channel.receive()
                if kind == IN:
                    text = body.decode("utf-8", "replace")
                    process = self.process
                    if process.poll() is not None:
                        continue
                    process.stdin.write(text.encode(ENCODING, "replace"))
                    process.stdin.flush()
                elif kind == BREAK:
                    with self.lock:
                        old = self.process
                        self.start_shell()
                    _kill_tree(old)
                elif kind == PING:
                    self.channel.send(PING)
        except (OSError, ValueError, ConnectionError):
            pass
        finally:
            self.alive = False
            if self.process is not None:
                _kill_tree(self.process)


def register():
    network.stream_handlers[COMMAND] = serve
