# IOL Trading: структура проекта

Ниже актуальная структура после переноса проекта в папку `backend/`.

```text
iol_trading/
└── backend/
    ├── app/                    # Приложение (API, доменная логика, сервисы)
    │   ├── routes/             # FastAPI роуты
    │   ├── scripts/            # Служебные скрипты для загрузки/синхронизации данных
    │   ├── signal_prep/        # Подготовка сигналов: загрузка данных, индикаторы, сигналы, бэктест, live alert
    │   ├── trade_journal/      # Журнал сделок + snapshot позиций: repository, API-схемы, роуты и служебные скрипты
    │   └── ai-tests/           # Экспериментальные AI-тесты
    ├── config/                 # Конфигурации проекта
    │   └── config.yaml
    ├── data/                   # Входные данные (например, tickers.json)
    ├── examples/               # Примеры/черновики интеграции
    ├── reports/
    │   └── backtests/          # HTML-отчеты backtesting.py
    ├── main.py                 # Точка входа для запуска API через uvicorn
    ├── pyproject.toml          # Зависимости и метаданные проекта
    └── uv.lock                 # Lock-файл зависимостей
```

## Запуск

- Из корня репозитория:
  - `cd backend && uv run main.py`
  - или без `cd`: `uv run --project backend backend/main.py`
- Из папки `backend/`:
  - `uv run main.py`
- Backtest + live alert (из `backend/`):
  - `uv run python -m app.main_stocks`
- Backtest + live alert (из корня репозитория):
  - `uv run --project backend backend/app/main_stocks.py`

## Правила размещения файлов

- `backend/reports/backtests/`: все новые `*.html` отчеты бэктеста.
- `backend/config/`: проектные YAML/JSON-конфиги.
- `backend/examples/`: примеры, демо-скрипты, временные интеграции.
- `backend/app/signal_prep/`: загрузка данных и вся логика подготовки торговых сигналов.
- `backend/app/trade_journal/`: вся логика журнала сделок и хранения snapshot позиций портфеля.
- Корень репозитория: инфраструктурные файлы и документация верхнего уровня.

## Совместимость

Код читает конфиг из `backend/config/config.yaml` (внутри backend-проекта это путь `config/config.yaml`).
