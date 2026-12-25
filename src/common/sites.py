"""Фильтр сайтов."""

import base64
import datetime
import hashlib
import html
import json
import os
import queue
import re
import socket
import struct
import ssl
import subprocess
import threading
import time
import urllib.parse

try:
    import winreg
except ImportError:
    winreg = None

from src.common import activity
from src.common import logs
from src.common import security
from src.common import signing
from src.common import state
from src.common.config import DATA_DIR, ROLE_STUDENT

FILTER = "sites_filter"
SITES = "blocked_sites"
ALLOWED = "allowed_sites"
NRPT = (r"SOFTWARE\Policies\Microsoft\Windows NT\DNSClient"
        r"\DnsPolicyConfig\PCROOMGUARD")
TEXT = "site_block_text"
DEFAULT_TEXT = ("Этот сайт заблокирован администратором кабинета. "
                "Попытка записана в журнал.")
APPLIED = "sites_applied"
CA_NAME = "PCROOMGUARD Local Filter"
PREFIXES = ("", "www.", "m.", "mobile.")
BEGIN, END = "# PCROOMGUARD begin", "# PCROOMGUARD end"
HOSTS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                     "System32", "drivers", "etc", "hosts")
CERT_DIR = DATA_DIR / "sites"
CHROMIUM = [r"Software\Policies\Google\Chrome",
            r"Software\Policies\Microsoft\Edge",
            r"Software\Policies\YandexBrowser",
            r"Software\Policies\BraveSoftware\Brave",
            r"Software\Policies\Chromium"]
FIREFOX = r"Software\Policies\Mozilla\Firefox"

attempts = queue.Queue()        # домены из потоков сервера
_keys = None                    # {"ca": ключ, "leaf": ключ, "ca_der": cert}
_preparing = False
_just_ready = False
_server_started = False
_contexts = {}
_servers = []
_last_logged = {}


def wanted():
    return (state.ROLE == ROLE_STUDENT and security.IS_ADMIN
            and state.S.get(FILTER, "0") == "1"
            and state.S.get("mode", "test") == "protection")


def entries(key=SITES):
    """[(сайт, со звёздочкой)]."""
    result, seen = [], set()
    for line in state.S.get(key, "").splitlines():
        line = line.split("#")[0]
        for word in re.split(r"[\s,;]+", line):
            site, wild = _clean(word)
            if site and site not in seen:
                seen.add(site)
                result.append((site, wild))
    return result


def domains():
    """Для hosts и прокси."""
    return [site for site, _ in entries()
            if "." in site and not allowed(site)]


def wildcards():
    return []           # зоны теперь закрывает свой DNS, а не браузеры


def _match(name, rules):
    return any(name == s or name.endswith("." + s) for s in rules)


def allowed(name):
    return _match(name, [s for s, _ in entries(ALLOWED)]
                  + granted_sites())


def blocked(name):
    name = name.lower().rstrip(".")
    return (_match(name, [s for s, _ in entries()])
            and not allowed(name))


def _clean(word):
    """"https://*.vk.com/feed" -> ("vk.com", True)."""
    site = word.strip().lower()
    for cut in ("https://", "http://"):
        if site.startswith(cut):
            site = site[len(cut):]
    site = site.split("/")[0].split(":")[0]
    wild = site.startswith("*.")
    site = site.lstrip("*").strip(".")
    if site.startswith("www."):
        site = site[4:]
    try:
        site = site.encode("idna").decode("ascii")
    except UnicodeError:
        return "", False
    if not site or "*" in site or ("." not in site and not wild):
        return "", False
    return site, wild


def sync():
    """Из policy.sync_restrictions."""
    if winreg is None:
        return
    try:
        if wanted() and in_schedule():
            if _keys is None:
                prepare()
                return
            # Каждый шаг сам по себе: сбой одного (например, нет wmic в
            # новой Windows 11) не должен оставить сайты закрытыми без
            # страницы блокировки
            for name, step in (
                    ("hosts", lambda: write_hosts(domains())),
                    ("server", start_server),
                    ("proxy", lambda: set_proxy_bypass(
                        [s for s, _ in entries() if not allowed(s)])),
                    ("nrpt", lambda: set_nrpt([])),
                    ("dns", use_local_dns),
                    ("policies", lambda: set_policies(True))):
                try:
                    step()
                except Exception:
                    logs.log_error("sites " + name)
            state.S.set(APPLIED, "1")
        elif wanted() and state.S.get(APPLIED) == "1":
            remove(keep_ca=True)        # вне расписания
        elif state.S.get(APPLIED) == "1" or state.S.get("sites_ca") == "1":
            remove()
        elif state.S.get(DNS_SAVED):
            set_local_dns(False)        # остаток после сбоя
    except OSError:
        logs.log_error("sites")


def remove(keep_ca=False):
    global _keys
    if keep_ca:
        write_hosts([])
        set_proxy_bypass([])
        set_local_dns(False)
        state.S.set(APPLIED, "0")
        return
    _keys = None                # при включении сертификат поставится снова
    state.S.set("sites_ca", "0")
    write_hosts([])
    set_proxy_bypass([])
    set_nrpt([])
    set_local_dns(False)
    set_policies(False)
    _certutil("-delstore", "Root", CA_NAME)
    state.S.set(APPLIED, "0")


def tick():
    global _just_ready
    try:
        check_dns()
    except Exception:
        logs.log_error("sites dns check")
    if _just_ready:
        _just_ready = False
        sync()
    grants = bool(granted_sites())
    if _had_grants[0] and not grants:
        sync()                          # разрешение по запросу истекло
    _had_grants[0] = grants
    while True:
        try:
            site = attempts.get_nowait()
        except queue.Empty:
            return
        now = time.monotonic()
        if now - _last_logged.get(site, -100) > 30:
            _last_logged[site] = now
            activity.add("site", f"Попытка открыть запрещённый сайт: {site}")
            from src.common import network
            network.alert_admin("site", f"попытка открыть {site}")
            count = count_attempt(site)
            limit = state.S.get(ATTEMPT_LIMIT, "0")
            if limit.isdigit() and int(limit) and count == int(limit):
                from src.student import agent
                activity.add("site", f"Попыток за день: {count}. "
                                     "Компьютер заблокирован.")
                network.alert_admin("lock_limit", "заблокирован после "
                                    f"{count} попыток открыть запрещённые "
                                    "сайты")
                agent.cmd_lock()


def write_hosts(sites):
    with open(HOSTS, "rb") as f:
        text = f.read().decode("latin-1")
    lines, inside = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN:
            inside = True
        elif line.strip() == END:
            inside = False
        elif not inside:
            lines.append(line)
    if sites:
        lines.append(BEGIN)
        lines += [f"127.0.0.1 {p}{s}" for s in sites for p in PREFIXES]
        lines.append(END)
    new = "\r\n".join(lines).rstrip() + "\r\n"
    if new == text:
        return
    with open(HOSTS, "wb") as f:
        f.write(new.encode("latin-1"))
    subprocess.Popen(["ipconfig", "/flushdns"], creationflags=0x08000000)


INET = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
PROXY_ADDED = "sites_proxy_added"


def _user_hives():
    """Разделы всех вошедших пользователей."""
    hives = [(winreg.HKEY_CURRENT_USER, INET)]
    try:
        i = 0
        while True:
            sid = winreg.EnumKey(winreg.HKEY_USERS, i)
            i += 1
            if sid.startswith("S-1-5-21-") and not sid.endswith("_Classes"):
                hives.append((winreg.HKEY_USERS, sid + "\\" + INET))
    except OSError:
        pass
    return hives


def set_proxy_bypass(sites):
    """Свои записи в исключениях прокси."""
    ours = [m for s in sites for m in (s, "*." + s)]
    before = [m for m in state.S.get(PROXY_ADDED, "").split(";") if m]
    changed = False
    access = winreg.KEY_READ | winreg.KEY_SET_VALUE
    for hive, path in _user_hives():
        try:
            with winreg.CreateKeyEx(hive, path, 0, access) as key:
                try:
                    current = winreg.QueryValueEx(key, "ProxyOverride")[0]
                except OSError:
                    current = ""
                items = [m for m in current.split(";")
                         if m and m not in before and m not in ours]
                local = [m for m in items if m == "<local>"]
                items = [m for m in items if m != "<local>"] + ours + local
                if ";".join(items) != current:
                    winreg.SetValueEx(key, "ProxyOverride", 0,
                                      winreg.REG_SZ, ";".join(items))
                    changed = True
        except OSError:
            pass
    state.S.set(PROXY_ADDED, ";".join(ours))
    if not changed:
        return
    try:
        import ctypes
        inet = ctypes.WinDLL("wininet")
        inet.InternetSetOptionW(None, 39, None, 0)  # SETTINGS_CHANGED
        inet.InternetSetOptionW(None, 37, None, 0)  # REFRESH
    except OSError:
        pass


def set_policies(on):
    access = winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY
    entries = [(path, "DnsOverHttpsMode", "off") for path in CHROMIUM]
    # Встроенный DNS Chrome обходит NRPT
    entries += [(path, "BuiltInDnsClientEnabled", 0) for path in CHROMIUM]
    entries += [(FIREFOX + r"\DNSOverHTTPS", "Enabled", 0),
                (FIREFOX + r"\DNSOverHTTPS", "Locked", 1),
                (FIREFOX + r"\Certificates", "ImportEnterpriseRoots", 1)]
    for path, name, data in entries:
        try:
            if on:
                with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                        access) as key:
                    kind = (winreg.REG_DWORD if isinstance(data, int)
                            else winreg.REG_SZ)
                    winreg.SetValueEx(key, name, 0, kind, data)
            else:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                    access) as key:
                    winreg.DeleteValue(key, name)
        except OSError:
            pass
    _write_blocklists(wildcards() if on else [])


def _write_blocklists(sites):
    access = winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY
    lists = [(p + r"\URLBlocklist", s) for p in CHROMIUM for s in [sites]]
    lists.append((FIREFOX + r"\WebsiteFilter\Block",
                  ["*://*." + s + "/*" for s in sites]
                  + ["*://" + s + "/*" for s in sites]))
    for path, items in lists:
        try:
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                    access) as key:
                old = [winreg.EnumValue(key, i)[0]
                       for i in range(winreg.QueryInfoKey(key)[1])]
                for name in old:
                    if name.startswith("PCROOMGUARD"):
                        winreg.DeleteValue(key, name)
                for i, item in enumerate(items, 1):
                    winreg.SetValueEx(key, f"PCROOMGUARD{i}", 0,
                                      winreg.REG_SZ, item)
        except OSError:
            pass


def _certutil(*args):
    return subprocess.run(["certutil"] + list(args), capture_output=True,
                          creationflags=0x08000000)


def prepare():
    """Ключи создаются в фоне: на старом ПК это до минуты."""
    global _preparing
    if _preparing:
        return
    _preparing = True
    threading.Thread(target=_prepare, daemon=True).start()


def _prepare():
    global _keys, _preparing, _just_ready
    try:
        CERT_DIR.mkdir(parents=True, exist_ok=True)
        path = CERT_DIR / "keys.json"
        try:
            keys = json.loads(path.read_text(encoding="utf-8"))
            keys = {k: signing.key_from_text(v) for k, v in keys.items()}
        except (OSError, ValueError):
            keys = {"ca": signing.generate_keys(),
                    "leaf": signing.generate_keys()}
            path.write_text(json.dumps({k: signing.key_to_text(v)
                                        for k, v in keys.items()}),
                            encoding="utf-8")
        ca_path = CERT_DIR / "ca.cer"
        if ca_path.exists():
            ca_der = ca_path.read_bytes()
        else:
            ca_der = make_cert(keys["ca"], keys["ca"], CA_NAME, None, True)
            ca_path.write_bytes(ca_der)
        result = _certutil("-addstore", "-f", "Root", str(CERT_DIR / "ca.cer"))
        if result.returncode != 0:
            logs.log_error("certutil: " + result.stdout.decode("oem",
                                                               "replace"))
        keys["ca_der"] = ca_der
        state.S.set("sites_ca", "1")
        _keys = keys
        _just_ready = True
    except Exception:
        logs.log_error("sites prepare")
    finally:
        _preparing = False


def _len(n):
    if n < 128:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag, *parts):
    body = b"".join(parts)
    return bytes([tag]) + _len(len(body)) + body


def _int(n):
    return _tlv(0x02, n.to_bytes(n.bit_length() // 8 + 1, "big"))


def _oid(text):
    nums = [int(x) for x in text.split(".")]
    body = bytes([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        chunk = [n & 0x7F]
        n >>= 7
        while n:
            chunk.append(0x80 | (n & 0x7F))
            n >>= 7
        body += bytes(reversed(chunk))
    return _tlv(0x06, body)


def _seq(*parts):
    return _tlv(0x30, *parts)


def _name(cn):
    return _seq(_tlv(0x31, _seq(_oid("2.5.4.3"),
                                _tlv(0x0C, cn.encode("utf-8")))))


def _time(when):
    return _tlv(0x17, when.strftime("%y%m%d%H%M%SZ").encode("ascii"))


def _ext(oid, value, critical=False):
    parts = [_oid(oid)]
    if critical:
        parts.append(b"\x01\x01\xff")
    return _seq(*parts, _tlv(0x04, value))


def _public(key):
    rsa = _seq(_int(key["n"]), _int(key["e"]))
    return _seq(_seq(_oid("1.2.840.113549.1.1.1"), b"\x05\x00"),
                _tlv(0x03, b"\x00" + rsa))


def make_cert(key, issuer_key, cn, issuer_cn, is_ca, site=None):
    """X.509 v3 в DER. Подпись - sha256WithRSAEncryption."""
    now = datetime.datetime.utcnow()
    start = now - datetime.timedelta(days=1)
    end = now + datetime.timedelta(days=3650 if is_ca else 365)
    algo = _seq(_oid("1.2.840.113549.1.1.11"), b"\x05\x00")
    key_id = hashlib.sha1(_public(key)).digest()
    issuer_id = hashlib.sha1(_public(issuer_key)).digest()
    exts = [_ext("2.5.29.19", _seq(b"\x01\x01\xff") if is_ca else _seq(),
                 True),
            _ext("2.5.29.15", _tlv(0x03, b"\x01\x06") if is_ca
                 else _tlv(0x03, b"\x05\xa0"), True),
            _ext("2.5.29.14", _tlv(0x04, key_id)),
            _ext("2.5.29.35", _seq(_tlv(0x80, issuer_id)))]
    if site:
        exts.append(_ext("2.5.29.17", _seq(
            _tlv(0x82, site.encode("ascii")))))
        exts.append(_ext("2.5.29.37", _seq(_oid("1.3.6.1.5.5.7.3.1"))))
    serial = int.from_bytes(os.urandom(12), "big")
    tbs = _seq(_tlv(0xA0, _int(2)), _int(serial), algo,
               _name(issuer_cn or cn), _seq(_time(start), _time(end)),
               _name(cn), _public(key), _tlv(0xA3, _seq(*exts)))
    signature = bytes.fromhex(signing.sign(issuer_key, tbs))
    return _seq(tbs, algo, _tlv(0x03, b"\x00" + signature))


def _pem(label, der):
    body = base64.encodebytes(der).decode("ascii").replace("\n", "")
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    return (f"-----BEGIN {label}-----\n" + "\n".join(lines)
            + f"\n-----END {label}-----\n")


def _key_pem(key):
    n, e, d, p, q = key["n"], key["e"], key["d"], key["p"], key["q"]
    der = _seq(_int(0), _int(n), _int(e), _int(d), _int(p), _int(q),
               _int(d % (p - 1)), _int(d % (q - 1)), _int(pow(q, -1, p)))
    return _pem("RSA PRIVATE KEY", der)


def _site_of(name):
    return (name or "").lower().rstrip(".") or "localhost"


def _context(site):
    if site not in _contexts:
        cert = make_cert(_keys["leaf"], _keys["ca"], site, CA_NAME, False,
                         site)
        path = CERT_DIR / ("site-" + hashlib.sha1(site.encode()).hexdigest()
                           + ".pem")
        path.write_text(_pem("CERTIFICATE", cert) + _key_pem(_keys["leaf"]),
                        encoding="ascii")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(path))
        _contexts[site] = ctx
    return _contexts[site]


_dns_sock = None            # свой DNS на 127.0.0.1:53
CHECK_NAME = "pcroomguard.check"    # проверочное имя: отвечает только свой DNS
CHECK_EVERY = 60                    # сек между проверками, что свой DNS жив
_dns_checked = [0.0]


def set_nrpt(sites):
    names = sorted({n for s in sites for n in ("." + s, s) if "." in n[1:]
                    or n.startswith(".")})
    if names == state.S.get("sites_nrpt", "").split("|") or (
            not names and not state.S.get("sites_nrpt")):
        return
    access = winreg.KEY_ALL_ACCESS | winreg.KEY_WOW64_64KEY
    if names:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, NRPT, 0,
                                access) as key:
            winreg.SetValueEx(key, "Name", 0, winreg.REG_MULTI_SZ, names)
            winreg.SetValueEx(key, "ConfigOptions", 0, winreg.REG_DWORD, 8)
            winreg.SetValueEx(key, "GenericDNSServers", 0, winreg.REG_SZ,
                              "127.0.0.1")
            winreg.SetValueEx(key, "IPSECCARestriction", 0, winreg.REG_SZ,
                              "")
            winreg.SetValueEx(key, "Version", 0, winreg.REG_DWORD, 2)
    else:
        try:
            winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, NRPT,
                               winreg.KEY_WOW64_64KEY)
        except OSError:
            pass
    state.S.set("sites_nrpt", "|".join(names))
    # Служба DNS перечитывает правила при обновлении политик
    subprocess.Popen("gpupdate /target:computer /force & ipconfig "
                     "/flushdns", shell=True, creationflags=0x08000000)


DNS_SAVED = "sites_dns_saved"


def _wmic(*args):
    # Строкой: wmic не понимает экранированные кавычки
    try:
        result = subprocess.run("wmic nicconfig " + " ".join(args),
                                capture_output=True, creationflags=0x08000000)
    except OSError:                     # в новых Windows 11 wmic удалён
        logs.log_error("wmic недоступен")
        return subprocess.CompletedProcess(args, 1, b"", b"")
    if result.returncode != 0:
        logs.log_error("wmic " + " ".join(args) + ": " + result.stdout
                       .decode("oem", "replace").strip()[-200:])
    return result


def set_local_dns(on):
    """DNS сетевых карт - 127.0.0.1, прежние - запоминаем."""
    saved = json.loads(state.S.get(DNS_SAVED, "") or "{}")
    if on:
        out = _wmic("where", "IPEnabled=true", "get",
                    "Index,DNSServerSearchOrder,DHCPEnabled", "/format:csv")
        for line in out.stdout.decode("oem", "replace").splitlines():
            parts = line.strip().split(",")
            if len(parts) < 4 or not parts[-1].isdigit():
                continue
            index = parts[-1]
            current = re.findall(r"\d+\.\d+\.\d+\.\d+", line)
            if index not in saved:
                saved[index] = {"servers": [ip for ip in current
                                            if not ip.startswith("127.")],
                                "static": _is_static(index)}
                state.S.set(DNS_SAVED, json.dumps(saved))
            if current != ["127.0.0.1"]:
                _wmic("where", f"Index={index}", "call",
                      "SetDNSServerSearchOrder", '("127.0.0.1")')
                subprocess.Popen(["ipconfig", "/flushdns"],
                                 creationflags=0x08000000)
        return
    elif not on and saved:
        for index, old in saved.items():
            if old["static"] and old["servers"]:
                arg = "(" + ",".join(f'"{ip}"' for ip in old["servers"]) + ")"
                _wmic("where", f"Index={index}", "call",
                      "SetDNSServerSearchOrder", arg)
            else:
                _wmic("where", f"Index={index}", "call",
                      "SetDNSServerSearchOrder")
        state.S.set(DNS_SAVED, "")
    subprocess.Popen(["ipconfig", "/flushdns"], creationflags=0x08000000)


def _is_static(index):
    """Был ли DNS вписан вручную (иначе - от DHCP)."""
    out = _wmic("where", f"Index={index}", "get", "SettingID",
                "/format:csv")
    guid = re.search(r"\{[0-9A-Fa-f-]+\}", out.stdout.decode("oem",
                                                              "replace"))
    if not guid:
        return True
    path = (r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
            r"\Interfaces" + "\\" + guid.group(0))
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return bool(winreg.QueryValueEx(key, "NameServer")[0].strip())
    except OSError:
        return True


def upstream_dns():
    servers = []
    try:
        for old in json.loads(state.S.get(DNS_SAVED, "") or "{}").values():
            servers += [ip for ip in old["servers"] if ip not in servers]
    except (ValueError, KeyError, TypeError):
        pass
    path = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                    for name in ("NameServer", "DhcpNameServer"):
                        try:
                            value = winreg.QueryValueEx(key, name)[0]
                        except OSError:
                            continue
                        for ip in re.split(r"[\s,]+", value):
                            if ip and not ip.startswith("127.") and \
                                    ip not in servers:
                                servers.append(ip)
    except OSError:
        pass
    return servers


def start_dns():
    """True, если свой DNS слушает 127.0.0.1:53. Порт может быть занят
    другой программой - тогда DNS сетевых карт не трогаем, иначе у
    ученика перестанут открываться вообще все сайты."""
    global _dns_sock
    if _dns_sock is not None:
        return True
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 53))
    except OSError:
        sock.close()
        logs.log_error("sites dns: порт 53 занят другой программой")
        return False
    _dns_sock = sock
    threading.Thread(target=_dns_loop, args=(sock,), daemon=True).start()
    return True


def dns_alive(timeout=2.0):
    """Свой DNS отвечает на проверочный запрос."""
    query = (struct.pack("!HHHHHH", 0x5047, 0x0100, 1, 0, 0, 0)
             + b"".join(bytes([len(p)]) + p.encode("ascii")
                        for p in CHECK_NAME.split("."))
             + b"\0" + struct.pack("!HH", 1, 1))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.sendto(query, ("127.0.0.1", 53))
        reply, _ = sock.recvfrom(512)
        return reply[:2] == query[:2]
    except OSError:
        return False
    finally:
        sock.close()


def use_local_dns():
    """DNS сетевых карт - на свой, только если он работает."""
    if start_dns() and dns_alive():
        set_local_dns(True)
    else:
        logs.log_error("sites dns: свой DNS не отвечает, DNS сети не меняем")
        set_local_dns(False)


def check_dns():
    """Раз в минуту: свой DNS умер - вернуть прежний, интернет не ломать."""
    now = time.monotonic()
    if now - _dns_checked[0] < CHECK_EVERY or not state.S.get(DNS_SAVED):
        return
    _dns_checked[0] = now
    if not dns_alive():
        logs.log_error("sites dns: перестал отвечать, вернули прежний DNS")
        set_local_dns(False)


def _dns_loop(sock):
    while True:
        try:
            data, addr = sock.recvfrom(4096)
        except OSError:
            continue
        threading.Thread(target=_dns_reply, args=(sock, data, addr),
                         daemon=True).start()


def _dns_reply(sock, data, addr):
    try:
        labels, pos = [], 12
        while data[pos]:
            size = data[pos]
            labels.append(data[pos + 1:pos + 1 + size].decode("ascii"))
            pos += 1 + size
        qtype = data[pos + 1:pos + 3]
        question = data[12:pos + 5]
        name = ".".join(labels).lower()
        if name == CHECK_NAME or blocked(name):
            ipv4 = qtype == b"\x00\x01"
            answer = (b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04"
                      + bytes([127, 0, 0, 1])) if ipv4 else b""
            reply = (data[:2] + b"\x81\x80\x00\x01"
                     + (b"\x00\x01" if ipv4 else b"\x00\x00")
                     + b"\x00\x00\x00\x00" + question + answer)
            sock.sendto(reply, addr)
            return
        for server in upstream_dns():
            out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            out.settimeout(3)
            try:
                out.sendto(data, (server, 53))
                sock.sendto(out.recv(4096), addr)
                return
            except OSError:
                continue
            finally:
                out.close()
    except Exception:
        pass


def start_server():
    global _server_started
    if _server_started:
        return
    _server_started = True
    threading.Thread(target=_listen, args=(80, False), daemon=True).start()
    threading.Thread(target=_listen, args=(443, True), daemon=True).start()


def _listen(port, tls):
    logged = False
    while True:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            server.bind(("127.0.0.1", port))
            server.listen(16)
            break
        except OSError:
            server.close()
            if not logged:
                logs.log_error(f"sites port {port}, пробуем снова")
                logged = True
            time.sleep(5)       # порт держит старая копия или другая программа
    _servers.append(server)
    base = None
    if tls:
        base = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)

        def pick(sock, name, _ctx):
            try:
                sock.context = _context(_site_of(name))
            except Exception:
                logs.log_error("sites cert")
        base.sni_callback = pick
        base.load_cert_chain(str(_default_pem()))
    while True:
        try:
            conn, _ = server.accept()
        except OSError:
            if server not in _servers:
                return              # закрыт stop_server
            continue
        threading.Thread(target=_serve, args=(conn, base),
                         daemon=True).start()


def stop_server():
    """Освободить порты (перед запуском обновлённой копии)."""
    global _server_started
    _server_started = False         # при откате sync запустит снова
    while _servers:
        try:
            _servers.pop().close()
        except OSError:
            pass


def _default_pem():
    _context("localhost")
    return CERT_DIR / ("site-" + hashlib.sha1(b"localhost").hexdigest()
                       + ".pem")


def _serve(conn, base):
    try:
        conn.settimeout(10)
        if base is not None:
            conn = base.wrap_socket(conn, server_side=True)
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        host = ""
        for line in data.decode("latin-1").split("\r\n")[1:]:
            if line.lower().startswith("host:"):
                host = line[5:].strip().split(":")[0]
        site = _site_of(host)
        head, _, rest = data.partition(b"\r\n\r\n")
        path = (head.split(b" ", 2)[1:2] or [b"/"])[0].decode("latin-1")
        kind, body = "text/html", None
        if path.startswith("/pcroomguard/request"):
            length = re.search(rb"(?i)content-length:\s*(\d+)", head)
            need = min(int(length.group(1)), 4096) if length else 0
            while len(rest) < need:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                rest += chunk
            reason = urllib.parse.parse_qs(rest.decode("utf-8", "replace"))
            reason = (reason.get("reason") or [""])[0].strip()
            rid = new_request(site, reason) if state.S.get(
                REQUESTS_ON, "0") == "1" else 0
            kind, body = "application/json", json.dumps({"id": rid})
        elif path.startswith("/pcroomguard/status"):
            rid = urllib.parse.parse_qs(path.partition("?")[2]).get("id")
            req = request_state(int(rid[0])) if rid and rid[0].isdigit() \
                else None
            kind, body = "application/json", json.dumps(
                {"state": req["state"] if req else "none",
                 "until": time.strftime("%H:%M", time.localtime(
                     req["until"])) if req and req["until"] else ""})
        else:
            if not path.startswith("/favicon"):
                attempts.put(site)
            body = page(site)
        body = body.encode("utf-8")
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: " + kind.encode()
                     + b"; charset=utf-8\r\nCache-Control: no-store\r\n"
                     b"Connection: close\r\nContent-Length: "
                     + str(len(body)).encode() + b"\r\n\r\n" + body)
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


PAGE = """<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Сайт заблокирован</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f1318;color:#e8ecf1;
font-family:"Segoe UI",Arial,sans-serif;padding:24px}
.card{width:100%;max-width:620px;background:#1b2129;border:1px solid #2b3440;
border-radius:14px;padding:36px 40px}
.top{display:flex;align-items:center;gap:14px;color:#8b96a5;font-size:15px}
.shield{width:42px;height:48px;flex:none}
h1{margin:22px 0 14px;font-size:32px;color:%COLOR%}
.site{display:inline-block;background:#0b0e12;border:1px solid #2b3440;
border-radius:8px;padding:8px 14px;font-size:18px;font-weight:600;
word-break:break-all}
.cat{display:inline-block;margin-left:8px;font-size:13px;color:%COLOR%;
border:1px solid %COLOR%;border-radius:20px;padding:3px 10px}
p{font-size:17px;line-height:1.55;margin:18px 0 0}
.muted{color:#8b96a5;font-size:14px}
.box{margin-top:24px;padding-top:20px;border-top:1px solid #2b3440}
textarea{width:100%;min-height:70px;background:#0b0e12;color:#e8ecf1;
border:1px solid #2b3440;border-radius:8px;padding:10px;font:inherit;
font-size:15px;resize:vertical}
button{margin-top:10px;background:#2fbf8f;color:#0b0e12;border:0;
border-radius:8px;padding:10px 18px;font-size:15px;font-weight:600;
cursor:pointer}
button:disabled{opacity:.5;cursor:default}
.foot{margin-top:26px;color:#5f6b7a;font-size:13px}
.verdict{margin-top:14px;border-radius:12px;padding:18px 20px;
font-size:22px;font-weight:700;line-height:1.35}
.verdict small{display:block;font-size:15px;font-weight:400;margin-top:6px}
.no{background:#3a1715;color:#ff8a80;border:2px solid #e5534b}
.yes{background:#0f3328;color:#7ee2bd;border:2px solid #2fbf8f}
</style></head><body><div class="card">
<div class="top"><svg class="shield" viewBox="6 2 88 96"><path
d="M46 4Q50 2 54 4L88 16Q92 17 92 23V45Q92 79 53 96Q50 98 47 96
Q8 79 8 45V23Q8 17 12 16Z" fill="%COLOR%"/>
<path d="M37 48V36a13 13 0 0 1 26 0v12" stroke="#fff" stroke-width="6.5"
fill="none"/><rect x="29" y="44" width="42" height="25" rx="5" fill="#fff"/>
<path d="M50 54v6" stroke="%COLOR%" stroke-width="5" stroke-linecap="round"/></svg><div>%TITLE%</div></div>
<h1>Сайт заблокирован</h1>
<div><span class="site">%SITE%</span>%CATEGORY%</div>
<p>%TEXT%</p>
%EXTRA%
%REQUEST%
<div class="foot">%FOOT%</div>
</div>
<script>
var wait = %REDIRECT_SEC%, url = "%REDIRECT_URL%";
if (url) {
  var el = document.getElementById("redirect");
  var tick = function () {
    if (wait <= 0) { location.href = url; return; }
    el.textContent = "Переход на " + url + " через " + wait + " с.";
    wait--; setTimeout(tick, 1000);
  };
  tick();
}
function ask() {
  var reason = document.getElementById("reason").value.trim();
  var btn = document.getElementById("send"), out = document.getElementById("answer");
  if (!reason) { out.textContent = "Напишите, зачем нужен сайт."; return; }
  btn.disabled = true;
  fetch("/pcroomguard/request", {method: "POST",
    headers: {"Content-Type": "application/x-www-form-urlencoded"},
    body: "reason=" + encodeURIComponent(reason)})
  .then(function (r) { return r.json(); })
  .then(function (d) {
    if (!d.id) { out.textContent = "Запросы выключены."; return; }
    out.textContent = "Запрос отправлен. Ждите ответа администратора...";
    var poll = function () {
      fetch("/pcroomguard/status?id=" + d.id).then(function (r) {
        return r.json(); }).then(function (s) {
        if (s.state == "allowed") {
          out.className = "verdict yes";
          out.innerHTML = "Доступ разрешён до " + s.until
            + "<small>Страница откроется через несколько секунд.</small>";
          setTimeout(function () { location.reload(); }, 5000);
        } else if (s.state == "denied") {
          out.className = "verdict no";
          out.innerHTML = "Администратор отказал в доступе"
            + "<small>Сайт остаётся заблокированным.</small>";
          document.getElementById("reason").style.display = "none";
          btn.style.display = "none";
        } else { setTimeout(poll, 2000); }
      });
    };
    poll();
  });
}
</script></body></html>"""


def page(site):
    rule, category = rule_of(site)
    color = COLORS.get(state.S.get(PAGE_COLOR, "red"), COLORS["red"])
    text = (category_text(category) or state.S.get(TEXT, "")
            or DEFAULT_TEXT)
    extra = []
    count = attempts_today()
    if count:
        limit = state.S.get(ATTEMPT_LIMIT, "0")
        line = f"Попыток открыть запрещённые сайты сегодня: {count}"
        if limit.isdigit() and int(limit) and count < int(limit):
            line += (f". После {limit} компьютер будет заблокирован")
        extra.append(f'<p class="muted">{html.escape(line)}.</p>')
    end = schedule_end()
    if end:
        extra.append(f'<p class="muted">Ограничение действует до '
                     f'{html.escape(end)}.</p>')
    url = state.S.get(REDIRECT_URL, "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    if url:
        extra.append('<p class="muted" id="redirect"></p>')
    request = ""
    if state.S.get(REQUESTS_ON, "0") == "1":
        request = ('<div class="box"><div class="muted">Сайт нужен для '
                   'занятия? Попросите доступ у администратора:</div>'
                   '<textarea id="reason" maxlength="200" placeholder='
                   '"Например: видео для доклада"></textarea>'
                   '<button id="send" onclick="ask()">Попросить доступ'
                   '</button><p class="muted" id="answer"></p></div>')
    foot = " - ".join(x for x in (socket.gethostname(), activity._user or "",
                                  time.strftime("%d.%m.%Y %H:%M")) if x)
    sec = state.S.get(REDIRECT_SEC, "5")
    values = {
        "%COLOR%": color,
        "%TITLE%": html.escape(state.S.get(PAGE_TITLE, "") or "PCROOMGUARD"),
        "%SITE%": html.escape(site),
        "%CATEGORY%": (f'<span class="cat">{html.escape(category)}</span>'
                       if category else ""),
        "%TEXT%": html.escape(text),
        "%EXTRA%": "".join(extra),
        "%REQUEST%": request,
        "%FOOT%": html.escape(foot),
        "%REDIRECT_SEC%": sec if sec.isdigit() else "5",
        "%REDIRECT_URL%": html.escape(url).replace('"', "&quot;"),
    }
    result = PAGE
    for key, value in values.items():
        result = result.replace(key, value)
    return result


CATEGORY_TEXTS = "site_category_texts"
REQUESTS_ON = "site_requests"
REDIRECT_URL = "site_redirect_url"
REDIRECT_SEC = "site_redirect_sec"
ATTEMPT_LIMIT = "site_attempt_limit"
SCHEDULE = "site_schedule"
PAGE_TITLE = "site_page_title"
PAGE_COLOR = "site_page_color"
COLORS = {"red": "#e5534b", "blue": "#3b82d6", "gray": "#8b96a5"}

_lock = threading.Lock()
_requests = {}              # id -> {"site", "reason", "ts", "state", "until"}
_next_id = [1]
_granted = {}               # сайт -> до какого времени разрешён
_counted = {}               # сайт -> когда засчитана попытка
_had_grants = [False]


def parse_lines(text):
    """[(сайт, категория)]."""
    result, seen, category = [], set(), ""
    for line in text.splitlines():
        body, _, comment = line.partition("#")
        words = [w for w in re.split(r"[\s,;]+", body) if w]
        if not words:
            if comment.strip():
                category = comment.strip()
            continue
        for word in words:
            site, wild = _clean(word)
            item = ("*." if wild else "") + site
            if site and item not in seen:
                seen.add(item)
                result.append((item, comment.strip() or category))
    return result


def join_lines(items):
    return "\n".join(f"{s} # {c}" if c else s for s, c in items)


def rule_of(name):
    """(правило, категория)."""
    name = name.lower().rstrip(".")
    for item, category in parse_lines(state.S.get(SITES, "")):
        site = item[2:] if item.startswith("*.") else item
        if name == site or name.endswith("." + site):
            return site, category
    return name, ""


def category_text(category):
    for line in state.S.get(CATEGORY_TEXTS, "").splitlines():
        key, _, text = line.partition(":")
        if category and key.strip().lower() == category.lower():
            return text.strip()
    return ""


def granted_sites():
    now = time.time()
    return [s for s, until in list(_granted.items()) if until > now]


def in_schedule():
    """Пусто - всегда, иначе "08:00-15:00"."""
    text = state.S.get(SCHEDULE, "").strip()
    if not text:
        return True
    now = time.strftime("%H:%M")
    for part in text.split(","):
        start, _, end = part.strip().partition("-")
        if start.strip() <= now < end.strip():
            return True
    return False


def schedule_end():
    text = state.S.get(SCHEDULE, "").strip()
    now = time.strftime("%H:%M")
    for part in text.split(","):
        start, _, end = part.strip().partition("-")
        if start.strip() <= now < end.strip():
            return end.strip()
    return ""


def count_attempt(site):
    """Попытки за сегодня. Возвращает число."""
    today = time.strftime("%Y-%m-%d")
    day, _, count = state.S.get("site_attempts", "").partition("|")
    count = int(count) + 1 if day == today and count.isdigit() else 1
    state.S.set("site_attempts", f"{today}|{count}")
    return count


def attempts_today():
    day, _, count = state.S.get("site_attempts", "").partition("|")
    return int(count) if day == time.strftime("%Y-%m-%d") and \
        count.isdigit() else 0


def new_request(site, reason):
    with _lock:
        rid = _next_id[0]
        _next_id[0] += 1
        _requests[rid] = {"site": site, "reason": reason[:200],
                          "ts": time.time(), "state": "wait", "until": 0}
    from src.common import network
    network.alert_admin("request", f"просит доступ к {site}")
    return rid


def request_state(rid):
    with _lock:
        req = _requests.get(rid)
        return dict(req) if req else None


def pending():
    """Для ПК администратора: ждущие ответа запросы."""
    with _lock:
        return [[rid, r["site"], r["reason"]] for rid, r in _requests.items()
                if r["state"] == "wait" and time.time() - r["ts"] < 3600]


def answer(rid, minutes):
    """minutes > 0 - разрешить на столько минут, 0 - отказать."""
    with _lock:
        req = _requests.get(rid)
        if not req:
            return False
        if minutes > 0:
            site, _ = rule_of(req["site"])
            # Зону целиком (io) не открываем - только сам адрес
            target = site if "." in site else req["site"]
            _granted[target] = time.time() + minutes * 60
            req["state"], req["until"] = "allowed", _granted[target]
        else:
            req["state"] = "denied"
    activity.add("site", ("Разрешён" if minutes > 0 else "Отклонён")
                 + f" запрос доступа: {req['site']}"
                 + (f" на {minutes} мин" if minutes > 0 else ""))
    # Ответ и отдельным окном: вкладку могли уже закрыть
    from src.student import tools
    until = time.strftime("%H:%M", time.localtime(req["until"]))         if minutes > 0 else ""
    tools.verdict(req["site"], minutes > 0, until)
    sync()
    return True
