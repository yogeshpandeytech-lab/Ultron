# BotBackend (ULTRON backend)

FastAPI + WebSocket server, Python 3.12. Full steps for both projects are in the [main README](../README.md#how-to-run-windows).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop]"   # packages are in pyproject.toml
copy .env.example .env                                           # then fill in SECRET_KEY, Redis password, one AI key
docker compose up -d redis
.\.venv\Scripts\python.exe run_backend.py                     # 127.0.0.1:8000; --port to change
curl http://127.0.0.1:8000/api/v1/health/live
```

Tests: `.\.venv\Scripts\python.exe -m pytest` (stop a running backend first; tests that touch the database need SQL LocalDB).

Scheduled tasks: `app/services/scheduled_task_runner.py` runs Tasks & Routines entries marked auto-run at their time, and reads orders like "5 minute baad ...". One-program build: `packaging/ultron-backend.spec` (see the main README).
