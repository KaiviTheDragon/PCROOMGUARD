"""Сеть класса.

protocol  - ключ класса, шифрование и проверка сообщений
tasks     - очереди между сетевыми потоками и главным потоком
firewall  - правила брандмауэра
server    - ученик: ответы на поиск и выполнение команд
alerts    - срочные события ученика для администратора
discovery - администратор: поиск ПК
client    - администратор: команды
updates   - передача обновления (обе стороны)

Порты, формат пакетов и порядок обмена менять нельзя: по ним программа
администратора обновляет учеников прошлых версий. Новые возможности -
новой командой, её наличие видно в "capabilities" ответа на поиск.
"""

from src.common.network.alerts import alert_admin, start_alerts
from src.common.network.client import (
    CommandSession, connect, send_command, send_many,
)
from src.common.network.discovery import Monitor, discover, is_local
from src.common.network.firewall import close_firewall
from src.common.network.protocol import class_key, new_class_key, supports
from src.common.network.server import (
    get_snapshot, handlers, set_snapshot, start, stop, stream_handlers,
    thread_handlers,
)
from src.common.network.tasks import (
    AsyncTask, call_in_main, process_queues, pump, run_async,
    run_in_main_async, ui_queue,
)
from src.common.network.updates import (
    TransferCancelled, UpdateUnconfirmed, send_update, update_handlers,
)

__all__ = [
    "AsyncTask", "CommandSession", "Monitor", "TransferCancelled",
    "UpdateUnconfirmed", "alert_admin", "call_in_main", "class_key",
    "close_firewall", "connect", "discover", "get_snapshot", "handlers",
    "is_local", "new_class_key", "process_queues", "pump", "run_async",
    "run_in_main_async", "send_command", "send_many", "send_update",
    "set_snapshot", "start", "start_alerts", "stop", "stream_handlers",
    "supports", "thread_handlers", "ui_queue", "update_handlers",
]
