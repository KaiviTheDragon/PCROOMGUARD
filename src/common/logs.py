"""Журнал ошибок."""

import time
import traceback

from src.common.config import DATA_DIR, LOG_MAX, LOG_PATH


def log_error(where):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX:
            LOG_PATH.unlink()
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{where}]\n"
                    f"{traceback.format_exc()}\n")
    except Exception:
        pass
