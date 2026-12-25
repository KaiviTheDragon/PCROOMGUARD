"""Запуск программы: python main_admin.py."""

from src.common.app import main
from src.common.config import ROLE_ADMIN

if __name__ == "__main__":
    main(ROLE_ADMIN)
