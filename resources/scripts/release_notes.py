"""Заметки к релизу: версия из config.py, список изменений из CHANGELOG.md.

Запуск: python resources/scripts/release_notes.py <файл заметок>
Печатает номер версии. Без раздела этой версии в CHANGELOG.md - ошибка.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TEMPLATE = """## Что скачать

| Файл | Куда ставить |
|---|---|
| **PCROOMGUARD_Admin.exe** | Компьютер администратора |
| **PCROOMGUARD_Student.exe** | Компьютеры учеников |
| CHANGELOG.md | История всех версий |
| SHA256SUMS.txt | Контрольные суммы для проверки файлов |

Первый раз? [Гайд по установке]({guides}/install.md). Класс уже работает? \
[Гайд по обновлению]({guides}/update.md).

## Что нового в {version}

{changes}
"""
GUIDES = "https://github.com/KaiviTheDragon/PCROOMGUARD/blob/main/docs/guides"


def app_version():
    text = (ROOT / "src/common/config.py").read_text(encoding="utf-8")
    return re.search(r'^APP_VERSION = "([\d.]+)"', text, re.M).group(1)


def changes_of(version):
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)}\s*\n(.*?)(?=^## |\Z)", text,
                      re.M | re.S)
    if not found or not found.group(1).strip():
        sys.exit(f"В CHANGELOG.md нет раздела «## {version}»")
    return found.group(1).strip()


def main():
    version = app_version()
    notes = TEMPLATE.format(guides=GUIDES, version=version,
                            changes=changes_of(version))
    Path(sys.argv[1]).write_text(notes, encoding="utf-8")
    print(version)


if __name__ == "__main__":
    main()
