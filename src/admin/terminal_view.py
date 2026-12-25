"""Терминал ученика в окне администратора: печатаешь прямо в консоль."""

import queue
import threading
import time

from src.common import screen_stream, state, ui

COMMAND = "terminal"
OUT, IN, BREAK, EXIT, PING = b"O", b"I", b"B", b"X", b"P"
PING_SEC = 4
POLL_MS = 15
BG, FG, DIM = "#0c0c0c", "#cccccc", "#7a7a7a"
MAX_LINES = 5000            # старый вывод обрезается


class Terminal:
    def __init__(self, ip, name):
        self.ip, self.name, self.alive = ip, name, True
        self.channel = None
        self.incoming = queue.Queue()
        self.history, self.history_at = [], 0
        self.win = ui.Toplevel(state.root)
        self.win.title(f"{name} - терминал")
        self.win.configure(bg=BG)
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        w, h = min(980, sw - 80), min(600, sh - 120)
        self.win.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 3)}")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.text = ui.Text(self.win, bg=BG, fg=FG, insertbackground=FG,
                            font=("Consolas", 11), bd=0, padx=10, pady=8,
                            wrap="char", highlightthickness=0,
                            selectbackground="#264f78", undo=False)
        bar = ui.Scrollbar(self.win, orient="vertical",
                           command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("note", foreground=DIM)
        self.text.mark_set("input", "end-1c")
        self.text.mark_gravity("input", "left")
        for seq, handler in (("<Return>", self.enter), ("<KP_Enter>", self.enter),
                             ("<BackSpace>", self.backspace),
                             ("<Up>", lambda e: self.recall(-1)),
                             ("<Down>", lambda e: self.recall(1)),
                             ("<Control-c>", self.interrupt),
                             ("<Control-C>", self.interrupt),
                             ("<Control-v>", self.paste),
                             ("<Control-V>", self.paste),
                             ("<Key>", self.key)):
            self.text.bind(seq, handler)
        self.text.focus_set()
        self.note("Подключение к терминалу...")
        threading.Thread(target=self._run, daemon=True,
                         name="terminal").start()
        self.poll()

    def _run(self):
        try:
            self.channel, _ = screen_stream.open_channel(
                self.ip, COMMAND, {}, b"terminal")
            self.incoming.put(("ready", ""))
            threading.Thread(target=self._ping, daemon=True).start()
            while self.alive:
                kind, body = self.channel.receive()
                if kind == OUT:
                    self.incoming.put(("out", body.decode("utf-8", "replace")))
                elif kind == EXIT:
                    self.incoming.put(("exit", ""))
        except Exception as error:
            if self.alive:
                self.incoming.put(("error", screen_stream._error_text(error)))

    def _ping(self):
        while self.alive:
            time.sleep(PING_SEC)
            self._send(PING)

    def _send(self, payload):
        channel = self.channel
        if channel is None:
            return False
        try:
            channel.send(payload)
            return True
        except (OSError, ValueError):
            return False

    def poll(self):
        """Вывод из сети - в окно, в главном потоке."""
        if not self.alive:
            return
        chunks = []
        while True:
            try:
                kind, text = self.incoming.get_nowait()
            except queue.Empty:
                break
            if kind == "out":
                chunks.append(text)
                continue
            if chunks:
                self.output("".join(chunks))
                chunks = []
            if kind == "ready":
                self.clear_notes()
            elif kind == "exit":
                self.note("Консоль завершилась. Ctrl+C - открыть новую.")
            elif kind == "error":
                self.note(f"Нет связи: {text}")
        if chunks:
            self.output("".join(chunks))
        self.win.after(POLL_MS, self.poll)

    def output(self, text):
        """Вывод встаёт перед тем, что сейчас набирается."""
        t = self.text
        self._before_input(text.replace("\r\n", "\n").replace("\r", ""))
        lines = int(t.index("end-1c").split(".")[0])
        if lines > MAX_LINES:
            t.delete("1.0", f"{lines - MAX_LINES}.0")
        t.see("end")

    def note(self, text):
        self._before_input(text + "\n", "note")
        self.text.see("end")

    def _before_input(self, text, *tags):
        at = self.text.index("input")
        self.text.insert(at, text, tags)
        self.text.mark_set("input", f"{at}+{len(text)}c")

    def clear_notes(self):
        ranges = self.text.tag_ranges("note")
        for i in range(len(ranges) - 2, -1, -2):
            self.text.delete(ranges[i], ranges[i + 1])

    def typed(self):
        return self.text.get("input", "end-1c")

    def set_typed(self, value):
        self.text.delete("input", "end-1c")
        self.text.insert("end-1c", value)
        self.text.mark_set("insert", "end-1c")
        self.text.see("end")

    def key(self, event):
        """Править можно только набираемую строку."""
        if event.char and self.text.compare("insert", "<", "input"):
            self.text.mark_set("insert", "end-1c")
        if event.keysym in ("Delete",) and self.text.compare(
                "insert", "<", "input"):
            return "break"
        return None

    def backspace(self, _event):
        if self.text.tag_ranges("sel"):
            if self.text.compare("sel.first", "<", "input"):
                return "break"
            return None
        if self.text.compare("insert", "<=", "input"):
            return "break"
        return None

    def enter(self, _event):
        line = self.typed()
        # cmd.exe сам повторит строку после приглашения
        self.set_typed("")
        if line.strip():
            self.history.append(line)
        self.history_at = len(self.history)
        if not self._send(IN + (line + "\r\n").encode("utf-8")):
            self.note("Нет связи с ПК.")
        return "break"

    def recall(self, step):
        if not self.history:
            return "break"
        self.history_at = max(0, min(len(self.history),
                                     self.history_at + step))
        self.set_typed(self.history[self.history_at]
                       if self.history_at < len(self.history) else "")
        return "break"

    def interrupt(self, _event):
        if self.text.tag_ranges("sel"):
            return None                 # Ctrl+C с выделением - копировать
        self.set_typed("")
        self.note("^C")
        self._send(BREAK)
        return "break"

    def paste(self, _event):
        try:
            data = self.win.clipboard_get()
        except ui.UIError:
            return "break"
        lines = data.replace("\r\n", "\n").split("\n")
        self.text.mark_set("insert", "end-1c")
        self.text.insert("end-1c", lines[0])
        for line in lines[1:]:          # многострочная вставка - построчно
            self.enter(None)
            self.text.insert("end-1c", line)
        return "break"

    def close(self):
        self.alive = False
        channel = self.channel
        if channel is not None:
            try:
                channel.conn.close()
            except OSError:
                pass
        self.win.destroy()


def open_terminal(ip, info):
    Terminal(ip, info.get("name", ip))

