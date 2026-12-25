"""Обновление программы учеников по сети."""

import hashlib
import re
import threading
import time
from src.common import ui
from src.common.ui import filedialog, messagebox, simpledialog

from src.admin import classroom
from src.admin import peers
from src.common import journal
from src.common import network
from src.common import signing
from src.common import state
from src.common.config import APP_NAME, APP_VERSION, UPDATE_PRIVATE, UPDATE_PUBLIC
from src.common.widgets import lbl, plain, make_button

busy = False


def private_key():
    return signing.key_from_text(state.S.get(UPDATE_PRIVATE, ""))


def start_update():
    if busy:
        return
    if private_key() is None:
        if not messagebox.askyesno(
                APP_NAME, "Для обновлений нужен ключ подписи. Создать его "
                          "сейчас?\n\nЭто займёт от нескольких секунд до "
                          "минуты. Закрытая часть ключа останется только "
                          "на этом ПК."):
            return
        create_key()
        return
    choose_file()


def create_key():
    global busy
    busy = True
    classroom.last_error = "Создаётся ключ подписи обновлений..."
    classroom.refresh_page()
    network.run_async(signing.generate_keys, key_created)


def key_created(result):
    global busy
    busy = False
    ok, key = result
    if not ok:
        classroom.last_error = f"Не удалось создать ключ: {key}"
        classroom.refresh_page()
        return
    public = signing.key_to_text(signing.public_part(key))
    state.S.set_many({UPDATE_PRIVATE: signing.key_to_text(key), UPDATE_PUBLIC: public})
    journal.add("Создан ключ подписи обновлений.")
    classroom.last_error = ""
    # Новым ПК ключ придёт с файлом подключения
    ips = classroom.compatible(classroom.others())
    classroom.run_many(ips, "set_update_key", public=public)
    messagebox.showinfo(
        APP_NAME, f"Ключ подписи создан и отправлен на компьютеры класса "
                  f"({len(ips)}).\n\nКомпьютерам, которые сейчас "
                  "выключены, сохраните заново \"Файл подключения\" и "
                  "загрузите его - в нём теперь есть ключ проверки.")


def choose_file():
    path = filedialog.askopenfilename(
        parent=state.root, title="Новая программа ученика",
        filetypes=[("PCROOMGUARD_Student.exe", "*.exe")])
    if not path:
        return
    name = path.replace("\\", "/").split("/")[-1].lower()
    if "student" not in name and not messagebox.askyesno(
            APP_NAME, f"Файл {name} не похож на программу ученика "
                      "(PCROOMGUARD_Student.exe).\n\nЕсли отправить "
                      "программу администратора или учителя, ученические "
                      "ПК станут ею. Всё равно отправить?",
            icon="warning", default="no"):
        return
    version = simpledialog.askstring(
        APP_NAME, "Номер версии нового exe (APP_VERSION в config.py, с "
                  "которым он собран):", initialvalue=APP_VERSION,
        parent=state.root)
    if version is None:
        return
    version = version.strip()
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        messagebox.showerror(APP_NAME, "Номер версии - цифры через точку, "
                                       "например 1.0.")
        return
    ips = classroom.targets()
    if not ips:
        messagebox.showinfo(APP_NAME, "Компьютеры учеников не найдены.")
        return
    if not messagebox.askyesno(
            APP_NAME, f"Обновить программу до версии {version} на "
                      f"компьютерах: {len(ips)}?\n\nКаждый ПК проверит "
                      "подпись, заменит программу и перезапустится. "
                      "Компьютеры с такой же или более новой версией "
                      "обновление не примут."):
        return
    infos = dict(peers.computers)
    legacy = [ip for ip in ips if not network.supports(infos.get(ip, {}))]
    allow_legacy = False
    if legacy:
        allow_legacy = messagebox.askyesno(APP_NAME,
            f'На {len(legacy)} ПК старая версия. Для первого обновления файл придётся передать без шифрования. '
            'Подпись файла по-прежнему проверяется. На этих ПК уже должен быть ключ проверки обновлений.\n\n'
            'Разрешить первое обновление старых ПК?', default='no')
        if not allow_legacy:
            return
    send(path, version, ips, allow_legacy=allow_legacy)


def send(path, version, ips, allow_legacy=False, previous=()):
    """previous - [(ip, состояние)] прошлой попытки: сейчас ПК может быть не
    на связи, но его ID и протокол уже известны."""
    global busy
    if busy:
        return
    busy = True
    classroom.last_error = ""
    classroom.last_action = f"Идёт обновление до версии {version}..."
    classroom.refresh_page()
    infos = dict(previous)
    infos.update(peers.computers)
    key = private_key()
    progress = UpdateProgress(path, version, [(ip, infos.get(ip, {})) for ip in ips], allow_legacy)

    def work():
        digest = hashlib.sha256()
        with open(path, 'rb') as source:
            for chunk in iter(lambda: source.read(1024*1024), b''):
                digest.update(chunk)
        sha256 = digest.hexdigest()
        signature = signing.sign(key,
                                 signing.update_message(version, sha256))
        from src.admin import update_jobs
        return update_jobs.run(path, version, sha256, signature,
            progress.peers, progress.update, progress.cancel,
            allow_legacy=allow_legacy)

    def finished(result):
        global busy
        busy = False
        ok, report = result
        if not ok:
            report = [(ip, 'failed', str(report)) for ip in ips]
            for ip, stage, message in report:
                progress.update(ip, stage, 0, message)
        good = sum(1 for _, stage, _ in report if stage == 'confirmed')
        classroom.last_action = f'Запуск версии {version} подтверждён: {good} из {len(ips)} ПК.'
        journal.add(classroom.last_action)
        progress.finish(report)
        classroom.scan()
    network.run_async(work, finished)


class UpdateProgress:
    def __init__(self, path, version, peers, allow_legacy):
        self.path, self.version, self.peers, self.allow_legacy = path, version, peers, allow_legacy
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.states = {ip: ('queued', 0, 'В очереди') for ip, _ in peers}
        self.last_render = None
        self.closed, self.running, self.retry_ips = False, True, []
        self.win = ui.Toplevel(state.root)
        self.win.title('Обновление ученических ПК')
        self.win.configure(bg='#0f1216')
        self.win.geometry('780x540')
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        box = plain(self.win)
        box.pack(fill='both', expand=True, padx=20, pady=20)
        self.summary = lbl(box, 'Передача и проверка запуска версии ' + version, 12, bold=True)
        self.summary.pack(fill='x', pady=(0, 12))
        bar = plain(box)
        bar.pack(side='bottom', fill='x', pady=(12, 0))
        self.cancel_button = make_button(bar, 'Отменить', self.cancel.set, 'secondary')
        self.cancel_button.pack(side='right')
        self.retry_button = make_button(bar, 'Повторить для неподтверждённых', self.retry,
                                       'secondary', state='disabled')
        self.retry_button.pack(side='left')
        self.rows = ui.JournalView(box, [])
        self.rows.pack(fill='both', expand=True)
        self.render()

    def update(self, ip, stage, percent, message):
        with self.lock:
            self.states[ip] = (stage, percent, message)

    def render(self):
        if self.closed:
            return
        with self.lock:
            snapshot = dict(self.states)
        if snapshot != self.last_render:
            names = {ip: info.get('name', ip) for ip, info in self.peers}
            self.rows.set_rows([(time.time(), f'{names[ip]} · {percent}% · {message}')
                                for ip, (stage, percent, message) in snapshot.items()])
            self.last_render = snapshot
        if self.running:
            self.win.after(200, self.render)

    def finish(self, report):
        self.running = False
        self.retry_ips = [ip for ip, stage, _ in report if stage != 'confirmed']
        if not self.closed:
            self.render()
            good = sum(1 for _, stage, _ in report if stage == 'confirmed')
            self.summary.configure(text=f'Новая версия запущена: {good} из {len(report)} ПК.')
            self.cancel_button.configure(text='Закрыть', command=self.close)
            self.retry_button.configure(state='normal' if self.retry_ips else 'disabled')

    def retry(self):
        self.close()
        send(self.path, self.version, self.retry_ips, allow_legacy=self.allow_legacy,
             previous=self.peers)

    def close(self):
        self.closed = True
        if self.running:
            self.cancel.set()
        self.win.destroy()
