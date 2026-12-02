#!/usr/bin/env bash
# Проверка установки MusicMAI: импорт модулей, все автотесты, сводка по вашим данным (данные не меняются).
set -eo pipefail
cd "$(dirname "$0")"
echo "== $(python3 --version)"
python3 -c "import agents, app, server, services; print('импорт модулей: OK')"
python3 test_checks.py 2>&1 | tail -4
python3 test_web.py 2>&1 | tail -4
python3 - <<'PY'
import app
print(f"каталог: {len(app.load_tracks())} треков | моя музыка: {len(app.load_library())} | сохранённых волн: {len(app.load_saved())}")
PY
find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
echo "Готово. Запуск: python3 server.py  ->  http://127.0.0.1:8000"
