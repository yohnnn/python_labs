# python_labs

Учебная система приёма и анализа лабораторных работ. Траектория **Backend**.
Работы выполняются последовательно в одном пакете, а не в разных копиях проекта.
Код студентов никогда не исполняется.

## Установка и проверка

Нужны Python 3.11+ и pip. Команды запускаются из корня репозитория.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
```

В PowerShell активировать окружение можно через `.venv\Scripts\Activate.ps1`. Вместо
`python-labs` работает `python -m python_labs`. Тесты используют стандартный unittest.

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
