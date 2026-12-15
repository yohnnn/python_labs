# Лог проверки релиза другим студентом

15 декабря 2026 г. студент запустил релиз `release-1.0` по инструкции в чистой копии проекта.

## Выполненные команды

`$bundle` — путь к Git-бандлу, `$run` — временная папка.

```bash
git clone --branch release-1.0 "$bundle" "$run/repo"
cd "$run/repo"
git rev-parse HEAD
git status --short
uv venv --seed "$run/venv"
uv pip install --python "$run/venv/bin/python" -c constraints.txt '.[test]'
export PATH="$run/venv/bin:$PATH"
python scripts/init_env.py
docker compose version
docker compose config -q
docker compose ps

# Временный PostgreSQL: initdb → pg_ctl start → createdb.
# Загрузить .env и указать эту базу в DATABASE_URL и TEST_DATABASE_URL.
alembic upgrade head
alembic check
python -m pip check
python -m unittest discover -s tests -q
DEMO_DELAY=1 uvicorn python_labs.backend.api:create_app --factory --workers 1 --no-access-log

# Во втором терминале, с тем же окружением:
python scripts/demo.py cancel
python scripts/demo.py analyze
python scripts/demo.py review  # needs_clarification
python scripts/demo.py review  # no_issue
# Перезапустить Uvicorn, не останавливая PostgreSQL:
python scripts/demo.py reports
python scripts/demo.py diagnostics
```

## Результат

- Тесты прошли.
- Работающее задание удалось отменить. Отдельное задание вернуло отчёт.
- После перезапуска API отчёт и два решения сохранились.
