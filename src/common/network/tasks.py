"""Обмен между сетевыми потоками и главным потоком (интерфейс, SQLite)."""

import queue
import threading
import time

from src.common import logs, state

PUMP_MS = 15
SLICE_SEC = 0.008           # сколько за раз занимать главный поток
WORKERS = 16

main_queue = queue.Queue()
ui_queue = queue.Queue()    # (функция, результат) фоновых операций


def run_in_main_async(func):
    """Выполнить в главном потоке, не дожидаясь."""
    main_queue.put(func)


def call_in_main(func, what, timeout=10):
    """Выполнить в главном потоке и дождаться: (удалось, результат)."""
    done = threading.Event()
    box = {}
    lock = threading.Lock()
    deadline = time.monotonic() + timeout
    phase = ["pending"]

    def job():
        with lock:
            if phase[0] == "cancelled" or time.monotonic() >= deadline:
                phase[0] = "cancelled"
                box["result"] = (False, "команда отменена до выполнения")
                done.set()
                return
            phase[0] = "running"
        try:
            box["result"] = (True, func())
        except Exception as error:
            logs.log_error("command " + what)
            box["result"] = (False, str(error))
        finally:
            with lock:
                phase[0] = "finished"
                done.set()

    main_queue.put(job)
    if not done.wait(timeout):
        with lock:
            if phase[0] == "finished":
                return box["result"]
            if phase[0] == "pending":
                phase[0] = "cancelled"
                return False, ("команда отменена: время ожидания истекло "
                               "до выполнения")
        return False, ("команда уже выполняется; проверьте состояние ПК "
                       "перед повтором")
    return box["result"]


def pump():
    """Ответы сети - без ожидания общего такта."""
    process_queues()
    state.root.after(PUMP_MS, pump)


def process_queues():
    deadline = time.monotonic() + SLICE_SEC
    while time.monotonic() < deadline:
        try:
            job = main_queue.get_nowait()
        except queue.Empty:
            break
        try:
            job()
        except Exception:           # ошибка одной задачи не останавливает pump
            logs.log_error("main queue")
    deadline = time.monotonic() + SLICE_SEC
    while time.monotonic() < deadline:
        try:
            callback, result = ui_queue.get_nowait()
        except queue.Empty:
            break
        try:
            callback(result)
        except Exception:
            logs.log_error("network callback")


class AsyncTask:
    def __init__(self, func, callback):
        self.func, self.callback = func, callback
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def run(self):
        if self.cancelled.is_set():
            return
        try:
            result = (True, self.func())
        except Exception as error:
            result = (False, str(error))

        def deliver(value):
            if not self.cancelled.is_set():
                self.callback(value)
        if not self.cancelled.is_set():
            ui_queue.put((deliver, result))


_work = queue.Queue(maxsize=128)
_workers_lock = threading.Lock()
_workers_started = False


def _worker():
    while True:
        task = _work.get()
        try:
            task.run()
        finally:
            _work.task_done()


def run_async(func, callback):
    """Ограниченный пул daemon-потоков; callback((удалось, результат)) - в
    главном потоке. Отмена задачи подавляет устаревший ответ."""
    global _workers_started
    with _workers_lock:
        if not _workers_started:
            for number in range(WORKERS):
                threading.Thread(target=_worker, daemon=True,
                                 name=f"network-work-{number}").start()
            _workers_started = True
    task = AsyncTask(func, callback)
    try:
        _work.put_nowait(task)
    except queue.Full:
        ui_queue.put((callback, (False, "очередь занята; дождитесь текущих "
                                        "операций")))
    return task
