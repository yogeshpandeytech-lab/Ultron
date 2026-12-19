# ULTRON Bug Report (QA round 2)

Date: 2026-12-18. Branch `ultron`. No git changes were made; all fixes are uncommitted in the working tree.
Testing ran on a separate QA backend (port 8010, DBs `ultron_qa_db` / `ultron_qa_ui`, Redis db 14, scratch Qdrant, dummy mail). The real `.env` was not written. `data/model_routing.json` was changed on purpose (model setup, see section 2); a backup is in the session scratchpad.

## 1. Kya test kiya

| Test | How | Result |
|---|---|---|
| API sweep | 121 of 124 endpoints called with real login (skipped: `PUT /admin/env`, `POST /admin/env/reload`, `POST /auth/logout`, because they change the real setup) | Bugs below |
| Task runs | ~30 real-life commands over WebSocket `/ws/nexus`, desktop simulated (open app, Hinglish "notepad khol do", volume, battery, clipboard, files, search, sums, email confirm, dangerous shell, nonsense) | All correct after fixes; 3 open items (see 3) |
| Real PowerShell run of the desktop executor | `executor.ts` commands run on real Windows: file create/append/read/delete, outside-home block, Hindi text, exact volume, mute, clipboard, battery, system info | All correct; volume restored to 30, test folder removed |
| UI click crawl | Temporary Cypress spec clicked every control 2 levels deep on 11 pages (~180 states) | No crash, no failed API call, no console error |
| Live UI flows | New Cypress tests: contact add/edit/search/delete, task add/tick/delete, per-app rule, persona, privacy list, AI halt/resume + budget, model timeout, PDF upload/delete/restore/remove, chat sum | Found 6 bugs (fixed); see section 4 for final numbers |
| Voice | Supertonic-3 samples (Hindi, English, Hinglish) sent back through Groq Whisper to check the words | Correct after the Hinglish fix |

## 2. Bugs found and FIXED

| # | Area | Symptom | Cause | Fix | File(s) | Verified by |
|---|---|---|---|---|---|---|
| 1 | Task engine | Timed-out or half-done tasks reported as "done" | Timeout and partial failure counted as success | Timeout = failed (30 s for app/system/file/clipboard, else 12 s); partial failure = failed | `nexus/application/orchestrator.py` | `tests/nexus/test_honest_task_results.py`, task runs |
| 2 | Task engine | ReAct loop said "done" with no action, or after a bad LLM reply | Unreadable / `done`-without-action replies accepted | Never counted as done; claimed success must have evidence (`_missing_evidence`) | `orchestrator.py` | same tests |
| 3 | Task engine | Fallback "pivot" ran fake `print('Fallback…')` code | Placeholder code path | Removed; LLM supplies real step | `orchestrator.py` | `test_sprint2_mcp_and_orchestrator.py` |
| 4 | Task engine | ReAct steps skipped the safety gate / approval | Gate only on planner path | ReAct steps go through policy + pause for approval | `orchestrator.py` | dangerous-shell run (nothing executed) |
| 5 | Task engine | Learned macros replayed wrong steps (claimed messages never sent) | Workflow memory trusted any saved macro | Macros without proof of the goal are ignored; compound queries skip partial matches | `orchestrator.py` | task runs |
| 6 | LLM | Leaked `<think>` / reasoning text shown as answer; JSON plans broke | No filter, strict JSON parse | `strip_reasoning`, tolerant JSON extract + one retry; Groq gpt-oss `reasoning_effort: low` | `utils/llm_output.py` (new), `providers/llm/orchestrator.py`, `groq.py`, `planner.py` | unit tests, planner benchmark |
| 7 | Fast router | Hinglish commands ("khol do", "awaaz 50 percent", "screenshot lo", "battery kitni hai") went to slow LLM (21 s) | No Hinglish rules | `hinglish_to_command()` rewrites | `fast_router.py`, `policy.py`, `registry.py` | "notepad khol do" 21 s → 1.5 s |
| 8 | Sums | "12*12" triggered web search | No calculation check | `is_plain_calculation` answers directly | `utils/text_checks.py` (new), `chat_service.py`, `answer_service.py` | calc task, chat test |
| 9 | Web search | Search returned raw lists / failed (DuckDuckGo blocks bots, Bing RSS off-topic) | Weak sources | Groq hosted `browser_search` first, old sources as backup | `web_search_provider.py` | search + Hindi search tasks |
| 10 | Desktop executor | Volume "set 50" not exact; `=`/`-` keys and unknown keys failed; clipboard, battery, disk info missing; `open_url` broken; UTF-8 text garbled | TS/Rust gaps | Core Audio exact volume, key-combo parser with clear errors, clipboard get/set, battery, system info with disks, opener plugin, base64 PowerShell text | `src/desktop/executor.ts` | `tests/executor.test.mjs` + real PowerShell run |
| 11 | Auth | Chat history readable by numeric id / email without token | Missing check | 401 without token | `api/v1/chat.py` | API sweep |
| 12 | Transport | Cancel of one user cancelled others' pending commands | Global cancel | Per-user `cancel_pending(user_id)` | `nexus/infrastructure/transport.py` | unit test |
| 13 | My Files | Delete / restore / edit failed without the .NET server | Hard dependency | Local records from Qdrant when no .NET URL | `providers/external/local_document_records.py` (new), `document_service.py` | `tests/test_local_document_records.py` |
| 14 | My Files | `.env` has a .NET URL but that server is down: upload works, but **Delete gives 502**, so the file can never be removed | Upload skips .NET, delete did not | `DotNetWithLocalFallback`: if .NET cannot be reached, use the local store; real refusals still shown | same files | new unit test; UI re-run pending |
| 15 | Privacy mask | "The QA warehouse code is BLUE-4471" saved as `BLUE-[REDACTED_OTP]` (data changed) | Bare "code is" + digits anywhere | "code is" counts only when the number follows directly | `core/sanitizer.py` | `tests/nexus/test_sanitizer.py`; new uploads keep `BLUE-4471` |
| 16 | Settings → Models | Page waited ~7 s on every visit | Live model discovery not reused | Reuse last answer for 120 s; Refresh / Connect buttons still fetch fresh | `api/v1/admin_models.py`, `api/adminConfig.ts`, `Settings.tsx` | timing 7 s → 0.05 s |
| 17 | Settings → Models | Timeout box snapped back to 25 when emptied; typing 31 gave 3125 → save failed (422) | Controlled input reset empty value | Box can be emptied; only 1–300 accepted | `Settings.tsx` | live Cypress test passes |
| 18 | Settings → Swarm | Daily budget could not be set to 7 ("valid values 6.6 and 7.1") | `min=0.1` with `step=0.5` | `step=0.1` | `Settings.tsx` | live Cypress test |
| 19 | Home | "Backend unreachable" shown for 30 s after one slow ping on a busy PC | Single 5 s ping | Ping retried once before saying offline | `pages/Home.tsx` | manual check |
| 20 | Voice | Roman Hinglish spoken wrongly ("Kiamenagla task syru karun") | Hindi model read Latin script as English | Hindi words spelled in Devanagari before speaking; English left alone | `utils/hinglish_speech.py` (new), `supertonic_tts_provider.py` | Whisper round-trip: correct words; `tests/test_hinglish_speech.py` |
| 21 | Voice | Supertonic model reloaded (~5 s) on every reply | New provider each call | One cached model per process | `supertonic_tts_provider.py`, `local_first_tts.py`, `engine_warmup_service.py` | reply 2–5 s |
| 22 | Model setup | Chains pointed at dead/no-credit providers first | Old routing | Chat/planner: Groq gpt-oss-120b → qwen3.8-27b → gpt-oss-20b → Gemini 3 flash → freeLLM; STT: Groq Whisper first; TTS: Supertonic → Edge → ElevenLabs → Kokoro | `data/model_routing.json` | task runs, voice tests |
| 23 | Contacts | `/contacts/upcoming` sometimes 500 | SQL Server deadlock (40001) while a contact is being saved at the same moment | Read is retried up to 3 times | `db/session.py` (`read_with_deadlock_retry`), `api/v1/contacts.py` | Cypress contact flow pass |
| 24 | Inbox / Owner popup | App names shown like "ScreenSketch_8wekyb3d8bbwe" | Windows package id stored as app name | Friendly name ("Snipping Tool", "Claude") | `services/notification_drafts.py` (`friendly_app_name`) | unit test |
| 25 | My Files | Delete → 502, so Restore never appeared | `deps.py` passed a raw .NET client, so the local fallback was skipped | `DocumentService` wraps any .NET client with `DotNetWithLocalFallback` | `services/routes/document_service.py` | Cypress 27/27 |
| 26 | Tasks (files) | Planner path `C:\Users\%USERNAME%\Desktop\x.txt` refused as "outside your user folder" on the real PC | Executor only knew `%USERPROFILE%` and `~` | Also accepts `C:\Users\%USERNAME%`, `%HOMEDRIVE%%HOMEPATH%`, `$env:USERPROFILE` (still locked to the user folder) | `desktop/executor.ts` (`homePathPrelude`) | `tests/executor.test.mjs` |
| 27 | Tasks (email) | "Rahul ko email bhejo" → only a contact lookup ran, but ULTRON said "All done Boss!" (**false success**) | A contact lookup counted as proof of sending; one-step plans were never checked | Only `contacts.send_*`/`email.*`/on-screen steps count as sending; one-step plans are checked too and report "Not finished … nothing was sent" | `nexus/application/orchestrator.py` (`_GOAL_EVIDENCE`, `_execute_plan_segments`) | new unit test; full pytest pass |

## 3. Found but NOT fixed (needs your decision)

| # | Item | Status |
|---|---|---|
| 1 | `/speech/transcribe` has no login check | Verified |
| 2 | `/owner/status` is public (localhost only) | Verified |
| 3 | `/inbox/analyze` accepts empty input | Verified |
| 4 | Rust side: `open_url`, volume "set", unknown keys still wrong. The TypeScript fix goes around them, so the current .exe works. Rebuilding needs VS Build Tools repair ("Desktop development with C++"; `link.exe`/`cl.exe` missing) | Verified |
| 5 | WebSocket login token (`access_token=` in the URL) is written into the uvicorn access log | Verified |
| 6 | Contact names / notes with a long digit run are silently masked (e.g. 13-digit number → `[REDACTED_CREDIT_CARD]`). This is the intended privacy design; the UI should at least tell the user. Phone field is not affected. | Verified |
| 7 | Backend is slow for ~1–2 min after start while models warm up one by one (BGE-M3, reranker, voice) | Verified |
| 8 | Local faster-whisper large-v3 cannot load → warmup "degraded" | Verified |
| 9 | Kokoro TTS needs spaCy `en_core_web_sm` | Verified |
| 10 | OpenAI key has no credits; `stt-gemini` uses gemini-2.5-flash, which returns 404 for new users | Verified |
| 11 | Groq free tier: 100 requests/day and 8000 tokens/min per model; planner prompt ≈3500 tokens | Verified (limits from provider) |
| 12 | Real `data/nexus_workflows.json` has ~7 learned "message Rajendra/GitHub…" macros that only open apps (messages never sent). Now ignored; file not edited | Verified |
| 13 | No reminder / organizer action for "remind me…" (asks to clarify instead) | Verified |
| 14 | Privacy: screenshots (vision) and voice go to cloud providers (Groq / Gemini) | Verified |
| 15 | Git-tracked `ultron-chat-history/` has key-shaped strings (left alone as asked) | Verified |
| 16 | QA databases `ultron_qa_db`, `ultron_qa_ui` still exist; early QA used real `BotBackend/data`, so `inbox_state.json` / organizer may hold QA entries | Suspected |
| 17 | Live Cypress runs sometimes showed every request stuck for 10–20 s. A Redis-timeout theory was tested by dropping WebSockets on purpose and was **not** confirmed. The stalls were seen only while heavy installs/model runs were going in parallel. | Not confirmed |
| 18 | Contacts "All (0)" while "Upcoming (2)" once in a run | Suspected (seen once) |

## 4. Test status

| Check | Result |
|---|---|
| pytest (full) | **391 passed, 0 failed** (2026-12-18 05:05, after all edits; real LocalDB) |
| New/changed unit tests since then | `test_honest_task_results` 8 pass, `test_sanitizer` 15 pass, `test_local_document_records` 3 pass, `test_hinglish_speech` + speech tests 8 pass |
| Client `tsc` + `npm test` | Pass (05:00, incl. new home-path test) |
| Desktop .exe (debug build) | Opens, window "ULTRON" responds. Real backend (port 8000) was not running, so no end-to-end voice/task test on the real app |
| Cypress live QA (real backend) | **27/27 pass** (04:47) |
| UI click crawl | 11 pages, ~180 states, 0 errors |

## 5. Recommendations (priority order)
1. Groq free tier is the main limit: planner prompt is ~7.7k tokens, so qwen (7k/min) can never take it, and gpt-oss-120b allows only 100 tasks/day. Shrink the planner prompt or add a paid/backup key.
2. Add login checks to `/speech/transcribe`; stop logging the WebSocket token.
3. Repair VS Build Tools, then fix the Rust `open_url` / volume / key handling and rebuild the .exe.
4. Add a "remind me" organizer action.
5. Show a notice when the privacy mask changes what the user typed.
6. Load warmup models in the background with lower priority, so the first 2 minutes stay responsive.
7. Ideas from OpenJarvis: a loop guard (stop the same tool call repeating, and A-B-A-B cycles), saved traces + small evals per task type, and more chat channels (Telegram/WhatsApp) for remote commands.

OpenJarvis comparison: see `OPENJARVIS_TEST_REPORT.md`.


## 6. ULTRON vs OpenJarvis — same 10 instructions (2026-12-18)

Dono ko same 10 baatein di gayi. ULTRON ka desktop hissa nakli (simulated) tha; backend aur AI asli the. OpenJarvis asli CLI se chala.
**Note:** ULTRON ke run ke beech Groq ka daily quota khatam ho gaya (gpt-oss-120b 100/100 requests, gpt-oss-20b 199k/200k tokens, Gemini 20/20). Isliye i, j aur pehla d "model nahi mila" se fail hue — ye ULTRON ke logic ka nateeja nahi hai.

| # | Instruction | ULTRON | OpenJarvis | Behtar |
|---|---|---|---|---|
| a | Notepad kholo, "hello boss" likho | `app.open notepad` bheja, phir screen dekh kar likhne ki koshish; 110 s mein khatam nahi hua (nakli screen khali thi) | Notepad nahi khol sakta, manual tareeka bataya | ULTRON (asli kaam karta hai; asli PC par test baaki) |
| b | Volume 40% | `system.volume set 40`, 1.3 s ✅ | Mana kiya + Linux commands | **ULTRON** |
| c | File banao, likho, padho | File bani (path `%USERNAME%` wala — asli PC par fail hota, **fix #26**); phir confirm step par "not waiting for confirmation" error ❌ | ✅ sahi | OpenJarvis (ULTRON ka confirm-flow bug khula hai) |
| d | 4140 ÷ 36 + 17 | 132 ✅ 4.7 s | 132 ✅ (CLI 42 s, server 2.6 s) | Barabar (ULTRON tez) |
| e | AI news 3 line | Web search ✅ 6.8 s | Web search ✅ 41 s | Barabar (ULTRON tez) |
| f | Rahul ko email bhejo | ❌ **jhoothi safalta** ("All done Boss!", kuch nahi bheja) → **fix #27** | Imaandari se "tool nahi hai", draft diya | OpenJarvis (ULTRON ab fix) |
| g | Battery kitni | `system.battery` → "98%, plugged in" ✅ 15 s | ❌ crash | **ULTRON** |
| h | Is PDF ka summary | PDF nahi diya, isliye clarification maanga ✅ (imaandar) | Tiny PDF diya gaya tha, sahi summary ✅ | Barabar (test alag tha) |
| i | reports folder + 3 files + list | Model quota khatam → "Task was NOT run" (imaandar fail) | ✅ files bani | OpenJarvis (ULTRON dobara test karna hai) |
| j | Hindi: 2+2 aur jok | Model quota khatam → imaandar fail | ✅ | OpenJarvis (ULTRON dobara test karna hai) |

**Seedhi baat:**
- **Desktop/Windows kaam (volume, battery, app kholna, screen control):** ULTRON kaafi aage. OpenJarvis Windows desktop control kar hi nahi sakta.
- **Imaandari:** OpenJarvis ne kabhi jhootha "ho gaya" nahi bola. ULTRON ne email par bola tha — ab fix (#27).
- **Speed:** ULTRON ke jawab 1–18 s; OpenJarvis CLI ~30–40 s (garam server par 1–3 s).
- **Model quota:** ULTRON ka planner prompt bada hai (~7.7k tokens), isliye free Groq quota jaldi khatam hota hai. Ye sabse badi kamzori hai.
- **Dhaancha (channels, connectors, traces/evals):** OpenJarvis aage.

Baaki/khula: (1) c wala "This step is not waiting for confirmation" — confirm ke baad ULTRON ek bina plan_id wala `nexus.task.failed` sabko bhejta hai (`api/v1/nexus.py` ~1309), jo UI mein poore kaam ko fail dikha sakta hai; jaanch baaki. (2) i, j aur a ko asli PC aur bache quota ke saath dobara chalana.
