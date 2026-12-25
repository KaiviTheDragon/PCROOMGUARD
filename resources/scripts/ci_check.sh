#!/usr/bin/env bash
# Проверка в GitHub Actions: при неудаче текст ошибок виден на странице сборки.
log="$RUNNER_TEMP/check.log"
python "$@" 2>&1 | tee "$log"
code=${PIPESTATUS[0]}
if [ "$code" -ne 0 ]; then
  # Не больше 8 аннотаций по 3000 знаков: у GitHub есть ограничения
  python - "$log" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
parts = re.split(r"\n={20,}\n", text)
for part in (parts[1:] or parts)[:8]:
    message = part[-3000:].replace("%", "%25").replace("\r", "")
    print("::error::" + message.replace("\n", "%0A"))
PY
fi
exit "$code"
