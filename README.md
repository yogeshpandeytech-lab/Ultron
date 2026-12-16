# ULTRON v2 — Autonomous Multimodal AI & Desktop Execution Engine

ULTRON is a local-first, hybrid cloud/edge autonomous AI platform combining a **FastAPI + WebSocket orchestration backend (`BotBackend`)** with a **Tauri + React + TypeScript desktop client (`ultron-desktop-client`)**. It pairs low-latency multilingual voice interaction, RAG knowledge retrieval, MCP tool connectivity, and closed-loop Win32 UI Automation / Vision execution behind multi-layer privacy and safety controls.

---

## Desktop UI Showcase

| Command Center & Warmup Pipeline | Voice Assistant & Autonomous Tasks |
| :---: | :---: |
| ![ULTRON Command Center](docs/screenshots/command-center.jpg) | ![ULTRON Voice & Tasks Console](docs/screenshots/voice-console.jpg) |

| Chat Workspace | Tasks & Routines Scheduler |
| :---: | :---: |
| ![ULTRON Chat Workspace](docs/screenshots/chat-workspace.jpg) | ![ULTRON Tasks & Routines](docs/screenshots/tasks-routines.jpg) |

<details>
<summary>More Views: MCP Hub & Internet Plugins Marketplace</summary>

![ULTRON MCP Hub](docs/screenshots/mcp-hub.jpg)

</details>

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

## Quick Start

### Prerequisites
- **Python 3.12+**
- **Node.js 22+** (supports `--experimental-strip-types` for frontend tests)
- **Redis** running locally (`127.0.0.1:6379`)
- Optional for local Rust binary builds: **Rust toolchain** + **Visual Studio Build Tools (C++ workload)**

### 1. Backend Setup (`BotBackend`)
```powershell
cd BotBackend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install supertonic
copy .env.example .env   # Fill in your own API keys locally (never commit .env)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 2. Frontend / Desktop Setup (`ultron-desktop-client`)
```powershell
cd ultron-desktop-client
npm install
npm run dev              # Vite UI at http://localhost:1420
```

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
