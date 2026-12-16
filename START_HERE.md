# Start here (ULTRON)

1. **Dependencies** (already isolated inside this repo):
   - Backend: `cd BotBackend`, copy `.env.example` to `.env` if missing (already provisioned locally without committing), use `.venv\Scripts\python.exe`.
   - Frontend: `cd ultron-desktop-client`, `npm install`.
2. **One-Command Launch**:
   - Run `.\scripts\start_ultron.ps1` from `c:\Users\hp\Desktop\ultron` to start Redis (`127.0.0.1:6379`), Ollama (`127.0.0.1:11434`), BotBackend (`127.0.0.1:8000`), and `ultron-desktop-client` (`npm run tauri dev`).
   - Pass `-SkipDesktop` to start backend services only.
3. **Database Migration (fresh LocalDB database `ultron_personal_db`)**:
   - `cd BotBackend` and run `alembic -c app/db/alembic.ini upgrade head`.
   - Use `python -m app.cli create-owner --email <email>` to provision the owner account if needed.
4. **Baseline Repo**:
   - The previous Jarvis/NEXUS codebase remains untouched at `c:\Users\hp\Desktop\jarvesh`.
