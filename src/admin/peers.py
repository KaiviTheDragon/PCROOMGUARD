"""Реестр ПК класса. ПК узнаётся по постоянному ID, IP - лишь его текущий
адрес. Только из главного потока."""

import json
import re
import socket
import time

from src.common import network, state

SETTING = "class_known"
MISS_LIMIT = 4              # столько поисков подряд без ответа - "пропал"
NAMELESS_LIMIT = 10         # столько пустых ответов подряд - показать как есть
MERGE_KEEP_SEC = 2          # ответ на команду новее ответов идущего поиска
_IPV4 = re.compile(r"\d+\.\d+\.\d+\.\d+")

computers = []              # [(ip, состояние)] - в сети, по имени
_misses = {}                # ID -> поисков подряд без ответа
_nameless = {}              # ip -> пустых ответов подряд
_merged_at = {}             # ip -> когда состояние получено командой


def peer_id(ip, info):
    """У программ до 3.1 нет ID."""
    return info.get("device_id") or "legacy:" + ip


def name_key(name):
    """Порядок "ПК-2", "ПК-10", а не наоборот."""
    parts = re.split(r"(\d+)", (name or "").lower())
    return tuple(int(part) if i % 2 else part
                 for i, part in enumerate(parts))


def _name(info):
    return (info.get("name") or "").lower()


def info_of(ip):
    return dict(computers).get(ip, {})


def name_of(ip):
    return info_of(ip).get("name", ip)


def identity_at(ip):
    return next((peer_id(addr, info) for addr, info in computers
                 if addr == ip), None)


def address_of(identity):
    return next((ip for ip, info in computers
                 if peer_id(ip, info) == identity), None)


def others():
    """Адреса ПК в сети, кроме этого."""
    me = socket.gethostname()
    return [ip for ip, info in computers if info.get("name") != me]


def compatible(ips, command=None):
    """Совместимость протокола не зависит от номера версии exe."""
    infos = dict(computers)
    return [ip for ip in ips if network.supports(infos.get(ip, {}), command)]


def protection_state(info):
    """'on', 'part' или 'off'."""
    mode_on = info.get("mode") == "protection"
    usb_on = bool(info.get("guard"))
    if mode_on and usb_on:
        return "on"
    return "part" if mode_on or usb_on else "off"


def observe(found):
    """Учесть все ответы одного поиска. Возвращает прежний список."""
    global computers
    previous = computers
    addresses = {peer_id(ip, info): ip for ip, info in previous}
    answers = {}
    for ip, info in found:
        info = _named(ip, info)
        if info is not None:
            answers.setdefault(peer_id(ip, info), {})[ip] = info
    online = []
    for identity, by_ip in answers.items():
        ip = _choose_address(by_ip, addresses.get(identity))
        online.append((ip, by_ip[ip]))
        _misses.pop(identity, None)
    online += _silent(previous, online)
    computers = sorted(online, key=lambda item: (name_key(item[1].get("name")),
                                                 item[0]))
    _remember(computers)
    return previous


def _named(ip, info):
    """Состояние с именем или None. Ученики до 3.3 сразу после запуска
    отвечают пустым состоянием: это не новый ПК, имя придёт позже."""
    known = info_of(ip)
    if info.get("name"):
        _nameless.pop(ip, None)
        merged = _merged_at.pop(ip, None)
        if (merged is not None and known.get("name") == info["name"]
                and time.monotonic() - merged < MERGE_KEEP_SEC):
            return known            # поиск начался раньше команды
        return info
    if known:
        return known
    _nameless[ip] = _nameless.get(ip, 0) + 1
    if _nameless[ip] < NAMELESS_LIMIT:
        return None
    return dict(info, name=f"Без имени ({ip})", unnamed=True)


def _choose_address(by_ip, current):
    """ПК с двумя сетевыми картами отвечает с двух адресов. Прежний адрес
    не меняется, пока отвечает, иначе лучше адрес из сети этого ПК."""
    if current in by_ip:
        return current
    return min(by_ip, key=lambda ip: (not network.is_local(ip), ip))


def _silent(previous, online):
    """Промолчавшие недавно: связь пропадает и на секунду, ПК остаётся в
    списке с прошлым состоянием."""
    ids = {peer_id(ip, info) for ip, info in online}
    names = {_name(info) for _, info in online}
    addresses = {ip for ip, _ in online}
    kept = []
    for ip, info in previous:
        identity = peer_id(ip, info)
        if identity in ids:
            continue
        _misses[identity] = _misses.get(identity, 0) + 1
        if (_misses[identity] < MISS_LIMIT and ip not in addresses
                and _name(info) not in names):
            kept.append((ip, info))
        else:
            _misses.pop(identity)
    return kept


def touch(ip):
    """ПК точно на связи: ответил на команду или передаёт экран."""
    _misses.pop(identity_at(ip), None)


def merge(ip, status):
    """Новое состояние из ответа на команду."""
    global computers
    computers = [(addr, dict(info, **status) if addr == ip else info)
                 for addr, info in computers]
    _merged_at[ip] = time.monotonic()


def reset():
    computers.clear()
    _misses.clear()
    _nameless.clear()
    _merged_at.clear()


def known_records():
    """{ID: запись}; старый формат по IP переводится при чтении."""
    try:
        raw = json.loads(state.S.get(SETTING, "") or "{}")
    except ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, value in raw.items():
        if not isinstance(value, dict) or _nameless_record(value):
            continue
        record = dict(value)
        legacy = key.startswith("legacy:")
        identity = record.get("device_id") or (key if legacy
                                               else "legacy:" + key)
        record.setdefault("ip", key[7:] if legacy else key)
        record["id"] = identity
        result[identity] = record
    return _one_per_name(result)


def _nameless_record(record):
    """До 3.3 пустой ответ сохранялся как отдельный ПК с IP вместо имени."""
    name = record.get("name") or ""
    return not name or bool(_IPV4.fullmatch(name))


def _one_per_name(records):
    """Один ПК - одна запись. Имя Windows в классе не повторяется, поэтому
    записи с одним именем (ПК переустановлен и получил новый ID) сливаются
    в самую свежую."""
    best = {}
    for record in records.values():
        other = best.get(_name(record))
        if other is None or record.get("last", 0) >= other.get("last", 0):
            best[_name(record)] = record
    return {record["id"]: record for record in best.values()}


def _save(records):
    state.S.set(SETTING, json.dumps(records, sort_keys=True))


def _remember(found):
    saved = known_records()
    minute = int(time.time()) // 60 * 60
    for ip, info in found:
        if info.get("unnamed") or _misses.get(peer_id(ip, info)):
            continue
        identity, name = peer_id(ip, info), _name(info)
        record = saved.get(identity, {})
        for other in [key for key, value in saved.items()
                      if key != identity and name and _name(value) == name]:
            record = dict(saved.pop(other), **record)   # тот же ПК, новый ID
        saved[identity] = dict(
            record, id=identity, ip=ip, name=info.get("name", ip),
            device_id=info.get("device_id", ""), last=minute,
            protected=protection_state(info) == "on")
    _save(saved)


def missing():
    """[(ip, запись)] - известные, но не на связи, по имени."""
    online = {peer_id(ip, info) for ip, info in computers}
    names = {_name(info) for _, info in computers}
    return sorted(((record.get("ip", ""), record)
                   for identity, record in known_records().items()
                   if identity not in online and _name(record) not in names),
                  key=lambda item: name_key(item[1].get("name")))


def forget(identity):
    saved = known_records()
    saved.pop(identity, None)
    _save(saved)


def addresses():
    """Все известные адреса - для поиска в обход потерянной рассылки."""
    known = {record.get("ip") for record in known_records().values()}
    return tuple((known | {ip for ip, _ in computers}) - {None, ""})
