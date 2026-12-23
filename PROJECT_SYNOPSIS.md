# ULTRON – Project Synopsis

## 1. Title

**ULTRON: a personal AI assistant that understands voice and chat, and does real work on a Windows computer.**

## 2. Purpose

Most AI assistants can only answer questions. ULTRON is built to also **do the job**: open apps, type and click, read the screen, search the web, write files, send messages after approval, and remember what it did. It runs on the owner's own laptop, so the owner's data stays with the owner, and it keeps working when a cloud model is down by falling back to local models.

## 3. Problem it solves

| Problem | How ULTRON answers it |
|---|---|
| Repeating the same computer chores every day | The owner says it once by voice or chat; ULTRON plans the steps and does them |
| Chat assistants cannot touch the desktop | A desktop app reads the screen (Windows UI Automation and OCR) and clicks and types like a person |
| Cloud AI is costly, limited and needs internet | Free cloud models first, local Ollama models when a cloud model fails or its limit is used up |
| Forgetting what was asked earlier | Every task (chat, voice, task bar, scheduled) is saved in live memory (Redis) and the database |
| Fear of an AI doing something harmful | Risky steps (sending, deleting, running commands) wait for the owner's approval; sensitive windows are never captured |
| Jobs that must happen later ("5 minute baad ...") | Tasks & Routines runs a task at its time by itself and saves the result |

## 4. Who it is for

One owner (and invited users) on a Windows 10/11 laptop: a professional who wants a hands-free helper for email, messages, files, research and daily routines, in English, Hindi or Hinglish.

## 5. Main features

1. **Voice and chat** – wake word, push to talk, Hinglish speech to text, natural speech back (local and cloud voices).
2. **Desktop control** – open apps, type, click, scroll, read windows, take screenshots, run safe shell commands with a time limit.
3. **Step-by-step task loop (ReAct)** – the model looks at the screen, picks one action, checks the result, and repeats until the goal is met; it learns from failed steps.
4. **Knowledge and documents (RAG)** – answers from uploaded documents using BGE-M3 embeddings and a Qdrant vector store.
5. **Plugins (MCP)** – connects to outside tools such as web fetch, Notion, GitHub and Brave search.
6. **Tasks & Routines** – daily or one-time tasks; ULTRON can run them at their time and shows each run's result under the task.
7. **Memory** – live memory in Redis, long-term records in SQL Server, owner rules ranked by meaning.
8. **Safety and privacy** – approval for risky actions, blocked dangerous commands, secret masking, a private-window deny list, an emergency STOP.
9. **Command Center** – shows what ULTRON is thinking and doing right now.

## 6. How it works (short)

```
Owner (voice / chat / task bar / scheduled task)
        |
        v
Desktop app (Tauri + React)  <---- WebSocket + REST ---->  Backend (FastAPI, Python)
  - microphone, speaker                                     - understands the request (classifier)
  - reads screen, clicks, types                             - plans and runs steps (NEXUS orchestrator)
  - shows progress and approvals                            - models: cloud first, then local Ollama
                                                            - memory: Redis, SQL Server, Qdrant
                                                            - plugins (MCP), speech (STT/TTS)
                                                            - timer for scheduled tasks
```

1. The owner speaks or types. Speech is turned into text.
2. The backend decides what kind of request it is: a question, a document question, or a job for the PC.
3. For a job, the orchestrator plans a step, asks the desktop app to do it, looks at the result and decides the next step.
4. A risky step waits until the owner presses Approve.
5. The answer is shown and spoken, and the task and its result are saved in memory.

## 7. Technology

| Part | Technology |
|---|---|
| Desktop app | Tauri 2 (Rust), React, TypeScript, Vite |
| Backend | Python 3.12, FastAPI, WebSockets, SQLAlchemy |
| Databases | SQL Server (LocalDB), Redis, Qdrant, SQLite (tasks) |
| AI models | Groq, Gemini and other cloud models; Ollama (llama3.2, qwen3-vl) locally |
| Speech | Whisper (Groq and local faster-whisper), Deepgram; Edge TTS, Supertonic, Kokoro |
| Search in documents | BGE-M3 embeddings |
| Tests | pytest, Node tests, Cypress |

## 8. Current state (December 2026)

- Working and tested in the real app: chat and voice tasks, desktop control, plugins, live memory, approvals, scheduled tasks ("2 minute baad Notepad kholo" ran by itself at its time), local and cloud speech.
- Backend tests: 629 pass; the rest need a separate test SQL Server.
- Packaging started: the backend builds into one program (`ultron-backend.exe`), and the app can start it by itself.

## 9. Planned next

- One installer for the app and backend.
- Using ULTRON from the phone without a paid server (Tailscale or a tunnel to the laptop).
- Reports on WhatsApp or email when the owner is away.
- Gmail and Calendar after the owner's Google sign-in.

## 10. Where to read more

- [README.md](README.md) – how to install, start and test.
- [ULTRON_SESSION_HANDOFF.md](ULTRON_SESSION_HANDOFF.md) – current state for developers (section 0 first).
- [ULTRON_WORKLOG.md](ULTRON_WORKLOG.md) – day-by-day work log.
- [SECURITY.md](SECURITY.md) – security design.
