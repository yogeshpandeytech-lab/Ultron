# ULTRON – Session Handoff (Claude Code session, up to 2026-12-18 07:35)

Read this first if you are a new agent picking up this project. It records what was built in this session, when, how, and what is still open. For per-round details see `ULTRON_WORKLOG.md`; for bugs see `ULTRON_BUG_REPORT.md`.

## 0. Where things stand (2026-12-22, 17:20) – newest, read first

**Evening (owner's voice call):**
- **Tasks at their time (new, seen live 17:12-17:16):** "2 minute baad Notepad kholo" in chat was saved as an auto-run task for 17:14. At 17:14 ULTRON opened Notepad by itself, saved the result on the task ("Done"), and reported it to the open app. Code: `BotBackend/app/services/scheduled_task_runner.py` (reads "N minute/ghante baad", runs due tasks every 30 s, reports runs the owner has not seen). Organizer tasks now have `user_id`, `auto_run`, `runs`. Tasks screen: per-task Auto switch and Results; the old page-only "Auto-Run ON/OFF" button is gone. Tests: `tests/test_scheduled_tasks.py`.
- **One app:** `BotBackend/run_backend.py` starts the backend (the backend now runs this way, terminal tab "ultron backend"). `src-tauri/src/backend_launcher.rs` starts it when the app opens (needs an app rebuild). PyInstaller recipe `BotBackend/packaging/ultron-backend.spec`; build on E: `E:\ULTRON_build\dist\ultron-backend\` (1.3 GB; set ULTRON_HOME to the BotBackend folder).
- **Shell 120 s time limit** in `os_exec.rs` (needs an app rebuild). Opening a file that does not exist is refused with "save it first".
- Full backend suite: 629 passed; the 19 left need the test SQL Server or clash with the running backend's Qdrant lock.
- **Contacts from conversation (17:40):** a named person (with number/email) makes ULTRON ask "save as contact?" aloud; yes/no by voice, chat, task bar or Save/Skip. `app/services/contact_learner.py`.
- Database: start the backend with run_backend.py (it starts LocalDB and connects by pipe). If health shows database fail, restart the backend.
- Plugin tokens/keys live encrypted in BotBackend/data/plugin_secrets.dpapi (Windows DPAPI, readable only by this Windows user); not in .env. See app/services/secret_store.py. Sign-ins renew themselves (mcp_oauth.refresh_sign_in_if_due).
- Google services: connected 22 Dec (Settings > Google account, owner's own Desktop-app OAuth client). 7 services have own tools (google_tools.py); any other Google API works through connector.google.find_api/read/change (google_any_api.py), new permissions via Connect Google again. Only Gmail API is turned on in the Cloud project so far.
- Toasts: 5 s, stay on hover, click opens the page and item (components/Toast.tsx).
- Approvals: ULTRON asks aloud and opens the mic (services/approval_voice.py); click or say "haan approve karo". Sending in WhatsApp Web / chat in a browser also waits for approval.
- Groq free key: 8,000 tokens/minute; ReAct steps are near it. Gemini key invalid (owner to renew).
- Notification replies go back the same way (app, browser profile, site); see app/services/notification_source.py.
- Inbox keeps notifications and drafts for 2 days only (`notification_drafts.KEEP_SECONDS`).
- Scheduled tasks run only within 15 minutes after their time; unfinished runs are closed at start.
- The app runs the new Rust build since 17:34 (launcher + shell time limit). The backend exe works, but never run it next to the dev backend (shared data/qdrant).
- Not built yet: WhatsApp/email reports when the owner is away, using ULTRON from the phone, camera "owner is back" trigger (the report now goes when the app connects).


**Midday, owner's voice call ("saari kamzoriyan theek karo", demo for a client):** done in code and tests: step names in spoken updates (no repeating line), mic no longer ends on a click/echo, rate limit works with Redis down, intent model knows the connected plugins, lessons from failed steps, model order free cloud > local > paid, owner's next words answer ULTRON's open question (voice, chat, task bar), inner thoughts shown briefly (chat bubble, Command Center), task-bar tasks speak steps, dev server on 127.0.0.1. Details: last section of `ULTRON_WORKLOG.md`.

**Weaknesses still open (task list):**
1. Seen live 12:47: chat lifts STOP, close-after-approval answer in chat. Not seen live yet: spoken step lines by voice, thinking line in the chat bubble, answering an open question, desktop-first WhatsApp.
2. Shell commands have no time limit (Rust, needs VS Build Tools fixed).
3. Done 13:05: spaCy `en_core_web_sm` installed, Kokoro TTS speaks.
4. Running Redis container still from the old jarvesh compose (recreate wipes Redis data, owner's yes).
5. Gmail/Calendar need the owner's Google sign-in; Google Cloud Console setup needs the owner's account; scheduled inbox check and suggestions not built yet.
6. Brave key, Notion and GitHub sign-in; headset mic; C: 87% full; camera USB.


**2026-12-22, morning:** voice "No speech was detected" last night (23:36-23:41) was silent audio from the mic (Groq and Deepgram heard nothing either; likely a Bluetooth headset), plus the `large-v3-turbo` model never finished downloading (20 MB `.incomplete`), so the owner switched to `small`. ULTRON now says when the mic sends silence. Fixed and checked live: "Task in progress" bar clears, URL tasks without a plugin name work (bad translations are rejected), Calculator closes after approval (Store apps), "mere pichle 3 kaam batao" answers from live memory, Docker/Ollama no longer die with the backend's terminal, Redis now snapshots to disk so live memory survives a Redis restart (checked). Chat now lifts an earlier STOP (type-checked only). `docker-compose.yml` Redis keeps data on a volume, but the running container comes from `C:\Users\hp\Desktop\jarvesh\BotBackend\docker-compose.yml` and was not recreated. Details: last section of `ULTRON_WORKLOG.md`.


**2026-12-21, night:** branch `ultron-2026-12-21-web-base-model` (not pushed). Fixed: transcribe needs login, token kept out of logs, dev server local-only, Redis auto-start, approval outcome in chat, named plugins really used (live: fetch), stuck task keeps its goal, emotion failure no longer derails chat, empty answers. New Redis live memory of every request from any channel (`app/services/live_memory.py`). Details: last section of `ULTRON_WORKLOG.md`.


**2026-12-20, evening:** live tests in the owner's open apps led to direct commands for subscribe, click by name, play/pause and writing in Notepad. Details: last section of `ULTRON_WORKLOG.md`. Every test with status and screenshot: `reports/ULTRON_Test_Report_2026-12-20.xlsx`.

**Still to try live:** approving by voice, speaking over a reply, adding an instruction during a task, long Hinglish speech, the window coming back for a question, "gaana wapas chalao" and "agla gaana". Nothing is committed or pushed; the owner runs `push_to_github.ps1` (it copies, then shows the file list).

**18:50:** CPU load fixed (big picture model loads only when needed), spoken status lines, Windows window events as proof for opening/closing apps, GUI mode double-checks "done", hover text on every button, local speech model decodes unclear speech as Hindi. None of it heard or seen by the owner yet. **Owner decides:** Groq Whisper first for speech (0.4 s, far more accurate, but the voice goes to Groq) or local first (6-9 s); the Google connection (own OAuth sign-in).

**19:00:** laptop watch added (`laptop_watch.py`), off until the owner says "laptop par nazar rakho"; not tried with a real message. Owner also wants an Android app (chat, mic, TTS, remote first; then a phone agent): not started, waiting for a yes. Laptop camera keeps dropping off USB (hardware or driver).

**23:05:** models "unavailable" was not memory: voice model not downloaded, piled-up recordings, Groq daily limit. Fixed, see the worklog. Demo video made: reports/ULTRON_Demo_2026-12-20.mp4.

**Waiting for the owner's yes:** Vosk for live speech text (about 80 MB), a smaller local picture model (about 2–3 GB, size to be checked).

**Older status (18 and 20 December, earlier):**

**2026-12-20:** at the owner's request, work moved to local branch `ultron-2026-12-20` (from `ultron` at 4aa58d2; uncommitted changes carried over, nothing committed or pushed). GitHub `main` and `ultron` hold the same files as 4aa58d2 except `.github/workflows/ci.yml`, which is only local. GitHub uses SHA-256 object format and this folder SHA-1, so pull/push from here does not work. The owner approved Phase 1 of the Gemini-chat plan (YouTube tab reuse, voice approval, STT hints).

**Phase 1, item 1 done (uncommitted):** `browser.open_url` for YouTube now reuses the open tab (`ultron-desktop-client/src/desktop/youtubeTab.ts`), and `play: true` starts the first video. The script was run on the owner's real Chrome: two songs, one YouTube tab. Not yet run through ULTRON's UI. `tests/devices.test.mjs` passes again since the evening. Next: voice approval, then STT hints. Push is blocked: a full fetch from GitHub fails with TLS/early-EOF errors.

| Work | State |
|---|---|
| Old Cypress scripts | 42/42 earlier today, not rerun since later code changes. `ultron_live_qa.cy.ts` was cut off by a lost Chrome tab and needs a rerun |
| New Cypress spec `ultron_real_functions.cy.ts` (30 tests) | Last full run 24/30; three of the six failures now pass |
| Desktop jobs (`ultron-desktop-client/desktop-e2e/`) | Just started: 1 passed, 4 failed so far |
| `ui.step` (act on an app control by name, then check) | Built, tests 7/7 |
| Deep web search, plugins as tools | Built, tests pass. `brave-search`, Notion and GitHub still need the owner's key or sign-in |
| OpenJarvis with ULTRON's keys (port 8765) | Set up |
| Full backend pytest | Not run yet |
| ULTRON vs Jarvis on the same real jobs | Not done yet |

**How to run both projects:** see `README.md` section "How to run (Windows)" (backend and frontend steps, ports, common problems).

**Next, in order:** fix the desktop voice failures → finish the WhatsApp, Teams, YouTube and Windows jobs → Remote and Swarm failures → full pytest (needs a Terminal-panel tab, because SQL LocalDB is not reachable from Bash) → comparison with Jarvis → final report.

**For the owner to decide or do:** ULTRON's real backend needs port 8000, which the owner's own Jarvis is using. Vision with local models first is slow on this PC. The real app needs a restart to get these fixes.

Details: `ULTRON_WORKLOG.md`, Rounds 5, 5b and 6. The test backend runs on port 8010 from a copy of the code, with its own database.

## 1. Owner, project, and working rules

- **Owner:** Yogesh Pandey. Writes in Hinglish; reply in plain, short Hinglish (Latin script).
- **Project:** ULTRON, a Windows desktop AI assistant at `C:\Users\hp\Desktop\ultron`, branch `ultron`.
- **Parts:**
  - `BotBackend/` – FastAPI, Python 3.12, `.venv`.
  - `ultron-desktop-client/` – Tauri (Rust) + React/TS/Vite.

**Rules the owner set (still in force):**
- **No git work** in this repo: no commit, branch, or push. Every change below is uncommitted on purpose.
- The full test suites may be run now (the owner asked for Cypress, live in visible Chrome). Don't run heavy work next to them.
- **Real tasks must be done by ULTRON, not by the agent.** Don't use computer-use to do the user's task. Fix ULTRON so it can do it.
- **Before restarting the backend:** check the log that no user task is running (user_id `2` is the owner; user_id `55` and similar come from tests), then say so.
- **Never print or save API keys.** Never call `PUT /admin/env` against the real backend.
- **No real emails or messages from tests.**
- **Stop only processes you started.** Don't lock the PC.
- **Privacy:** a private window title (an app password) once leaked into the log and was scrubbed. Never repeat it, and don't read or quote people's Teams messages.
- **Keep `ULTRON_WORKLOG.md` updated.**

## 2. How to run things

| What | How |
|---|---|
| Backend | Terminal tab "ULTRON backend 8000": `cd BotBackend; .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000`. Health: `GET /api/v1/health/live`. |
| UI | Vite dev server on port 1420 (`npm run dev` in `ultron-desktop-client`). |
| Desktop app | `ultron-desktop-client\src-tauri\target\debug\ultron-desktop-client.exe`. It loads the UI from `localhost:1420`, so TS changes need no rebuild. Rust changes need a rebuild, and VS Build Tools are broken on this PC. |
| Logs | `BotBackend/logs/<date>/app.log` and `errors.log`. |
| Task records | `BotBackend/data/organizer.db` (sqlite, `organizer_tasks`; notes start with "Completed:" or "Failed:"). |
| Action journal | `BotBackend/data/action_journal.jsonl`. |
| Model order | `BotBackend/data/model_routing.json`. |

**Database:**
- SQL Server LocalDB is reachable only from the app's Terminal panel tabs. From the Bash tool, DB tests fail with pyodbc 08001; that is expected, not a code bug.
- The Qdrant embedded folder is locked while the backend runs.

**Where to type tasks:** ULTRON's **Voice & Tasks (Console)** page, not the Chat page.

## 3. Timeline of work in this session

### Earlier rounds (see WORKLOG "Round 1/2")

- **Project review and comparisons:** explained the project, set up OpenJarvis and compared it (`skydive_vs_ultron_comparison.md`, `stonicai_vs_ultron_comparison.md`), and worked on speed and polish.
- **Testing:**
  - Cypress tests and a bug report (`ULTRON_BUG_REPORT.md`).
  - Every page and feature checked and model configuration set up.
- **Claude integration and safety:** `claude.delegate` action (ULTRON can hand work to Claude) and a loop guard.
- **Keys and config from the UI:**
  - `.env` CRUD from the UI (Admin → Env). Add, update and delete write straight to `.env`.
  - MCP/plugin API keys moved to `.env`.
- **Models:**
  - Ollama local models enabled (CPU only, no GPU): `llama3.2`, `qwen3-vl:8b`, `moondream`.
  - Quota cooldown for providers that hit limits.

### Round 3 – the real-life test task (2026-12-18, about 05:30–07:35)

Task given to ULTRON by voice:
> "system check kro, notepad mai system ke baare mai likh kr teams kholo or neeraj pandey ko send kro"

The cycle was: the owner runs the task → the agent reads the log → fixes → restarts.

| Run | What went wrong | Fix |
|---|---|---|
| 05:32 | All AI models out of quota; local llama3.2 timed out after 180 s | Wait for a per-minute limit (about 60 s) and retry the same model before going to a local model. Hinglish→English translation moved to the small model. Planner prompt cut from 21k to 12k chars (MCP tools listed compactly). |
| 05:45 | Said "Completed" after only 4 steps; no step logs | Each ReAct step now logs action, params, ok/verified, window and output; the final answer is logged too. |
| 05:53 | Typed 244 chars into the owner's older **private** Notepad tab | Private windows (password, OTP, bank, …) are refused and masked in logs. ULTRON remembers the window it opened itself. Typing timeout scales with text length. Steps per task: 8 → 14. A "PC RIGHT NOW" snapshot (windows, hardware, services) and an action journal are added to every step. Notepad text goes into a new .txt file. |
| 06:24 | `notepad file` shell command blocked the desktop app; "Neeraj Pandey" + Enter went into **Rajendra Arora's** Teams chat | Typing + Enter / Send in chat apps needs the user's OK. GUI app launches are rewritten to `Start-Process`, so they don't block. qwen runs with `reasoning_effort: none`, max 900 tokens. |
| 06:48 | `press_enter: "false"` (a string) pressed Enter; "hii" went to Rajendra | String booleans are read correctly. ULTRON refuses to type into a Teams chat whose person is not in the task. The confirmation shows "Will send in: <chat>". |
| 07:10 | Owner asked for a fixed task, and for models with more tokens first (local first) | `data/model_routing.json` reordered local-first (backup in the scratchpad). New fixed recipe `recipe.system_report_teams`. |
| 07:17 | Owner: if there's no email, it should still do it by GUI | Recipe got a GUI path for Teams. |
| 07:23 | Recipe's GUI path: Ctrl+E did not focus search, so the name was pasted into Rajendra's chat and sent. It then falsely said "Nothing was sent". | Rewritten with UI Automation focus checks: no key is pressed unless the right box has focus, and success is reported only when the message is seen in the chat. ReAct now searches the web for how-to steps when stuck. |

**Stuck tasks:** stuck tasks in `organizer_tasks` from these runs show as "running" or "Failed"; that is history, not live work.

## 4. What exists now (all uncommitted)

### Model routing (`BotBackend/data/model_routing.json`)

| Chain | Order |
|---|---|
| chat | ollama llama3.2 → ollama qwen3-vl:8b → groq gpt-oss-20b → groq qwen3.8-27b → groq gpt-oss-120b → freeLLMModels → Gemini (OpenAI disabled) |
| planner | ollama llama3.2 (180 s) → gpt-oss-20b → qwen → gpt-oss-120b → freeLLMModels → Gemini |
| vision | qwen3-vl:8b → moondream → groq qwen → Gemini |

- **Speed tradeoff:** local models run on CPU here, about 70 s per planner step, and llama3.2 often picks weak steps.
- **Groq free tier:** gpt-oss-120b and qwen allow 100 requests/day each; qwen also has 7000 input and 1000 output tokens/min. gpt-oss-20b allows 200k tokens/day. Gemini allows 20 requests/day.

### Fixed recipe – `BotBackend/app/nexus/application/recipes.py`

**Action and routing**
- Action `recipe.system_report_teams(person, note?)`. It is registered in `registry.py` and is DANGEROUS (needs confirmation) in `policy.py`.
- `FastIntentRouter.match_plan` (`fast_router.py`) sends Hinglish or English phrasings ("system … teams … <name> ko send", "send it to <name>") straight to it, with no AI planning.
- The orchestrator passes `user_id` (for `recipe.*`) and `confirmed`.

**Steps**
1. Read system details with psutil.
2. Save `Desktop\ULTRON System Report <date time>.txt`.
3. Open it in Notepad (detached, so nothing blocks).
4. Open the person's chat, using the first route that works:
   - **Email in Contacts:** a `msteams:/l/chat/0/0?users=<email>&message=<report>` link opens the chat with the report typed in.
   - **No email:**
     1. Bring Teams to the front.
     2. Click the person's 1:1 chat in the chat list (UIA TreeItem "Chat <name>"; group chats excluded).
     3. If the chat is not in the list, focus Teams search through UIA (`ms-searchux-input`) and type only after checking focus.
     4. Exactly one search match → click it. Several matches → stop and ask for the email.
5. Check the window title is "Chat | <name> | Microsoft Teams".
6. Focus the message box (`new-message-*`) through UIA, then:
   1. Paste the report.
   2. Check the title and focus again.
   3. Press Enter.
   4. Report success only when a chat message containing the report's first line appears.

The owner's clipboard is restored afterwards. A live read-only check found Neeraj's 1:1 chat in the list without clicking.

### ReAct loop (`orchestrator.py`, `execute_react_loop`)

**Each step's prompt now includes**
- the "PC RIGHT NOW" snapshot (`app/nexus/infrastructure/situation.py`);
- the user's window from before the task;
- the last 8 journal actions.

**Safety**
- Private-window refusal and masking (`situation.py`, `windows_background.py`).
- Chat-send confirmation; wrong-chat refusal.
- The `press_enter` string is read as a real boolean.
- GUI launch detach (`notepad X` → `Start-Process`).

**When stuck:** if 2 steps in a row fail (or replies are unreadable), it searches the web: "how to <task> in <app> on Windows 11 step by step".
- Emails, phone numbers and quoted text are removed from the search.
- At most 2 searches per task; switch: `REACT_WEB_HELP`.
- The tips go into the next prompt.

**Finishing:** "done" still needs evidence (`_missing_evidence`); `REACT_MAX_STEPS = 14`.

### Providers

- **`providers/llm/orchestrator.py`:** per-minute limit wait (up to 65 s), then one retry before any local model.
- **`providers/llm/groq.py`:**
  - 429 errors keep their limit details;
  - qwen3 runs with `reasoning_effort: "none"` and max 900 tokens.
- **`utils/translation_helper.py`:** translation tries the small Groq models first (`TRANSLATION_GROQ_MODELS`).
- **`config.py`:** new settings `TRANSLATION_GROQ_MODELS`, `REACT_MAX_STEPS`, `REACT_WEB_HELP`.

### Tests added (all pass)

| File | Tests |
|---|---|
| `tests/test_rate_limit_wait.py` | 4 |
| `tests/test_situation_awareness.py` | 12 |
| `tests/test_recipe_system_report_teams.py` | 20, including the 07:23 bug: no keys when search is not focused, no Enter in someone else's chat |

The last wider subset gave 95 passed and 1 failed. The failure is DB-only (no SQL Server from the Bash tool).

## 5. Open items / next steps

**Owner to do now**
1. Delete the wrong messages in **Rajendra Arora's** Teams chat: "Neeraj Pandey" (sent twice) and "hii".
2. Close leftover Notepad windows (`system_report.txt`).
3. Remove the 244 stray chars from the private Notepad tab.
4. Consider changing the app password that leaked into a window title.

**Not yet verified**
- The new Teams recipe has **not yet sent a real message**. The next step is for the owner to run the task again and for the agent to check the log.
- Teams has 7 "Neeraj Pandey" users. The recipe uses the existing 1:1 chat. For full reliability, add Neeraj's work email in ULTRON Contacts (Neeraj is not in Contacts now).

**After the new functionality is complete**
- Full pytest from a Terminal-panel tab (it has DB access).
- `npm test` and `tsc`.
- Cypress live QA.
- Update `ULTRON_BUG_REPORT.md`.

**Earlier unfinished items**
- `claude.delegate` UI panel and the Settings Claude section.
- Claude CLI install (needs the owner's approval).
- ULTRON as an MCP server; traces/eval; a "doctor" page.

**Known problems not fixed**
- `/speech/transcribe` has no auth.
- The WebSocket token appears in the access log.
- `npm run dev` is exposed on the LAN.
- VS Build Tools are broken, so Rust changes can't be built.
- The local faster-whisper model download fails (SSL), so STT uses Groq Whisper.
- Several MCP servers fail to connect at startup (fetch, notion, github-remote, brave-search, playwright).
- Tests write fake entries (for example `boss@example.com`, user_id 55) into the real `app.log`.
