"""Обновление программы учеников по сети."""

import hashlib
import re
from src.common.ui import filedialog, messagebox, simpledialog

from src.admin import classroom
from src.admin import exe_info
from src.admin import peers
from src.admin.update_progress import UpdateProgress
from src.common import journal
from src.common import network
from src.common import signing
from src.common import state
from src.common.config import APP_NAME, EXE_NAMES, ROLE_STUDENT, UPDATE_PRIVATE, UPDATE_PUBLIC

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
    version = version_of(path)
    if version is None:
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


def version_of(path):
    """Номер версии выбранного файла или None, если отправлять его нельзя."""
    found = exe_info.read(path)
    if found is None:
        return ask_version(path)
    if found.role != ROLE_STUDENT:
        messagebox.showerror(
            APP_NAME, "Это программа администратора. Ученикам нужен файл "
                      f"{EXE_NAMES[ROLE_STUDENT]}.")
        return None
    return found.version


def ask_version(path):
    """До 3.4.0 номера версии в exe не было."""
    name = path.replace("\\", "/").split("/")[-1].lower()
    if "student" not in name and not messagebox.askyesno(
            APP_NAME, f"Файл {name} не похож на программу ученика "
                      f"({EXE_NAMES[ROLE_STUDENT]}).\n\nЕсли отправить "
                      "программу администратора, ученические ПК станут ею. "
                      "Всё равно отправить?",
            icon="warning", default="no"):
        return None
    version = simpledialog.askstring(
        APP_NAME, "В файле не записан номер версии: он собран до 3.4.0. "
                  "Введите номер, с которым он собран:", parent=state.root)
    if version is None:
        return None
    version = version.strip()
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        messagebox.showerror(APP_NAME, "Номер версии - цифры через точку, "
                                       "например 1.0.")
        return None
    return version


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
    chosen = [(ip, infos.get(ip, {})) for ip in ips]
    progress = UpdateProgress(version, chosen, lambda failed: send(
        path, version, failed, allow_legacy=allow_legacy, previous=chosen))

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
            chosen, progress.update, progress.cancel,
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
