
# NimbusDesk — HW3: RAG, память и инструменты

## Архитектура

- FastAPI Agent API: порт 8000.
- Отдельный Domain API: порт 8001.
- PostgreSQL 16 + pgvector.
- DeepSeek OpenAI-compatible API для генерации и tool calling.
- sentence-transformers/all-MiniLM-L6-v2 для локальных эмбеддингов (384 dimensions).
- SSE для потоковой выдачи ответа.

Идентичность определяется bearer-токеном на сервере. Модель не может назначить себе пользователя или организацию.

## Windows: подготовка

Требования:
- Windows 10/11;
- Docker Desktop с WSL2 backend;
- Python 3.11+;
- Git.

Скопируйте конфигурацию:

```powershell
Copy-Item .env.example .env
```

В `.env` укажите `LLM_API_KEY`. Не добавляйте настоящий ключ в Git.

Для локальных команд в `.env` используйте:

```dotenv
DATABASE_URL=postgresql://nimbus:change-this-local-password@localhost:5432/nimbus
DOMAIN_URL=http://localhost:8001
LLM_BASE_URL=https://tokenharbor.ai/v1
LLM_MODEL=deepseek-v4.1-flash:free
```

В Docker Compose `DATABASE_URL` и `DOMAIN_URL` переопределяются на внутренние адреса контейнеров.

Не забудьте получить свой ключ API для работы с LLM.

## Запуск

```powershell
docker compose up --build -d
docker compose ps

python tools/validate_data.py

python -m pip install -e .

python tools/seed.py
python tools/health.py
```

При первом запуске локальная модель эмбеддингов загружается из Hugging Face. Для этого контейнеру агента нужен доступ к сети.

## Тесты без платных вызовов модели

```powershell
python -m pytest -q
```

Тесты проверяют валидацию данных, конфигурацию, авторизацию, chunking и схемы аргументов инструментов. Они не вызывают DeepSeek API.

## Оценка

Запускайте после старта всех сервисов:

```powershell
python -m tools.run_evaluation --split eval --config baseline --repeats 2
python -m tools.run_evaluation --split eval --config candidate --repeats 2

python -m tools.run_evaluation --split dev --config baseline --repeats 2
python -m tools.run_evaluation --split custom --config candidate --repeats 1
```

Результаты сохраняются в `results/<preset>/`.

Нагрузочные тесты:

```powershell
python -m tools.run_load_test --config candidate --concurrency 1 --requests 30
python -m tools.run_load_test --config candidate --concurrency 4 --requests 30
python -m tools.run_load_test --config candidate --concurrency 8 --requests 30
```

## API

### Потоковый ответ

`POST http://localhost:8000/v1/chat/stream`

```json
{
  "conversation_id": "optional-id",
  "message": "Можно ли загрузить файл 800 МиБ на Team?",
  "config": "baseline"
}
```

Заголовок:

```text
Authorization: Bearer alice-dev-token
```

SSE-события: `meta`, `token`, `done`, `error`.

### Память

- `POST /v1/memory`
- `PATCH /v1/memory/{memory_id}`
- `DELETE /v1/memory/{memory_id}`

### Подтверждение предложения

`POST /v1/proposals/{proposal_id}/confirm`

Создание обращения возможно только через этот отдельный endpoint. Ответ Domain API содержит реальный `ticket_id`.

### Domain API

- `GET /health`
- `GET /v1/account`
- `GET /v1/service/{service_id}`
- `GET /v1/ticket/{ticket_id}`
- `POST /v1/tickets`

## Остановка и удаление данных

Остановить контейнеры, сохранив PostgreSQL volume:

```powershell
docker compose down
```

Полностью удалить данные проекта:

```powershell
docker compose down -v --remove-orphans
```

Команда `down -v` удаляет диалоги, память, обращения и трассы из учебной базы.

## Baseline и candidate

- Baseline: top-k = 3, без лексического reranking.
- Candidate: top-k = 8, lexical weight = 0.20.
- Остальные компоненты должны оставаться одинаковыми.