"""Включение фильтра сайтов при запуске программы ученика, как в жизни:
sync -> подготовка ключей в фоне -> tick -> сервер страницы на 127.0.0.1:80/443.
Система не меняется: hosts, DNS сети, хранилище сертификатов - заглушки."""
import socket
import ssl
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.common import state, settings, logs  # noqa: E402

errors = []
logs.log_error = lambda where: errors.append(where)
tmp = Path(tempfile.mkdtemp())
state.ROLE = "student"
state.S = settings.Settings(tmp / "t.sqlite3")
state.S.set_many({"sites_filter": "1", "blocked_sites": "vk.ru\nvk.com",
                  "mode": "protection"})
from src.common import security, network  # noqa: E402
security.IS_ADMIN = True
from src.common import sites  # noqa: E402

calls = []
sites.CERT_DIR = tmp / "sites"
sites.write_hosts = lambda s: calls.append(("hosts", len(s)))
sites.set_proxy_bypass = lambda s: calls.append("proxy")
sites.set_nrpt = lambda s: calls.append("nrpt")
sites.set_local_dns = lambda on: calls.append(("local dns", on))
sites.set_policies = lambda on: calls.append(("policies", on))
sites._certutil = lambda *a: type("R", (), {"returncode": 0, "stdout": b""})()

t0 = time.monotonic()
sites.sync()
print("после первого sync:", calls, "| ключи готовы:", sites._keys is not None)
while sites._keys is None and time.monotonic() - t0 < 120:
    time.sleep(0.2)
print(f"ключи подготовлены за {time.monotonic() - t0:.1f} с")
for _ in range(10):
    network.process_queues()
    sites.tick()
    time.sleep(0.1)
print("шаги включения:", calls)


def fetch(host, tls):
    sock = socket.create_connection(("127.0.0.1", 443 if tls else 80), timeout=5)
    if tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        sock = ctx.wrap_socket(sock, server_hostname=host)
    sock.sendall(f"GET / HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
    data = b""
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    return data.split(b"\r\n")[0].decode()


time.sleep(0.5)
for tls in (False, True):
    try:
        print("https" if tls else "http ", "vk.ru ->", fetch("vk.ru", tls))
    except Exception as error:
        print("https" if tls else "http ", "vk.ru -> ОШИБКА", repr(error))
print("ошибки в журнале:", errors)
sites.stop_server()
