# BotBackend (ULTRON backend)

FastAPI + WebSocket server, Python 3.12. Full steps for both projects are in the [main README](../README.md#how-to-run-windows).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop]"   # packages are in pyproject.toml
copy .env.example .env                                           # then fill in SECRET_KEY, Redis password, one AI key
docker compose up -d redis
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/api/v1/health/live
```

Tests: `.\.venv\Scripts\python.exe -m pytest` (stop a running backend first; tests that touch the database need SQL LocalDB).
