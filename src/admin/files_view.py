"""Раздача и сбор файлов."""

import base64
import os
from src.common import ui
from concurrent.futures import ThreadPoolExecutor
from src.common.ui import filedialog, messagebox

from src.common import journal
from src.common import network
from src.common import state
from src.common.config import APP_NAME, BG, BORDER, FONT, INPUT_BG, MUTED, TEXT
from src.common.widgets import lbl, make_button, make_entry, plain

CHUNK = 4 << 20
SEND_TO = "C:\\Задания"
COLLECT_FROM = "C:\\Работы"


class Files:
    def __init__(self, computers):
        self.computers = computers
        self.files, self.busy = [], False
        self.win = ui.Toplevel(state.root)
        self.win.title(f"{APP_NAME} - файлы ({len(computers)} ПК)")
        self.win.configure(bg=BG)
        self.win.geometry("760x620")
        box = plain(self.win)
        box.pack(fill="both", expand=True, padx=18, pady=14)

        lbl(box, "Раздать файлы", 12, bold=True).pack(anchor="w")
        row = plain(box)
        row.pack(fill="x", pady=(6, 0))
        make_button(row, "Выбрать файлы", self.choose, "secondary",
                    small=True).pack(side="left")
        self.chosen = lbl(row, "Файлы не выбраны", 9, MUTED)
        self.chosen.pack(side="left", padx=10)
        row = plain(box)
        row.pack(fill="x", pady=(8, 0))
        lbl(row, "Папка на ПК учеников:", 9, MUTED).pack(side="left")
        self.send_to = ui.StringVar(value=state.S.get("files_send_to",
                                                      SEND_TO))
        make_entry(row, self.send_to).pack(side="left", fill="x",
                                           expand=True, padx=8, ipady=3)
        self.open_folder = ui.BooleanVar(value=True)
        ui.Checkbutton(box, text="Открыть папку у учеников", bg=BG, fg=TEXT,
                       selectcolor=INPUT_BG, activebackground=BG,
                       activeforeground=TEXT, variable=self.open_folder,
                       font=(FONT, 10)).pack(anchor="w", pady=(4, 0))
        make_button(box, "Раздать", self.send, small=True).pack(
            anchor="w", pady=(6, 14))

        lbl(box, "Собрать работы", 12, bold=True).pack(anchor="w")
        row = plain(box)
        row.pack(fill="x", pady=(6, 0))
        lbl(row, "Папка на ПК учеников:", 9, MUTED).pack(side="left")
        self.collect_from = ui.StringVar(
            value=state.S.get("files_collect_from", COLLECT_FROM))
        make_entry(row, self.collect_from).pack(side="left", fill="x",
                                                expand=True, padx=8, ipady=3)
        make_button(box, "Собрать к себе", self.collect, small=True).pack(
            anchor="w", pady=(6, 10))
        lbl(box, "Работы сохраняются в выбранную папку, каждый ПК - в свою "
                 "подпапку с его именем.", 9, MUTED).pack(anchor="w")

        self.log = ui.Text(box, height=10, bg=INPUT_BG, fg=TEXT,
                           font=("Consolas", 9), bd=0, highlightthickness=1,
                           highlightbackground=BORDER, wrap="word",
                           padx=8, pady=6)
        self.log.pack(fill="both", expand=True, pady=(10, 0))

    def write(self, text):
        def put():
            try:
                self.log.insert("end", text + "\n")
                self.log.see("end")
            except ui.UIError:
                pass
        network.ui_queue.put((lambda _: put(), None))

    def choose(self):
        paths = filedialog.askopenfilenames(parent=self.win,
                                            title="Файлы для учеников")
        if paths:
            self.files = list(paths)
            size = sum(os.path.getsize(p) for p in self.files)
            self.chosen.configure(text=f"{len(self.files)} файл(ов), "
                                       f"{size / 1048576:.1f} МБ", fg=TEXT)

    def run(self, work, what):
        if self.busy:
            return
        self.busy = True
        journal.add(f"{what} ({len(self.computers)} ПК).")

        def done(result):
            self.busy = False
            ok, data = result
            self.write("Готово." if ok else f"Ошибка: {data}")
        network.run_async(lambda: self.parallel(work), done)

    def parallel(self, work):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(work, self.computers))

    def send(self):
        if not self.files:
            messagebox.showinfo(APP_NAME, "Сначала выберите файлы.",
                                parent=self.win)
            return
        folder = self.send_to.get().strip() or SEND_TO
        state.S.set("files_send_to", folder)
        files, open_folder = list(self.files), self.open_folder.get()

        def one(item):
            ip, info = item
            name = info.get("name", ip)
            try:
                for path in files:
                    send_file(ip, folder, path, open_folder
                              and path == files[-1])
                self.write(f"{name}: получено файлов {len(files)}")
            except Exception as error:
                self.write(f"{name}: ошибка - {error}")
        self.write(f"Раздача в {folder}...")
        self.run(one, f"Раздача файлов ({len(files)}) в {folder}")

    def collect(self):
        source = self.collect_from.get().strip() or COLLECT_FROM
        state.S.set("files_collect_from", source)
        target = filedialog.askdirectory(parent=self.win,
                                         title="Куда сохранить работы")
        if not target:
            return

        def one(item):
            ip, info = item
            name = info.get("name", ip)
            try:
                count = collect_files(ip, source,
                                      os.path.join(target, name))
                self.write(f"{name}: собрано файлов {count}")
            except Exception as error:
                self.write(f"{name}: ошибка - {error}")
        self.write(f"Сбор из {source} в {target}...")
        self.run(one, f"Сбор работ из {source}")


def send_file(ip, folder, path, open_folder):
    name = os.path.basename(path)
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        offset = 0
        while True:
            data = f.read(CHUNK)
            last = offset + len(data) >= size
            network.send_command(ip, "file_put", timeout=60, folder=folder,
                                 name=name, offset=offset,
                                 data=base64.b64encode(data).decode("ascii"),
                                 last=last, open_folder=open_folder and last)
            offset += len(data)
            if last:
                return


def collect_files(ip, source, target):
    listing = network.send_command(ip, "file_list", timeout=30,
                                   folder=source)
    for name, size in listing["files"]:
        path = os.path.join(target, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            offset = 0
            while offset < size or offset == 0:
                part = network.send_command(ip, "file_read", timeout=60,
                                            folder=source, name=name,
                                            offset=offset)
                data = base64.b64decode(part["data"])
                if not data:
                    break
                f.write(data)
                offset += len(data)
    return len(listing["files"])


def open_files(computers):
    Files(computers)

