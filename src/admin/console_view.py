"""Окно команд для выбранных ПК."""

from src.common import ui
from concurrent.futures import ThreadPoolExecutor
from src.common.ui import messagebox

from src.common import journal
from src.common import network
from src.common import security
from src.common import state
from src.common.config import APP_NAME, BG, BORDER, FONT, INPUT_BG, MUTED, TEXT
from src.common.widgets import lbl, make_button, make_entry, plain

KINDS = [("run", "Выполнить (как Win+R)"), ("shell", "Консоль (cmd)"),
         ("message", "Сообщение ученикам")]
POWER = [("restart", "Перезагрузить"), ("shutdown", "Выключить"),
         ("logoff", "Выйти из Windows"), ("lock", "Заблокировать Windows")]


class Console:
    def __init__(self, computers):
        self.computers = computers          # [(ip, info)]
        self.unlocked, self.busy = False, False
        self.win = ui.Toplevel(state.root)
        self.win.title(f"{APP_NAME} - команды ({len(computers)} ПК)")
        self.win.configure(bg=BG)
        self.win.geometry("820x620")
        box = plain(self.win)
        box.pack(fill="both", expand=True, padx=18, pady=14)

        names = ", ".join(i.get("name", ip) for ip, i in computers)
        lbl(box, f"Компьютеры: {names}", 9, MUTED, wraplength=760).pack(
            anchor="w")
        kinds = plain(box)
        kinds.pack(fill="x", pady=(10, 4))
        self.kind = ui.StringVar(value="run")
        for value, title in KINDS:
            ui.Radiobutton(kinds, text=title, value=value,
                           variable=self.kind, bg=BG, fg=TEXT,
                           selectcolor=INPUT_BG, activebackground=BG,
                           activeforeground=TEXT, font=(FONT, 10)).pack(
                side="left", padx=(0, 16))
        row = plain(box)
        row.pack(fill="x")
        self.command = ui.StringVar()
        entry = make_entry(row, self.command)
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        entry.bind("<Return>", lambda e: self.run(self.kind.get()))
        make_button(row, "Выполнить", lambda: self.run(self.kind.get()),
                    small=True).pack(side="right", padx=(8, 0))
        lbl(box, "Например: notepad, calc, https://edu.ru. Консоль: "
                 "ipconfig, gpupdate /force. Сообщение - любой текст.", 9,
            MUTED).pack(
            anchor="w", pady=(4, 8))

        power = plain(box)
        power.pack(fill="x", pady=(0, 8))
        for value, title in POWER:
            make_button(power, title, lambda v=value, t=title:
                        self.run(v, t), "secondary", small=True).pack(
                side="left", padx=(0, 8))

        self.output = ui.Text(box, bg=INPUT_BG, fg=TEXT, font=("Consolas", 9),
                              bd=0, highlightthickness=1, wrap="word",
                              highlightbackground=BORDER, padx=8, pady=6)
        self.output.pack(fill="both", expand=True)
        entry.focus_set()

    def ask_password(self):
        """Пароль - один раз на окно."""
        if self.unlocked:
            return True
        dialog = ui.Toplevel(self.win)
        dialog.title("Пароль")
        dialog.configure(bg=BG)
        dialog.transient(self.win)
        dialog.grab_set()
        lbl(dialog, "Пароль администратора PCROOMGUARD:", 10).pack(
            padx=18, pady=(14, 6), anchor="w")
        value = ui.StringVar()
        entry = make_entry(dialog, value, show="*")
        entry.pack(padx=18, fill="x", ipady=4)
        result = {"ok": False}

        def done(_event=None):
            def checked(ok):
                if ok:
                    result["ok"] = True
                    dialog.destroy()
                elif dialog.winfo_exists():
                    messagebox.showerror(APP_NAME,
                                         security.password_error(),
                                         parent=dialog)
            security.check_password(value.get(), checked)
        entry.bind("<Return>", done)
        make_button(dialog, "OK", done, small=True).pack(pady=12)
        entry.focus_set()
        self.win.wait_window(dialog)
        self.unlocked = result["ok"]
        return self.unlocked

    def run(self, kind, title=None):
        if self.busy:
            return
        command = self.command.get().strip()
        if kind in ("run", "shell", "message") and not command:
            return
        if title and not messagebox.askyesno(
                APP_NAME, f"{title}: {len(self.computers)} ПК?",
                parent=self.win):
            return
        if not self.ask_password():
            return
        self.busy = True
        what = title or command
        journal.add(f"Команда на ПК класса ({len(self.computers)}): {what}")
        self.write(f"> {what}\n")

        def one(item):
            ip, info = item
            try:
                if kind == "message":
                    network.send_command(ip, "message", text=command)
                    return info.get("name", ip), "Показано."
                data = network.send_command(ip, "exec", timeout=75,
                                            kind=kind, command=command)
                return info.get("name", ip), data.get("output", "")
            except Exception as error:
                return info.get("name", ip), f"Ошибка: {error}"

        def work():
            with ThreadPoolExecutor(max_workers=8) as pool:
                return list(pool.map(one, self.computers))

        network.run_async(work, self.done)

    def done(self, result):
        self.busy = False
        ok, data = result
        if not ok:
            self.write(f"Ошибка: {data}\n\n")
            return
        for name, text in data:
            self.write(f"=== {name} ===\n{text.rstrip()}\n\n")

    def write(self, text):
        try:
            self.output.insert("end", text)
            self.output.see("end")
        except ui.UIError:
            pass                            # окно уже закрыто


def open_console(computers):
    Console(computers)
