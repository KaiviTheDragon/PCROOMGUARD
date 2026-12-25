"""Резервная копия ключей, зашифрованная паролем."""

import base64
import hashlib
import hmac
import json
import secrets
from Crypto.Cipher import AES

from src.common import ui
from src.common.ui import filedialog, messagebox

from src.common import journal
from src.common import network
from src.common import state
from src.common.config import APP_NAME, BG, CLASS_KEY_SETTING, UPDATE_PRIVATE, UPDATE_PUBLIC
from src.common.widgets import lbl, make_button, make_entry

KEYS = [CLASS_KEY_SETTING, UPDATE_PRIVATE, UPDATE_PUBLIC]
ROUNDS = 200000
FORMAT = 2                  # 1 - копии до 3.4.0, их можно только открыть


def _stream(key, size):
    out, counter = b"", 0
    while len(out) < size:
        out += hmac.new(key, counter.to_bytes(8, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return out[:size]


def _derive(password, salt, size):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                               ROUNDS, size)


def pack(values, password):
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    cipher = AES.new(_derive(password, salt, 32), AES.MODE_GCM, nonce=nonce)
    data, tag = cipher.encrypt_and_digest(json.dumps(values).encode("utf-8"))
    box = {"pcroomguard_backup": FORMAT}
    for name, part in (("salt", salt), ("nonce", nonce), ("data", data),
                       ("tag", tag)):
        box[name] = base64.b64encode(part).decode()
    return json.dumps(box)


def unpack(text, password):
    """Ключи или None, если пароль неверный или файл испорчен."""
    try:
        box = json.loads(text)
        form = box["pcroomguard_backup"]
        salt, data, tag = (base64.b64decode(box[k])
                           for k in ("salt", "data", "tag"))
        if form == 1:
            return _unpack_first(salt, data, tag, password)
        if form != FORMAT:
            return None
        cipher = AES.new(_derive(password, salt, 32), AES.MODE_GCM,
                         nonce=base64.b64decode(box["nonce"]))
        return json.loads(cipher.decrypt_and_verify(data, tag).decode("utf-8"))
    except (ValueError, KeyError, TypeError):
        return None


def _unpack_first(salt, data, tag, password):
    """Копии, сохранённые до 3.4.0."""
    key = _derive(password, salt, 64)
    good = hmac.new(key[32:], salt + data, hashlib.sha256).digest()
    if not hmac.compare_digest(good, tag):
        return None
    plain = bytes(a ^ b for a, b in zip(data, _stream(key[:32], len(data))))
    return json.loads(plain.decode("utf-8"))


def ask_password(title, confirm=False):
    dialog = ui.Toplevel(state.root)
    dialog.title(title)
    dialog.configure(bg=BG)
    dialog.attributes("-topmost", True)
    dialog.grab_set()
    lbl(dialog, "Пароль для файла (не меньше 6 символов):"
        if confirm else "Пароль от файла:", 10).pack(padx=18, pady=(14, 6),
                                                       anchor="w")
    first, second = ui.StringVar(), ui.StringVar()
    entry = make_entry(dialog, first, show="*")
    entry.pack(padx=18, fill="x", ipady=4)
    if confirm:
        lbl(dialog, "Ещё раз:", 10).pack(padx=18, pady=(8, 6), anchor="w")
        make_entry(dialog, second, show="*").pack(padx=18, fill="x", ipady=4)
    result = {}

    def done(_event=None):
        if confirm and (len(first.get()) < 6 or first.get() != second.get()):
            messagebox.showerror(APP_NAME, "Пароли не совпадают или "
                                 "короче 6 символов.", parent=dialog)
            return
        result["value"] = first.get()
        dialog.destroy()
    dialog.bind("<Return>", done)
    make_button(dialog, "OK", done, small=True).pack(pady=12)
    entry.focus_set()
    dialog.wait_window()
    return result.get("value")


def save_backup():
    values = {k: state.S.get(k) for k in KEYS if state.S.get(k)}
    if not values:
        messagebox.showinfo(APP_NAME, "Ключей пока нет: сначала создайте "
                                      "ключ класса.")
        return
    password = ask_password("Резервная копия ключей", confirm=True)
    if not password:
        return
    path = filedialog.asksaveasfilename(
        parent=state.root, title="Сохранить резервную копию ключей",
        defaultextension=".pcrbackup", initialfile="pcroomguard-keys",
        filetypes=[("Резервная копия PCROOMGUARD", "*.pcrbackup")])
    if not path:
        return
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(pack(values, password))
    except OSError as error:
        messagebox.showerror(APP_NAME, f"Не удалось сохранить:\n{error}")
        return
    journal.add("Сохранена резервная копия ключей.")
    messagebox.showinfo(APP_NAME, "Резервная копия сохранена.\n\nХраните "
                                  "файл не на этом компьютере (флешка, "
                                  "облако) и не забудьте пароль.")


def restore_backup():
    path = filedialog.askopenfilename(
        parent=state.root, title="Резервная копия ключей",
        filetypes=[("Резервная копия PCROOMGUARD", "*.pcrbackup"),
                   ("Все файлы", "*.*")])
    if not path:
        return
    password = ask_password("Восстановление ключей")
    if not password:
        return
    try:
        with open(path, encoding="utf-8") as f:
            values = unpack(f.read(), password)
    except OSError as error:
        messagebox.showerror(APP_NAME, f"Не удалось прочитать:\n{error}")
        return
    if not values:
        messagebox.showerror(APP_NAME, "Неверный пароль или файл испорчен.")
        return
    if not messagebox.askyesno(APP_NAME, "Заменить ключи этого компьютера "
                                         "ключами из резервной копии?"):
        return
    state.S.set_many({key: values[key] for key in KEYS if values.get(key)})
    network.start()
    journal.add("Ключи восстановлены из резервной копии.")
    messagebox.showinfo(APP_NAME, "Ключи восстановлены. Компьютеры класса "
                                  "снова доступны.")
