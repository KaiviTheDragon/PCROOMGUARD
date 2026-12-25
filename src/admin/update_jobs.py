"""Передача в три потока и подтверждение запуска новой версии. Пока одни ПК
перезапускаются, файл уже идёт следующим."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from src.common import network

VERIFY_SECONDS = 90
MAX_SENDING = 3             # больше - сеть класса и старые ПК не успевают
MAX_JOBS = 16


def verify(ip, version, identity, cancel, progress, timeout=VERIFY_SECONDS, interval=1):
    deadline = time.monotonic() + timeout
    last = 'ожидание запуска'
    rediscover_at = time.monotonic() + 5
    while time.monotonic() < deadline:
        if cancel.is_set():
            return 'unconfirmed', 'Ожидание отменено; установка могла завершиться'
        try:
            status = network.send_command(ip, 'status', timeout=3)
            if identity and status.get('device_id') != identity:
                return 'failed', 'По адресу отвечает другой компьютер'
            if status.get('version') == version:
                return 'confirmed', 'Новая версия запущена: ' + version
            details = status.get('update', {})
            if details.get('status') == 'rolled_back':
                return 'failed', 'Выполнен откат: ' + details.get('error', '')
            if details.get('status') in ('rollback_failed', 'failed'):
                return 'failed', 'Ошибка установки: ' + details.get('error', '')
            last = 'Сейчас запущена версия ' + str(status.get('version', '?'))
        except (OSError, RuntimeError, ValueError) as error:
            last = str(error)
        if identity and time.monotonic() >= rediscover_at:
            rediscover_at = time.monotonic()+5
            try:
                for address, info in network.discover(wait=0.2):
                    if info.get('device_id') == identity:
                        ip = address
                        break
            except (OSError, RuntimeError):
                pass
        progress('restarting', 100, last)
        cancel.wait(interval)
    return 'unconfirmed', 'Запуск новой версии не подтверждён: ' + last


def run(path, version, sha256, signature, peers, progress, cancel, allow_legacy=False,
        verify_seconds=VERIFY_SECONDS):
    """peers: [(ip, status)]. Повторная попытка сначала проверяет версию."""
    sending = threading.Semaphore(MAX_SENDING)

    def one(item):
        ip, info = item
        identity = info.get('device_id')
        legacy = not network.supports(info)
        update_progress = lambda stage, percent=0, message='': progress(ip, stage, percent, message)
        if cancel.is_set():
            return ip, 'cancelled', 'Отменено до передачи'
        if legacy and not allow_legacy:
            return ip, 'failed', 'Для старой версии не разрешена открытая передача первого обновления'
        try:
            if not legacy:
                try:
                    existing = network.send_command(ip, 'status', timeout=3)
                    if identity and existing.get('device_id') != identity:
                        return ip, 'failed', 'По адресу отвечает другой компьютер'
                    if existing.get('version') == version:
                        return ip, 'confirmed', 'Нужная версия уже запущена'
                except (OSError, RuntimeError, ValueError):
                    pass
            try:
                with sending:
                    network.send_update(ip, path, version, sha256, signature, legacy=legacy,
                                        progress=update_progress, cancel=cancel)
            except network.UpdateUnconfirmed:
                pass  # файл уже отправлен: проверяем запуск, не отправляем повторно
            update_progress('restarting', 100, 'Ожидание новой версии')
            state, message = verify(ip, version, identity, cancel, update_progress, timeout=verify_seconds)
            return ip, state, message
        except network.TransferCancelled as error:
            return ip, 'cancelled', str(error)
        except Exception as error:
            return ip, 'failed', str(error)

    def report(item):
        result = one(item)
        progress(result[0], result[1], 100 if result[1] == 'confirmed' else 0, result[2])
        return result

    with ThreadPoolExecutor(max_workers=min(MAX_JOBS, max(1, len(peers)))) as pool:
        return list(pool.map(report, peers))
