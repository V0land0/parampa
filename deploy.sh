#!/usr/bin/env bash
# Обновить сайт из GitHub: забрать код, проверить и перезапустить.
# Запуск на сервере: ~/grocery/deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
before=$(git rev-parse --short HEAD)
git pull --ff-only
after=$(git rev-parse --short HEAD)
if [ "$before" = "$after" ]; then
  echo "Новых изменений нет ($after)."
else
  echo "Обновлено: $before → $after"
  git log --oneline "$before..$after"
fi
source venv/bin/activate
python -m py_compile *.py
python test_parsers.py > /dev/null && echo "Проверка разбора страниц: ok"
systemctl restart grocery-web
sleep 2
systemctl is-active --quiet grocery-web && echo "Сайт перезапущен: работает" || { echo "САЙТ НЕ ЗАПУСТИЛСЯ:"; journalctl -u grocery-web -n 30 --no-pager; exit 1; }
