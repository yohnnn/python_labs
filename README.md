# python_labs

Учебная система приёма и анализа лабораторных работ. Траектория **Backend**.
Работы выполняются последовательно в одном пакете, а не в разных копиях проекта.
Код студентов никогда не исполняется.

## ЛР 4. Релиз 1.0: быстрый запуск

Итоговый срез доступен по тегам `lab-4` и `release-1.0`.
[Схема, повторы, отказы и результаты](reports/lab-4.md) ·
[Проверка другим студентом или преподавателем](reports/peer-check.md).

Нужны Docker с Compose v2, Python 3 для создания локальных секретов и свободный
порт 8000. При первой сборке требуется сеть. Выполняйте из корня проекта.
**Не запускайте второй экземпляр API на той же БД.**

```bash
python3 scripts/init_env.py           # один раз, если .env ещё нет
docker compose config -q             # без вывода секретов
DEMO_DELAY=2 docker compose up --build --wait
docker compose ps
docker compose exec -T api alembic current
docker compose exec -T api alembic check
docker compose exec -T api sh -ec 'TEST_DATABASE_URL="$DATABASE_URL" python -m unittest discover -s tests -q'
```

Compose поднимает PostgreSQL 17 с постоянным томом и API. Приложение выполняет
миграции и запускает один Uvicorn с пулом из трёх потребителей. Ожидается
`0002_release (head)` и 51 тест без пропусков. Проверки:
[процесс жив](http://127.0.0.1:8000/live), [готов к работе](http://127.0.0.1:8000/ready),
[Swagger](http://127.0.0.1:8000/docs). Локальный запуск без Compose описан
в разделах установки и ЛР 3 ниже. Секреты и параметры перечислены в
[.env.example](.env.example).

### Сквозной сценарий

```bash
docker compose exec -T api python scripts/demo.py cancel
docker compose exec -T api python scripts/demo.py analyze
docker compose exec api python scripts/demo.py review
docker compose exec api python scripts/demo.py review
docker compose exec -T api python scripts/demo.py reports
docker compose exec -T api python scripts/demo.py diagnostics
```

1. Студент `u2` отправляет пример `s2` вместе с AI-декларацией. Отменяется
   только первая проверка. Вторая находит разрешённый шаблон на строке 3.
2. Команда `review` в роли преподавателя `t1` показывает исходник и последний
   отчёт. Решение и обоснование вводятся вручную. Например, сначала выберите
   `needs_clarification` и уточните роль ИИ, затем `no_issue` с пояснением.
   Для `policy_violation` нужен непустой текст причины.
3. Студент видит оба решения в `decisions`, но не служебный ID преподавателя.
   Преподаватель видит сводку только для своего задания. Без Docker те же
   команды начинаются с `python scripts/demo.py` после настройки окружения.

### Аварийный перезапуск на отдельном учебном стенде

Следующие команды намеренно прерывают только контейнер API этого проекта.
Сначала убедитесь, что на стенде нет чужих заданий.

```bash
DEMO_DELAY=8 JOB_TIMEOUT=15 docker compose up -d --wait api
docker compose exec -T api python scripts/demo.py start && docker compose kill -s SIGKILL api
docker compose up -d --wait api
# Вместо JOB_ID подставьте значение после «job:» из вывода start.
docker compose exec -T api python scripts/demo.py attempts --job-id JOB_ID
docker compose exec -T api python scripts/demo.py reports
```

Дождитесь `succeeded` во второй попытке. У предыдущей останется
`failed/interrupted`, а для этого `job_id` будет один отчёт. Второе окно
сбоя (после сохранения, но до возврата результата) проверяется отдельно в
`tests/backend/test_recovery.py`. Остановить сервисы без удаления тома:
`docker compose down`. Для повторного запуска используйте тот же `.env`.

## Установка и проверка

Нужны Python 3.11+ и pip; релиз проверен на 3.12. Команды запускаются из корня репозитория.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -c constraints.txt -e ".[test]"
python -m unittest discover -s tests -v
```

В PowerShell активировать окружение можно через `.venv\Scripts\Activate.ps1`. Вместо
`python-labs` работает `python -m python_labs`. Тесты используют стандартный unittest.
Без `TEST_DATABASE_URL` интеграционные тесты PostgreSQL будут пропущены.

## ЛР 1. Приём и расширяемые анализаторы

```bash
python-labs import data/submissions.jsonl
python-labs analyze data/submissions.jsonl --config data/assignments.json
python-labs analyze data/submissions.jsonl --analyzer template
python experiments/bench_intake.py
```

Первый вызов вернёт `{"accepted": 3, "duplicate": 0, "errors": []}`. Второй сформирует
шесть отчётов: по одному от каждого включённого анализатора на каждую сдачу.
Репозиторий живёт только внутри процесса. Команда `analyze` сама принимает файл перед анализом.

Пример **намеренно неуспешного** импорта:

```bash
python-labs import data/invalid_submissions.jsonl
```

На строке 2 дубликат, на строке 3 конфликт, на строке 4 испорченный JSON.
Несмотря на ошибки, строка 10 принимается. Итого 2 принятые сдачи, 1 дубликат и 7 ошибок.
Коды выхода: 0 — успех, 1 — есть ошибки отдельных записей, 2 — неверные аргументы,
проблема с файлом или конфигурацией.

### Защита: третий анализатор

В копии `data/assignments.json` добавьте имя в список:

```json
"analyzers": ["length", "template", "ai-declaration"]
```

Затем передайте путь к копии через `--config` и укажите `--analyzer ai-declaration`.
Центральный сервис менять не нужно. Чтобы добавить собственный класс, реализуйте
`Analyzer` и передайте фабрику `build_app(path, plugins={"my-check": MyAnalyzer})`.
[Отчёт по ЛР 1](reports/lab-1.md) описывает контракт, измерения и ограничения.
[Использование ИИ](AI_USAGE.md).

## ЛР 2. Сходство

```bash
python-labs compare data/corpus/submissions.jsonl even-a-base --top-k 3 --assignment-id even
python-labs compare data/corpus/submissions.jsonl even-a-base --with even-a-copy
python-labs compare data/corpus/submissions.jsonl scale-a-base --with scale-b-base
python experiments/make_corpus.py
```

Первая команда найдёт похожие версии того же задания у других студентов. Вторая покажет
точную копию (1.0), третья — совпадение разрешённого шаблона, но не тел решений (0.0).
Последняя команда воспроизводит синтетический корпус (66 сдач, 80 пар), а не запускает код из него.

### Методы и режимы поиска

```bash
python-labs compare data/corpus/submissions.jsonl even-a-base --with even-a-rename --method normalized --threshold 1
python-labs compare data/corpus/submissions.jsonl even-a-base --strategy index --top-k 3 --threshold 0.16
python experiments/evaluate.py
PYTHONHASHSEED=0 python experiments/benchmark.py
```

- `--method token` (по умолчанию) сравнивает множества токеновых триграмм по Жаккару.
  `normalized` дополнительно заменяет имена в порядке первого появления.
- `--strategy scan` перебирает сдачи задания, `index` отсеивает кандидатов до сравнения.
  `--with ID` всегда проверяет выбранную пару напрямую, без отсева.
- Порог необязателен. Без него выводится сходство, но сигнал не выставляется.
  На нашем наборе настройки выбраны 0.16 для `token` и 1.0 для `normalized`.
  `review_required` означает **проверку человеком**, а не нарушение.
- Команды оценки и замера перезаписывают только свои отчёты в `reports/`.
  Для сравнения без перезаписи используйте `python experiments/evaluate.py --out /tmp/quality`
  и `python experiments/benchmark.py --out /tmp/benchmark.json`.

Итоги и разбор ошибок: [отчёт ЛР 2](reports/lab-2.md). Результаты экспериментов:
[качество](reports/quality.json), [парные отчёты с диапазонами](reports/pairs.jsonl),
[время и память](reports/benchmark.json). Конкретные состояния проекта доступны по
тегам `lab-1` и `lab-2`. После переключения тега повторите установку пакета.

### Файлы

| Путь | Что здесь |
| --- | --- |
| `src/python_labs/` | Доменные модели, проверка данных, сервисы, адаптеры и CLI |
| `src/python_labs/similarity/` | Токенизация, кеш, каталоги и сравнение |
| `data/` | Небольшие примеры ЛР 1 |
| `data/corpus/` | JSONL сдач, происхождение, разбиение, пары и задания для ЛР 2 |
| `experiments/` | Генерация данных, оценка и измерения |
| `tests/` | Контрактные, модульные и сквозные проверки |

## ЛР 3. Асинхронный анализ через HTTP

[Отчёт, переходы состояний и измерения](reports/lab-3.md) · [Прогоны](reports/jobs.json).
Код API и очереди находится в `src/python_labs/backend/`, миграции в `migrations/`.
Нужна отдельная учебная база PostgreSQL (проверено на 17). Для защищённого
локального входа создайте случайные значения **один раз**; существующая
`.env` не перезаписывается.

```bash
python scripts/init_env.py
set -a; source .env; set +a
```

Если своей БД нет, можно запустить её локально через Docker:

```bash
docker run -d --name python-labs-pg -p 127.0.0.1:55432:5432 \
  -e POSTGRES_PASSWORD -e POSTGRES_DB=python_labs postgres:17-alpine
# Дождитесь сообщения accepting connections:
docker exec python-labs-pg pg_isready -U postgres -d python_labs
export DATABASE_URL="postgresql+asyncpg://postgres:${POSTGRES_PASSWORD}@127.0.0.1:55432/python_labs"
```

Для своей PostgreSQL задайте `DATABASE_URL` формата
`postgresql+asyncpg://пользователь:пароль@хост:порт/база` вместо блока Docker.
Только для выделенной учебной базы разрешите тестам создавать временные схемы:

```bash
alembic upgrade head
alembic check
TEST_DATABASE_URL="$DATABASE_URL" python -m unittest discover -s tests -v
DEMO_DELAY=2 uvicorn python_labs.backend.api:create_app --factory --workers 1 --no-access-log
```

Во втором терминале, из того же каталога:

```bash
source .venv/bin/activate
set -a; source .env; set +a
python scripts/demo.py cancel
python scripts/demo.py analyze
# Остановите API через Ctrl+C и повторите команду uvicorn, не удаляя базу.
python scripts/demo.py reports
```

Первый запуск отменяет проверку в состоянии `running`. Второй возвращает отчёт
по `s2`: одна из семи строк совпала с разрешённым шаблоном, строка 3. После
перезапуска `report_id` остаётся тем же. Задержка нужна только для демонстрации.

[Swagger UI](http://127.0.0.1:8000/docs): в Authorize вставьте один токен из
локального файла без префикса Bearer. `STUDENT_TOKEN` соответствует `u1`,
`OTHER_STUDENT_TOKEN` — `u2`, `TEACHER_TOKEN` проверяет `even`,
`OTHER_TEACHER_TOKEN` — `total`. Не публикуйте `.env` или URL с паролем.

| Маршрут | Действие |
| --- | --- |
| `POST /submissions` | Объект одной строки `data/submissions.jsonl`; 201, повтор 200 |
| `POST /submissions/{id}/analysis` | `{"analyzer_id":"template","idempotency_key":"example-1"}` → 202 с `job_id` |
| `GET /jobs/{id}` | Статус, версия анализатора, хеши, номер попытки и время |
| `POST /jobs/{id}/cancel` | Отменить ожидающее или выполняющееся задание |
| `GET /submissions/{id}/reports` | Сохранённые результаты |

Доступны `length`, `template`, `ai-declaration`, `similarity` (необязательный
`threshold`, по умолчанию 0.16). Для намеренного нового запуска нужен новый ключ.
Команда `python experiments/bench_jobs.py` повторяет замер без HTTP и БД и
перезаписывает `reports/jobs.json`.

Маршруты релиза 1.0 дополняют эти пять операций:

| Маршрут | Доступ |
| --- | --- |
| `GET /submissions/{id}` | Своя работа или задание преподавателя, включая декларацию |
| `GET /jobs/{id}/attempts` | История попыток с теми же правами, что и у job |
| `POST /reports/{id}/decisions` | Преподаватель этого задания, тело: `{"outcome":"no_issue","rationale":"Совпал разрешённый шаблон"}` |
| `GET /diagnostics` | Только преподаватель, фильтр по его заданиям |
| `GET /live`, `GET /ready` | Публичные проверки без данных о студентах |
