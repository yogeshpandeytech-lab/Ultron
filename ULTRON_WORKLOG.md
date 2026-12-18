# ULTRON Worklog (QA, speed, UI polish)

Dates: 2026-12-17 to 18. Rules followed: no commits or other git changes, no feature or idea changes.

## How testing was isolated
- Separate databases `ultron_qa_db` and `ultron_qa_ui` on LocalDB, Redis db 14/15, scratch Qdrant folder, dummy API keys and email.
- QA servers ran on ports 8010 and 1430. `.env` was not modified.

## Results
| Check | Before | After |
|---|---|---|
| Backend tests | 358 pass, 3 fail (QA services) | 360 pass, 1 fail (needs a real AI key) |
| Frontend unit tests and build | pass | pass |
| Cypress, existing 4 specs | 26 / 42 | 42 / 42 |
| Cypress, new live spec (real login and API) | none | 18 / 18 |
| First JavaScript bundle | 661 kB (199 kB gzip) | about 342 kB (109 kB gzip) |

## Changes made
### Bugs
1. `/ws/nexus` crashed with `UnboundLocalError: early_transcriber` when setup failed early (`api/v1/nexus.py`).
2. A task with no plan summary crashed the orchestrator (`orchestrator.py`).
3. Qdrant health check always failed in embedded mode and blocked the server for about 2.5 s (`health_service.py`).
4. Home page crashed on a partial warmup or upcoming-dates reply (`adminConfig.ts`, `contacts.ts`).
5. MCP tool names were invisible in Settings (zero width).
6. Phone width: telemetry text clipped, Home and Devices scrolled sideways.
7. A crashed page now shows a Reload card; sidebar and STOP stay usable (`ErrorBoundary.tsx`).

### Speed
- Pages load on first visit (smaller first bundle).
- SQL statement logging now has its own `SQL_ECHO` setting, off by default. Measured about 6.7 ms to 5.0 ms per trivial query on the QA setup. Set `SQL_ECHO=true` to see queries again.

### Tests
- New `cypress/e2e/ultron_live_qa.cy.ts` (skipped unless QA credentials are passed).
- Old specs: unstubbed calls are now stubbed, stale assertions fixed, backend URL configurable.
- One stale backend voice test updated.
- `vite.config.ts`: proxy target can be set with `ULTRON_BACKEND_URL`.

## Open problems (not fixed)
1. **First login once timed out after 30 s**; the retry took 0.3 s. Another cold login took 8.7 s. Cause not found.
2. **Supertonic voice model is not downloaded.** Every warmup retries the download (about 400 MB) and it failed with an SSL error.
3. Other warmup failures on this PC: local Whisper does not load; Kokoro lacks spaCy `en_core_web_sm`.
4. Engine warmup takes about 75 s to 2.5 min.
5. Mouse-takeover pause only sees mouse movement inside ULTRON's own window.
6. Login page stores the password on the device when "Remember password" is ticked (ticked by default).
7. `ultron-chat-history/` is in git and contains strings shaped like API keys. Left alone as asked.

8. `tests/test_auth_and_limits.py` is excluded by the project's pytest settings; run directly, its tests fail (not investigated).
9. The Windows notification watcher stores real PC notifications in whichever database the backend uses, including `ultron_qa_ui`. Drop that database when you no longer need it.

## Not tested
- The Tauri desktop app itself: real mouse/keyboard control, screen capture, wake word, microphone.
- Real AI, speech-to-text and email providers, so answer quality and answer speed are unmeasured.
- Creating contacts, uploading files, remote control between two devices.

## Product limitations
- Windows only for desktop control; the browser build cannot control the PC.
- Multi-step tasks are capped at 8 steps, with a model call per planned step.
- Needs Redis (via WSL), SQL Server LocalDB and several model downloads to run fully.
- Without a working cloud key or local model, chat cannot answer.

## OpenJarvis comparison
Source: README and docs of https://github.com/open-jarvis/OpenJarvis. Its code was not read.

OpenJarvis is a Stanford research framework for local-first personal agents (Apache-2.0). Its docs show no screen, mouse or app control and no wake-word voice loop, which ULTRON has. It is stronger at measuring and routing.

| Idea | What ULTRON would gain | Effort |
|---|---|---|
| Per-turn timing record: speech-to-text, first token, first audio, tools | Shows where the delay really is. Do this first. | Small |
| Skip providers known to be unhealthy | No waiting on dead keys before the fallback | Small |
| Direct answer path for plain questions, no tool loop | Faster small talk | Medium |
| Cap on memory added to each prompt | Shorter prompts, faster replies | Small |
| Cheap rule-based router: short commands to a small model | Lower delay and cost | Medium |
| Scheduled jobs such as a morning digest | Proactive help | Medium |

ULTRON already has parts of these (fast intent router, provider fallback chain, pipeline telemetry), so check each against the current code before building.

## Skydive
See `skydive_vs_ultron_comparison.md`. That file is out of date where it says ULTRON has no mouse-takeover pause.

## Round 2 (2026-12-18): tasks, every page, models, voice, OpenJarvis
Full list of bugs with causes and files: `ULTRON_BUG_REPORT.md`.

### What was done
- About 30 real-life commands run end to end; ULTRON now reports failures and timeouts honestly instead of "done".
- Desktop executor checked on real PowerShell (files, volume, clipboard, battery, system info).
- Every page clicked through (11 pages, ~180 states): no crash or failed call.
- New live Cypress flows that save, reload and delete real data on each page; they found 6 bugs (OTP over-masking, slow model list, timeout box, budget box, false "offline", file delete with the .NET server down).
- Model routing set to working providers (Groq first, Gemini/freeLLM fallback; Groq Whisper for speech).
- Voice: Supertonic-3 downloaded and checked (hash verified). Hinglish now spoken correctly; model loaded once.
- OpenJarvis downloaded to `Desktop\open jarvis` and installed in its own `.venv` (`jarvis` 1.0.0 runs).

### Still open
See section 3 of `ULTRON_BUG_REPORT.md`. Full pytest and Cypress need a final rerun.

### Round 2 — paused 2026-12-18 ~04:30 (usage limit)
Naye fixes (is round ke aakhir mein):
- Contacts `/upcoming` + list: SQL Server deadlock (40001) par 500 aata tha. `read_with_deadlock_retry` (app/db/session.py) ab 3 baar retry karta hai.
- Inbox/presence mein app ke naam "ScreenSketch_8wekyb3d8bbwe" jaise aate the. Ab `friendly_app_name` (notification_drafts.py) "Snipping Tool"/"Claude" dikhata hai; test jod diya.
- ReAct test ka goal "Open WhatsApp and send message" se "Open WhatsApp" kiya. Sirf app kholne se "send message" wala goal pass nahi hona chahiye.
- Cypress files test: Presence popup Delete button ko dhak leta tha, ab test pehle Dismiss karta hai. UX note: popup list ke buttons dhak leta hai.
- OpenJarvis: setup + a–j real-life test ho gaya; report `Desktop\open jarvis\OPENJARVIS_TEST_REPORT.md` mein.

Baad mein karna (pending):
1. Cypress live QA: 26/27 pass (04:35). Bacha failure: Files page par Delete ke baad "Restore" button 20 s mein nahi dikha (ultron_live_qa.cy.ts:251). Jaanch baaki: app bug hai ya test ka selector.
2. Full pytest Terminal panel se (`scratchpad\pyt.ps1`); naye edits ke baad run nahi hua.
3. Real desktop .exe test (vite 1420 + debug exe).
4. ULTRON_BUG_REPORT.md mein Cypress number + naye 2 fixes bharna; ULTRON vs OpenJarvis tulna wala final section.
- Files delete→Restore failure ki jaanch: wajah app ka bug nikla, test ka nahi. `deps.py` raw `DotNetDocumentClient` deta tha, isliye fallback lagta hi nahi tha aur .NET band hone par DELETE 502 deta tha. Fix: `DocumentService` ab di gayi .NET client ko bhi `DotNetWithLocalFallback` mein lapet-ta hai (document_service.py). Document tests: 7 pass. Live Cypress rerun abhi baaki (QA backend restart karna hoga).

### Round 2 — test agent (2026-12-18 ~05:15)
- Cypress live QA: **27/27 pass** (Files delete fix ke baad).
- Full pytest (Terminal c4, asli LocalDB): **391 passed, 0 failed**. `npm test` + `tsc`: pass.
- Same 10 instructions (OpenJarvis wale) ULTRON par chalaye; table ULTRON_BUG_REPORT.md §6 mein.
- Naye fixes: #26 executor `%USERNAME%` home path (executor.ts `homePathPrelude` + test), #27 email par jhoothi safalta (orchestrator.py `_GOAL_EVIDENCE` + `_execute_plan_segments` evidence check + test).
- Groq quota khatam: 120b 100/100 RPD, 20b 199k/200k TPD, Gemini 20/20, qwen 7k ITPM < planner prompt 7.7k. i, j ko kal dobara chalana.
- Desktop debug exe khula aur respond kiya; asli backend (8000) band tha, isliye end-to-end nahi hua. Vite tab aur exe dono band kar diye.
- Note: QA backend (tab c5) 05:03 par ruk gaya tha (kisne roka, pata nahi); maine dobara shuru nahi kiya.
- Note: `npm run dev` vite saare network interfaces par sunta hai (LAN par dikh sakta hai).
- Khula: confirm ke baad "This step is not waiting for confirmation" (bina plan_id wala task.failed) ki jaanch.

## Round 3 – "Teams to Neeraj" task got stuck (2026-12-18)
- Log showed: step 1 ran, step 2 failed because every cloud model was out of quota and local llama3.2 timed out after 180 s.
- Fix 1: `providers/llm/orchestrator.py` – a per-minute limit (TPM/ITPM/RPM) is no longer a 60 s cooldown; ULTRON waits for the reset (max 65 s) and retries the same model once, before trying slow local models.
- Fix 2: `providers/llm/groq.py` – 429 errors keep the limit type and "try again in" time that sat past the 200-char cut.
- Fix 3: `utils/translation_helper.py` + `TRANSLATION_GROQ_MODELS` – Hinglish→English uses small models (gpt-oss-20b, qwen) first, so the planner's gpt-oss-120b daily quota isn't spent on translation.
- Fix 4: `nexus/application/registry.py` – MCP tools are listed by name only, grouped by server (max 25 each), to shrink the ReAct prompt (it was ~21k chars with 10 MCP servers).
- Tests: `tests/test_rate_limit_wait.py` (4 new) + targeted subsets: 42 + 47 passed. Full suite not run yet (by user's request).

## Round 3b – ULTRON typed into the wrong Notepad tab (2026-12-18)
- Run log: system.info ok → app.open notepad ok → input.type_text timed out (12 s) → code.exec failed (no `pynput`) → background.type wrote 244 chars into the user's older, unsaved Notepad tab whose title held a private note. Task ended "Failed" honestly; Teams was never reached.
- Fix: background click/type/scroll/UIA refuse windows whose title looks private (password, PIN, OTP, token, bank…); reported titles are replaced by "[private … window]". The private title was removed from `logs/2026-12-18/app.log`.
- Fix: background input targets the window ULTRON itself opened (remembered after `app.open`) before any other window of that app.
- Fix: command wait time grows with text length for typing (12 s + 0.12 s/char, max 180 s).
- Fix: ReAct step limit is now `REACT_MAX_STEPS` (default 14, was hard-capped at 8).
- New `app/nexus/infrastructure/situation.py`: before every step ULTRON sees what is in front, other open windows, hardware (CPU, RAM, disk, battery, network, displays), busy apps and key services; plus the user's window from before the task, and its own recent actions from `data/action_journal.jsonl` (last 500 steps, secrets masked).
- Prompt rules: read "PC RIGHT NOW" first; never touch [private] or the user's own window; write Notepad text via a new .txt file.
- Every ReAct step and the final answer are logged ("ReAct step N: …", "ReAct done …").
- Tests: `tests/test_situation_awareness.py` (7) + targeted: 65 passed. Wider NEXUS subset from Bash: 230 passed; 15 fail/error only on DB (pyodbc 08001) and the Qdrant folder locked by the running backend.

## Round 3c – Teams message went to the wrong chat (2026-12-18)
- Run log: file.create on the Desktop worked (new Notepad rule followed). Then `system.shell_exec "notepad <file>"` froze the desktop app: the shell waited for Notepad to close, so every later desktop step timed out (30 s). A background step typed "Neeraj Pandey" + Enter into the open Teams chat of another person (Rajendra Arora) without asking. The run stopped after 3 unreadable AI replies (qwen's 1000 output-tokens/minute limit cut replies short).
- Fix: typing + Enter, Enter, or a Send button in Teams/WhatsApp/Slack/Telegram/Discord/Outlook/Signal/Messenger/Skype/Zoom now waits for the user's confirmation (`_sends_chat_message`).
- Fix: shell commands that just start a windowed app (notepad, calc, explorer, teams, browsers, Office…) are rewritten to `Start-Process`, so the desktop app is not blocked (`_detach_gui_launch`, in `create_command_for_action`). No desktop rebuild needed.
- Fix: Groq qwen3 calls use `reasoning_effort: none` and max 900 output tokens.
- Prompt: how to message someone in a chat app (search, pick the person, check the chat header, never type into someone else's open chat).
- Note: Groq qwen also has a 100 requests/day limit; it was used up at ~06:40 (two of those were my format checks).
- Tests: 2 more in `tests/test_situation_awareness.py`; targeted 67 + 32 passed (only DB errors from Bash).

## Round 3d – "send hii to neeraj" typed into Rajendra's chat (2026-12-18)
- All cloud models out of quota; local llama3.2 planned (~70 s/step) and picked poor steps (ui.navigate, web.microsoft.com, unknown `code_agent`).
- Desktop app was still blocked by the earlier `notepad system_report.txt` shell call, so desktop steps timed out until that Notepad is closed (or the app restarted).
- The chat-send confirmation did appear and was approved, but it did not say which chat; the step sent "hii" in the open Rajendra Arora chat, and `press_enter: "false"` (a string) still pressed Enter.
- Fix: `background_type` treats string "false" as no Enter. Typing into a Teams chat whose header names someone not in the task is refused with a clear reason. The confirmation text now says "Will send in: <chat>".
- Tests: 2 more; 39 passed in the targeted set.

## Round 3e – Local models first + fixed Teams recipe (2026-12-18)
- `data/model_routing.json` reordered (backup: scratchpad `model_routing.before_localfirst.json`): chat = llama3.2 → qwen3-vl:8b → gpt-oss-20b → qwen3.8-27b → gpt-oss-120b → freeLLMModels → Gemini; planner = llama3.2 → gpt-oss-20b → qwen → 120b → freeLLMModels → Gemini; vision = qwen3-vl:8b → moondream → Groq qwen → Gemini. Local models run on CPU here (no GPU), ~70 s per planner step.
- New `app/nexus/application/recipes.py` + action `recipe.system_report_teams` (DANGEROUS, needs confirmation). FastRouter sends "system check … notepad … teams … <name> ko send" (Hinglish or English) straight to it, no AI planning: system details → Desktop .txt → Notepad → contact's email → Teams chat link with the report typed → check the chat header is that person → Enter.
- If the person has no email in Contacts, nothing is sent and ULTRON says so. Neeraj Pandey is not in Contacts yet.
- Tests: `tests/test_recipe_system_report_teams.py` (15) + router/policy/ReAct subset 70 passed.
- Recipe update: when the person has no email in Contacts, ULTRON now drives Teams itself: brings Teams to the front, picks the person's 1:1 chat from the chat list through UI Automation (not group chats), else uses Teams search (Ctrl+E → name → first match), checks the chat header, then Ctrl+R (message box) → paste report → Enter. The user's clipboard is restored afterwards. Any mismatch stops with "Nothing was sent". Tests: 16 passed. Dry run on this PC found "Chat Neeraj Pandey" in the list (without clicking).
- The general GUI fallback (UIA → Vision GUI loop) in ReAct was never removed; earlier GUI steps failed because the desktop app was blocked by the old Notepad shell call and the AI models were out of quota.

## Round 3f – Teams recipe sent the name into the wrong chat (07:23) – fixed
- What happened: the recipe's GUI path pressed Ctrl+E, but Teams search did not take focus, so Ctrl+V pasted "Neeraj Pandey" into Rajendra Arora's open chat and the next Enter sent it. Then it said "Nothing was sent", which was false. The chat-list click had also not opened Neeraj's chat (UIA Select only highlighted it).
- Fix (`recipes.py`): one UI Automation helper; no key is pressed unless UIA shows the right box has focus.
  - Open chat: click the person's 1:1 chat in the chat list (TreeItem "Chat <name>", group chats excluded) → check header.
  - Else Teams search: SetFocus on `ms-searchux-input`, verify focus, paste, Enter (opens results only). Exactly one person with that name → click; several → stop and ask for their email.
  - Send: header must be the person, focus must be the `new-message-*` box, paste, re-check, Enter; success only when a message starting with the report's first line shows up in the chat.
  - The email/link path uses the same checked send.
- ReAct: when two steps in a row fail (or replies are unreadable), it searches the web for "how to <task> in <app> on Windows 11 step by step" (emails, phone numbers, quoted text removed; at most twice per task; `REACT_WEB_HELP`) and adds the tips to the next prompt. The existing "done only with evidence" check stays.
- Tests: recipe 20, situation 12, wider subset 95 passed (1 failure = no DB from this shell). Live read-only check found Neeraj's 1:1 chat at the expected place without clicking.

## Round 5 – Every option used through the UI, then checked in the backend (2026-12-18)
- New spec `ultron-desktop-client/cypress/e2e/ultron_real_functions.cy.ts`: 30 tests. Each one uses an option through the UI and confirms it in the backend or after a reload.
- First visible run: 16 passed, 14 failed. Causes found so far, fixed in code:
  - Deny-List / Allow-List in Settings never reached the server (nothing called the PUT). Now stored and synced (`src/api/privacy.ts`). The backend's background tools obey the Deny-List too (`app/core/owner_privacy.py`).
  - Swarm: the UI dropped the backend's `agent_id`, so all agents got one shared id, looked "Custom", and the cloud agent was labelled "Local". Fixed both ways (`toAgentCard`).
  - Settings: a quick click was overwritten when the stored settings arrived (Persona, .env, Swarm). Controls now wait for them.
  - Chat search query: `_sanitize_rewrite` existed but was never called, so raw JSON or a model's "thinking process" was searched. Now parsed, and scratchpad replies move on to the next model.
  - Saved macros showed as "Untitled Macro, 0 steps"; built-in workflows were listed among them.
  - History of an old chat could land in a new chat when "New chat" was clicked while it loaded.
  - Briefing sent no task count. The "Owner Verified" card covered the chat box.
  - Plain sums are now computed exactly, without a model (`solve_calculation`).
  - A user closing the page mid-answer was logged as a server error.
- `ui.step` (find by name → wait → act once → check, like a Cypress test) now uses native UI Automation through `comtypes`: the PowerShell/.NET way could not see classic Windows controls. `tests/test_ui_step.py` 7/7.

### Round 5b – reruns of the same spec (2026-12-18, 18:50–19:30)
- Second full visible run: 24 passed, 6 failed. Rerun of only those six after fixes: 3 passed, 3 failed. The full spec has not been rerun since.
- Fixed and passing: PDF answers, Inbox Deep Analyze, Environment key (that one was a mistake in the test: names with KEY are masked on purpose).
- Still failing:
  - Picture question: the answer comes, but local vision (`qwen3-vl:8b` on CPU) needs more than 120 s. Vision order is local first, as the owner asked.
  - Remote task from a paired browser: the UI says "Only authenticated controller devices may dispatch remote tasks". The same steps sent by script are accepted (answer: target offline), so the fault is on the UI side or in the test. Cause not found.
  - Swarm: no `.swarm-subtask-item` appeared after a delegation. Cause not found.
- Code changed in this round:
  - `deviceStorage.ts`: two callers at once could each create a different device ID; now one transaction.
  - `chat_service.py`: a JSON object from the rewrite model is no longer used as the search phrase.
  - `notification_drafts.py`: Deep Analyze overwrote notifications that arrived while the model was thinking; a dismissed draft stayed hidden when analysed again.
  - `providers/llm/orchestrator.py`: a vision model that times out is skipped for 10 minutes.
  - New test `tests/test_inbox_analyze_keeps_state.py`; with the query-rewrite tests 3/3 pass.

## Round 6 – Real jobs on the desktop app, by voice, chat and task (2026-12-18, in progress)
- Cypress cannot drive a Tauri window. The window is WebView2, so `ultron-desktop-client/desktop-e2e/` starts the real `.exe` and drives it over the Chrome DevTools protocol:
  - `harness.mjs`: starts the app, real mouse/keyboard events, spoken WAV files as the microphone. Uses its own browser profile and a stand-in for the Windows password store, so the owner's login is not read or changed.
  - `probe.py`: asks Windows what happened (open windows, control text, speaker volume). Prints true/false, never window titles.
  - `speak.py`: makes the spoken commands with ULTRON's local voice.
  - `real_tasks.mjs`: the jobs (voice, "Hey Ultron", YouTube, Calculator, Notepad, WhatsApp, Teams). Chat-app jobs name only the owner's own "(You)" chat, and any request a test does not expect is declined.
- First results (19:20): "Set volume to thirty percent" by voice passed. "Open calculator" by voice, the Hindi volume command and "Hey Ultron" failed, and "youtube pe lofi music chalao" opened YouTube but no video was seen playing. Causes not found yet. The other jobs had no result yet.
