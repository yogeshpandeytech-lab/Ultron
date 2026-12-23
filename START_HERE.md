# Start here (ULTRON)

1. **What ULTRON is:** [PROJECT_SYNOPSIS.md](PROJECT_SYNOPSIS.md).
2. **Install and run:** [README.md](README.md#how-to-run-windows). Short version:
   - Backend: `cd BotBackend`, `docker compose up -d redis`, `.\.venv\Scripts\python.exe run_backend.py`.
   - Frontend: `cd ultron-desktop-client`, `npm run dev`, then start `src-tauri\target\debug\ultron-desktop-client.exe`.
   - Or everything at once: `.\scripts\start_ultron.ps1` (`-SkipDesktop` for backend services only).
3. **Database (fresh LocalDB `ultron_personal_db`):** in `BotBackend`, `alembic -c app/db/alembic.ini upgrade head`, then `python -m app.cli create-owner --email <email>`.
4. **Current state for developers:** [ULTRON_SESSION_HANDOFF.md](ULTRON_SESSION_HANDOFF.md) section 0, and the newest part of [ULTRON_WORKLOG.md](ULTRON_WORKLOG.md).
