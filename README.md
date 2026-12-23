# ULTRON v2 — Autonomous Multimodal AI & Desktop Execution Engine

ULTRON is a local-first, hybrid cloud/edge autonomous AI platform combining a **FastAPI + WebSocket orchestration backend (`BotBackend`)** with a **Tauri + React + TypeScript desktop client (`ultron-desktop-client`)**. It pairs low-latency multilingual voice interaction, RAG knowledge retrieval, MCP tool connectivity, and closed-loop Win32 UI Automation / Vision execution behind multi-layer privacy and safety controls.

What it is for, in one page: [PROJECT_SYNOPSIS.md](PROJECT_SYNOPSIS.md).

---

## How ULTRON works (plain words)

1. You speak (hold to talk or "Hey Ultron") or type in Chat. Speech is turned into text.
2. The backend decides what you want: a plain question, a question about your documents, or a job for the PC.
3. For a job, the NEXUS orchestrator plans one step, the desktop app does it (open an app, type, click, read the screen), the backend looks at the result and picks the next step, until the job is done.
4. Risky steps (sending a message, deleting, running a command) wait for your **Approve**.
5. The answer is shown and spoken. Every task and its result is saved in live memory (Redis) and the database, so ULTRON can continue it later.
6. A job for later ("5 minute baad Notepad kholo") is saved in **Tasks & Routines** and ULTRON runs it at its time by itself (`BotBackend/app/services/scheduled_task_runner.py`). Turn on the lightning (Auto) button on any task to let ULTRON do it at its time; **Results** shows what happened each run.

Models: free cloud models first, local Ollama when a cloud model fails or its limit is used up, paid models last.

---

## Desktop UI Showcase

| Command Center & Warmup Pipeline | Voice Assistant & Autonomous Tasks |
| :---: | :---: |
| ![ULTRON Command Center](docs/screenshots/command-center.jpg) | ![ULTRON Voice & Tasks Console](docs/screenshots/voice-console.jpg) |

| Chat Workspace | MCP Hub & Internet Plugins Marketplace |
| :---: | :---: |
| ![ULTRON Chat Workspace](docs/screenshots/chat-workspace.jpg) | ![ULTRON MCP Hub](docs/screenshots/mcp-hub.jpg) |

---

## Architecture Overview

```
+-------------------------------------------------------------------------+
|                  ultron-desktop-client (Tauri + React + Vite)           |
|  - Command Center (2D/3D Live Pipeline Telemetry & Engine Warmup)       |
|  - Voice Assistant ("Hey Ultron" Wake Word, VAD, Live 16kHz PCM + Audio) |
|  - Zero-Cursor BG Mode Toggle & Per-App Contextual Notes UI             |
|  - Win32 UIA Scanner, Private Screen Capture & Emergency Stop           |
+------------------------------------+------------------------------------+
                                     | WebSocket (nexus) + REST API
                                     v
+-------------------------------------------------------------------------+
|                        BotBackend (FastAPI + Python 3.12)               |
|  1. Ingress & Safety Gate: Homoglyph normalization + Shell Injection     |
|  2. FastIntentRouter (<10ms browser chords, scroll memory, macros)       |
|  3. Cross-App ReAct Orchestrator (max 8 steps + {last_output} handoff)  |
|  4. StreamGuard (chunk dedupe/reorder + retry divergence abort)         |
|  5. Vision & Capture: ScreenChangeGate (96x60 ROI) + FrameRingBuffer     |
|  6. Voice Pipeline: EarlyTranscriber + Groq/Deepgram/Whisper +           |
|                     Supertonic-3 ONNX TTS / Kokoro / Edge-TTS            |
+-------------------------------------------------------------------------+
```

---

## Key Capabilities

### Autonomous Execution & Desktop Control
- **Hybrid CLI + Win32 UIA + Vision Loop**: Fast-paths deterministic commands via `FastIntentRouter`, routes chained multi-app tasks (`YouTube -> Copy -> Email`) through `execute_react_loop` with `{last_output}` artifact propagation, and grounds visual interactions via Set-of-Mark (`SoM`) UIA overlays.
- **Zero-Cursor Background Mode**: Uses `background.click`, `background.type`, `background.scroll`, `uia.invoke`, and `screen.capture_private` (`composite_windows_on_black`) when enabled so background automation avoids hijacking your cursor or leaking adjacent windows.
- **StreamGuard & Frame Verification**: `StreamGuard` executes streamed command lines incrementally while guarding against out-of-order chunks and divergent retries; `ScreenChangeGate` suppresses redundant Vision LLM calls on static or localized animated regions (`96x60` 4x3 ROI grid); `FrameRingBuffer` verifies post-action visual/UIA transitions.
- **Per-App Contextual Notes**: Store app-specific rules (e.g., Chrome, Outlook, Excel) via **Settings → General → Per-App Contextual Notes**, injected automatically when planning tasks for that app.

### Speech, Audio & Model Routing
- **Speech-to-Text (STT)**:
  - Priority chain configurable in **Admin → Models & Priority**: `groq_whisper/whisper-large-v3-turbo` → `deepgram/nova-3` → local `faster_whisper/large-v3-turbo` (with Silero `vad_filter=True`, `beam_size=3`, and English/Hindi/Hinglish domain prompting), plus `qwen3_asr`, `parakeet`, `elevenlabs`, and `gemini`.
  - **`EarlyTranscriber`**: Adaptive dBFS noise-floor detection warms STT on 250ms speech pauses over live 16kHz PCM streaming.
- **Text-to-Speech (TTS)**:
  - **Supertone `supertonic-3`** (`Supertone/supertonic-3` local ONNX Runtime, `M1`–`M5` / `F1`–`F5` voices), **Kokoro-82M**, **Edge-TTS**, **Qwen3-TTS**, **Fish Speech**, **ElevenLabs**, **Deepgram Aura**, and **Gemini TTS**.
- **MCP Hub & OAuth**: Connect local `stdio` and remote `streamable_http` / `sse` MCP servers, marketplace presets, and Claude-compatible JSON configs.

### Security & Privacy-by-Design
- **Sensitive Window Shield**: Blocks screen capture and pauses automation when password managers, banking portals, or user-denylisted apps are in the foreground.
- **Homoglyph & Injection Safety Gate**: Normalizes Unicode confusables / zero-width characters before risky button checks (`Send`, `Pay`, `Delete`, Hindi equivalents) and blocks `curl | sh` / encoded shell-injection payloads.
- **Secret Hygiene**: Automated secret masking (`mask_secrets`) and pre-commit secret scanning (`scripts/pre_commit_secret_scan.py`). See [SECURITY.md](SECURITY.md) for full details.

---

## Project Structure

```text
ultron/
├── BotBackend/                    # FastAPI backend, Nexus orchestrator, STT/TTS, MCP, RAG
│   ├── app/
│   │   ├── api/v1/                # REST & WebSocket endpoints (nexus, chat, admin_*, auth)
│   │   ├── nexus/                 # Orchestrator, StreamGuard, ScreenChangeGate, FrameRingBuffer
│   │   ├── providers/             # LLM routers, Supertonic-3, Whisper, Groq, Deepgram, Qwen
│   │   └── services/              # ModelRouterService, Warmup, AppNotes, MCPManager
│   └── tests/                     # Hermetic pytest suites
├── ultron-desktop-client/         # Tauri + React + TypeScript desktop UI
│   ├── src/                       # Pages (Home, Chat, Console, Settings, Remote), NexusProvider
│   ├── src-tauri/                 # Rust native Win32/UIA & desktop shell integration
│   └── tests/                     # Node native TypeScript unit test suites
├── scripts/
│   └── pre_commit_secret_scan.py  # Automated secret leak scanner
├── .github/workflows/ci.yml       # Continuous Integration workflow
├── SECURITY.md                    # Security architecture & vulnerability disclosure policy
└── CONTRIBUTING.md                # Development workflow & PR guidelines
```

---

## How to run (Windows)

Two programs run together: the **backend** (`BotBackend`, port 8000) and the **frontend** (`ultron-desktop-client`, port 1420). Start the backend first.

### What must be installed once

| Need | Why | Check |
|---|---|---|
| Python 3.12 (not 3.13) | backend | `python --version` |
| Node.js 22+ and npm | frontend | `node -v` |
| Redis on `127.0.0.1:6379` | chat history and sessions | `docker compose up -d redis` (Docker Desktop must be running) |
| SQL Server LocalDB + ODBC Driver 17 | the database (`(localdb)\MSSQLLocalDB`) | `sqllocaldb info` |
| Ollama (optional) | local models, works offline | `ollama pull llama3.2` (also `qwen3-vl:8b`, `moondream` for pictures) |
| Rust + Visual Studio C++ Build Tools (optional) | only to build the desktop `.exe` | `cargo --version` |

### 1. Backend (`BotBackend`), first time

```powershell
cd BotBackend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop]"
copy .env.example .env
```

There is no `requirements.txt`: the packages are listed in `pyproject.toml` (the `desktop` extra adds Windows UI Automation, which ULTRON needs to control other apps).

Open `.env` and fill in, at least:
- `SECRET_KEY` (a long random text) and the Redis password (`REDIS_URL` and `REDIS_PASSWORD` must match what you gave Redis).
- One AI key: `GROQ_API_KEY` (free tier is enough) or `GEMINI_API_KEY`. Without any key only local Ollama models answer.
- Never commit `.env`.

### 2. Backend, every time

```powershell
cd BotBackend
docker compose up -d redis
.\.venv\Scripts\python.exe run_backend.py
```

`run_backend.py` starts the server on `127.0.0.1:8000` (`--port` to change it) and says so clearly if the port is already taken. The older `uvicorn.exe app.main:app --host 127.0.0.1 --port 8000` still works.

Wait for the start to finish (the first start loads models and can take a minute), then check it:

```powershell
curl http://127.0.0.1:8000/api/v1/health/live
```

Keep this window open. Stop with `Ctrl+C`.

### 3. Frontend (`ultron-desktop-client`), first time

```powershell
cd ultron-desktop-client
npm install
copy .env.example .env
```

`.env` already points to the local backend:

```text
VITE_NEXUS_BRIDGE_URL=http://127.0.0.1:8000/api/v1
VITE_WS_BASE_URL=ws://127.0.0.1:8000
```

### 4. Frontend, every time

**In a browser (UI only, no desktop control):**

```powershell
cd ultron-desktop-client
npm run dev
```

Open <http://localhost:1420> and sign in.

**From another device on the same Wi-Fi:**

The Vite frontend is available on the LAN and proxies API/WebSocket requests to the backend on loopback, so the backend does not need to be exposed directly to Wi-Fi. Start the backend from a `BotBackend` terminal:

```powershell
cd BotBackend
docker compose up -d redis
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

In another terminal, start the frontend:

```powershell
cd ultron-desktop-client
npm run dev
```

On the other device, open <http://192.168.43.199:1420>. This LAN origin is allowed by the backend. If the computer's Wi-Fi IP changes, update the LAN origin in `BotBackend\app\config.py` to match the new frontend URL and restart the backend. Allow port 1420 through Windows Firewall for the Private network if prompted.

**As the desktop app (can open apps, type, click, speak):**

```powershell
cd ultron-desktop-client
npm run dev                # keep this running: the app loads the UI from port 1420
```

Then, in a second window, start the app. Either run the already built file:

```powershell
.\src-tauri\target\debug\ultron-desktop-client.exe
```

or build and run it yourself (needs Rust and the C++ Build Tools):

```powershell
npm run tauri dev
```

A change in `src/` shows up at once. A change in `src-tauri/` (Rust) needs the app to be rebuilt.

When the app opens and no backend answers on port 8000, it starts one by itself (`src-tauri/src/backend_launcher.rs`: `ULTRON_BACKEND_DIR`, then `ultron-backend.exe` next to the app, then the `BotBackend` folder) and stops it again when the app closes.

### Backend as one program (optional)

```powershell
cd BotBackend
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller packaging\ultron-backend.spec --noconfirm --workpath E:\ULTRON_build\work --distpath E:\ULTRON_build\dist
$env:ULTRON_HOME = "C:\path\to\BotBackend"   # folder with .env, data\ and app\models
E:\ULTRON_build\dist\ultron-backend\ultron-backend.exe
```

The build is about 1.3 GB, so it goes to another drive. Models and data are not copied into it; `ULTRON_HOME` points to them.

### 5. Order and ports

| Port | What | Start it |
|---|---|---|
| 6379 | Redis | `docker compose up -d redis` |
| 8000 | Backend | `uvicorn ...` (step 2) |
| 1420 | Frontend (Vite) | `npm run dev` (step 4) |
| 11434 | Ollama (optional) | starts with Windows |

Only one program can hold port 8000. If another app (for example OpenJarvis) is using it, sign-in fails with "not the ULTRON backend". Either stop that app, or start ULTRON on another port and tell the frontend:

```powershell
# backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8001
# ultron-desktop-client\.env  (then restart npm run dev)
VITE_NEXUS_BRIDGE_URL=http://127.0.0.1:8001/api/v1
VITE_WS_BASE_URL=ws://127.0.0.1:8001
```

### 6. Common problems

| What you see | Fix |
|---|---|
| "Core Connecting" never turns "Core Open", or sign-in says "not the ULTRON backend" | backend is not running, another program holds that port, or the port in the frontend `.env` is different (see section 5) |
| Backend stops at start with a database error | LocalDB is not running: `sqllocaldb start MSSQLLocalDB`; check the driver name in `.env` |
| Redis timeout or refused | `docker compose up -d redis`; start Docker Desktop first |
| `npm run dev`: port 1420 in use | another copy is running; close it (the port is fixed because the desktop app expects it) |
| All answers fail or are very slow | no API key or quota used up; add a key, or run Ollama for local models |
| "Hold to talk" does nothing | allow the microphone for the app in Windows privacy settings |

---

## Verification & Tests

```powershell
# Secret scan (must report 0 violations)
.\BotBackend\.venv\Scripts\python.exe scripts/pre_commit_secret_scan.py

# Backend unit test suites (stop running backend daemon first if Qdrant file lock is held)
cd BotBackend
.\.venv\Scripts\python.exe -m pytest `
  tests/test_phase3_ring_and_speech.py `
  tests/test_phase2_streaming_and_react.py `
  tests/test_freefall_inspired_capabilities.py `
  tests/test_stt_tts_and_mcp_oauth.py `
  tests/test_admin_env_and_model_router.py `
  tests/test_sprint2_mcp_and_orchestrator.py `
  tests/test_fast_router_and_guide.py `
  tests/test_chat_history_and_features.py `
  tests/nexus/test_persona_core.py `
  tests/nexus/test_persona_wiring.py -v

# Frontend TypeScript build & unit tests
cd ..\ultron-desktop-client
npm run build
npm test
```
