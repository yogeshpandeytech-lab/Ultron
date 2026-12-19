# ultron-desktop-client (ULTRON frontend)

Tauri + React + TypeScript + Vite. Full steps for both projects are in the [main README](../README.md#how-to-run-windows). Start the backend first.

```powershell
npm install
copy .env.example .env        # points to the backend on 127.0.0.1:8000
npm run dev                   # UI at http://localhost:1420
```

Desktop app (opens apps, types, clicks, speaks): keep `npm run dev` running, then start `src-tauri\target\debug\ultron-desktop-client.exe` or run `npm run tauri dev` (needs Rust and the Visual Studio C++ Build Tools).

| Command | What it does |
|---|---|
| `npm run build` | type check and production build |
| `npm test` | unit tests |
| `npm run cy:run` / `npm run cy:open` | Cypress tests in the browser (needs the backend) |
| `node desktop-e2e/real_tasks.mjs` | real jobs on the desktop app: voice, chat, tasks (see `desktop-e2e/`) |
