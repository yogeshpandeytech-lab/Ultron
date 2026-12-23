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

## 2026-12-20 – Phase 1, item 1: reuse the open YouTube tab (branch ultron-2026-12-20)

- Cause: `browser.open_url` always handed the URL to the browser, which opens a new tab.
- Fix: `src/desktop/youtubeTab.ts` (UI Automation on Chrome/Edge/Brave; Enter only after the address bar is confirmed focused), used by `executor.ts`; fast router sends `play: true`; prompt and schema updated.
- Checks: `tests/youtubeTab.test.mjs` passes, `tsc --noEmit` clean, router tests 8 passed. Live script run on real Chrome: first song PLAYING, second PLAYING in the same tab. Not run through ULTRON's UI.

**2026-12-20:** at the owner's request the STT chain is local first: `faster_whisper/small` (60 s; turbo is not fully downloaded, large-v3 took 66 s per clip, small 11 s), then Groq and the other cloud models. This is in `BotBackend/data/model_routing.json` (not in git). Accuracy on real Hinglish speech is not measured yet.

## 2026-12-20 – owner's screen recording: mic loop, cut-off speech, no command ran

- Commands failed: Redis (6379) was down (`Error 22 connecting`). Docker Desktop started; `/health/ready` now shows redis ok. Ollama started too.
- TTS cut off: the server sends `idle` right after the audio bytes, so hands-free reopened the mic and paused playback. The client now stays in `speaking` until playback ends and in `processing` after sending.
- Silent hands-free turns are cancelled (`audio.cancel`), not transcribed. Local "no speech" no longer falls back to cloud (it returned "The").
- Local STT timed out at 60 s: early partial transcriptions piled up and failed decodes retried at higher temperatures. Early STT is off when a local model is first; `temperature=0.0`.
- Hinglish/Devanagari "YouTube pe X gaana chalao" now goes straight to `browser.open_url` with `play`.
- Checks: related backend tests 76 passed, 1 failed (fixed, its file 4/4); `tsc` clean. Not yet tried by voice in the app. freeLLMModels (31415) is down.
- Voice replies are now synthesized and played sentence by sentence (`nexus.voice.audio_stream`); in hands-free, speaking over a reply interrupts it. Voice websocket/streaming tests 24 passed, `tsc` clean. Supertonic took about 3 s per sentence in a standalone timing. Not yet tried by voice.
- Media goals are now checked against Windows media controls: the planner sees Playing/Paused (`situation.media_sessions`), and the YouTube step reports PAUSED, after one play attempt, instead of claiming it plays. Situation tests 12 passed, youtubeTab test passed, script parses; the new script step has not been run live.
- Talk button: a short click made 0.06 s recordings. A click now keeps listening until silence (or a second click); holding still sends on release. `tsc` clean, not yet tried by voice. Restart the app after editing `NexusProvider.tsx`: hot reload leaves a blank window.
- 'Notepad kholo' took about 6 minutes: Whisper echoed its prompt once, 'Notepad, open.' missed the fast router, and ollama/llama3.2 sat for its 180 s timeout. Echo is now treated as no speech, that form is routed directly, and groq is first for chat/planner (ollama timeout 45 s). `data/model_routing.json` is local config; the previous copy is in the session scratchpad (`model_routing.before-groq-first.json`). 50 tests passed.
- 'Notepad kholo' opened in 25 s. Two longer turns (9.6 s, 14.3 s) were dropped as 'no speech': removed the local Whisper `initial_prompt` (it was being echoed), and 2 s or more of voice with no words now falls back to the next STT provider.
- Long Hindi turn came out as a repeating word and wake-word clips kept the backend near two busy cores: added `no_repeat_ngram_size=3` and allow one wake transcription at a time with 8 s between. 4 tests passed; `test_h1_canary_real_paths` failed on a SQL Server login timeout.
- Voice turns that the fast router does not already understand now go through `nexus/application/transcript_fix.py`: the model rewrites the transcript into a clear instruction (any STT provider), which is shown and then executed. Falls back to the raw text on failure. 28 tests passed; one live rewrite took 4.5 s.
- 'Subscribe' request was answered as small talk: screen actions (subscribe/like/follow/click) now go to the task planner, known Whisper-invented lines are ignored, and the chat, classifier and planner prompts list ULTRON's ways to act and forbid refusing. Local STT hearing voice without words (0.7 s+) passes the audio to the next provider; wake clips stay local. Three test files hung at teardown on real MCP reconnects (`retry_failed_in_background`, not from today's changes); with that stubbed they pass (11, 12, 6), after updating one outdated assertion in `test_phase3_ring_and_speech`. Not yet tried by voice.
- Voice 'Is channel ko subscribe karo aur like karo' was heard correctly but got a one-shot plan and no action. Screen actions now go straight to the ReAct loop, whose prompt says 'this channel/page' means the user's own open browser window (ui.step, not the separate browser.*) and to check the button state first. Intent replies wrapped as a tool call are unwrapped; if there is still no category, an order to the PC counts as Desktop_Task. One odd word in a sentence of 8+ words no longer makes it gibberish. Related tests pass; `test_jarvis_remembers` needs SQL Server (login timeout). Not yet tried by voice. Groq free tier header for gpt-oss-20b: 100 requests/day.

## 2026-12-20 – evening: live tests in the owner's open apps, and what they led to

Commands were typed into the real ULTRON app; results were checked through Windows (window titles, media state, files).

- Subscribe: new `infrastructure/youtube_subscribe.py` (`recipe.youtube_subscribe`). Live: subscribed, second time "already subscribed".
- Screen understanding without a GPU: new `infrastructure/screen_text.py` (window controls + Windows OCR), tools `screen.read` and `ui.click_named`. Local picture models were too slow or useless on this PC (moondream 40 s, qwen3-vl:8b over 240 s).
- "X par click karo" runs without a model. If X is not in the window, ULTRON says so and lists what it sees (16 s; before, it searched for over 3 minutes).
- Playing a song was reported as failed after 12 s although it played: browser steps now wait 30 s, or 60 s when a video must start.
- New `media.control` ("gaana roko", "gaana wapas chalao", "agla gaana"). Live: pause only.
- New `recipe.notepad_note` ("Notepad kholo aur usme X likho"): a new .txt on the Desktop, opened in Notepad. The first live try had failed after more than 8 screen steps.
- A question, an approval or a failure now brings ULTRON's minimized window back (`NexusProvider.tsx`). Not seen live yet.
- Speaking or typing during a task adds to it instead of cancelling it. Not tried live.
- Vision order in `data/model_routing.json` (not in git) is cloud first, so screenshots for picture questions go to Groq/Gemini before the local model.
- `tests/devices.test.mjs` passes again: its fake storage never reported a finished transaction.
- New Cypress spec `cypress/e2e/ultron_real_world.cy.ts`: 12 scenarios with a scripted socket (page only). The dev server left the page blank in 2 of 4 runs, so each test may start once more.
- Report with screenshots: `reports/ULTRON_Test_Report_2026-12-20.xlsx`.
- At the owner's request, work timeouts were roughly doubled: models (chat, planner, vision, STT, TTS in `data/model_routing.json` and the defaults), desktop commands, screen reads, web search and the app's own requests. Left as they were: device login (5 s), vault lock, health checks, and how long the mic waits for silence. Previous routing copy: session scratchpad `model_routing.before-longer-timeouts.json`. 107 related tests passed, 1 failed on an old expected value and was corrected (its file: 13 passed).
- OPEN: the backend sometimes answers nothing for 20-30 s, even `/health/live` (seen from curl twice and in two Cypress tests, two runs in a row). Cause not found.

### 2026-12-20 18:20 - CPU load, spoken updates, rate-limit waits
- CPU 95-97% came from the local picture model (qwen3-vl:8b) being warmed at start; now loaded only when needed. After restart: CPU 46-62%, RAM 17.4 GB. Cloud entries were only key checks at start, never held in memory.
- New spoken_status.py: during a voice request ULTRON says what it is doing after 8 s, then every 15 s. 69 targeted tests pass, tsc clean; NOT heard live yet.
- Groq clients no longer wait out a 429 (36 s and 21 s waits seen); the next model is used.
- "chalaye/chalaiye" take the direct song route; the transcript prompt got a similar-sounding-title hint (not tested live).
- MISTAKE: the 18:18 restart was sent together with the running-task check, so it cut off the owner's running request (last activity 18:18:27). Check first, restart in a later step.

### 2026-12-20 18:50 - Windows proof, GUI mode, hover text, speech
- New window_events.py: listens to Windows window events; app.open / app.close count as done only with a window shown / process gone. Checked with the real Calculator (0.6 s) and an app that does not exist (honest "nahi khula" after 20 s).
- GUI mode: 20 steps (was 12); an answer without an action no longer counts as done; "done" after a step with no effect is checked once on a fresh screen.
- All buttons have hover text (title).
- Local Whisper: anything not clearly English is decoded as Hindi with a command-word hint. Measured on 6 synthetic Hindi commands: about 6-9 s each, still misspells words. Groq whisper-large-v3-turbo: about 0.4 s and mostly right. Order NOT changed (owner chose local first); waiting for the owner's decision.
- Status lines are spoken from Devanagari text (Latin Hinglish was partly unclear). Normal replies are still spoken from Latin text.
- Tests: tests/nexus 266 passed, 8 failed, 7 errors (1 GUI test since fixed; the others seen were SQL Server login timeouts or the Qdrant folder lock); other set 36 passed, 1 failed, since fixed. tsc clean.

### 2026-12-20 18:57 - Laptop watch (off until the owner orders it)
- New app/services/laptop_watch.py and `recipe.laptop_watch`: "laptop par nazar rakho", "kya hua?", "jawab sunao", "jawab bhej do", "nazar rakhna band karo".
- Sources: the existing notification watcher, plus windows opened/closed and taskbar flashes pushed by Windows. Announces who wrote, never the message text. Sending goes through the normal task with its approval.
- Cost measured in a separate process: at most 0.08% of one core, about 31 MB. Real flashing window detected. 115 related tests pass. Not heard live yet, and no real message was used.
- Does not read inside an app by itself.
- Laptop check: built-in mic works. HP HD Camera drops off USB and returns every 1-2 s even when unused (16 times in 25 s); owner to do a full power-off, then driver, then service.

### 2026-12-20 23:05 - Why models became "unavailable" after a while
- Not memory: no out-of-memory error in today's app log; RAM was 16.4 of 31.8 GB.
- Causes: (1) at 20:28 the settings chose voice model large-v3-turbo, which is not fully downloaded, so every voice turn tried to download it for 1-2 minutes; (2) recordings that timed out kept running and piled up; (3) Groq openai/gpt-oss-20b had used its 100 requests per day and was still asked by the rewrite, translation and emotion code.
- Fixes: a voice turn never downloads (uses `small` or `base` from disk); one Whisper model in RAM and one recording at a time; timed-out recordings stop; a used-up Groq model is skipped for 15 minutes everywhere; picture models in Ollama leave memory after 2 minutes; emoji no longer break the Supertonic voice.
- 91 related tests pass. Real check: chosen large-v3-turbo falls back to `small`, RAM steady at 840 MB over 3 turns, but 11 s per short command.
- Demo video for showing others: paused by the owner. Draft spec ultron-desktop-client/cypress/e2e/ultron_demo_tour.cy.ts may exist, not verified.
- 23:15: Ollama itself was found stopped, so there was no local fallback. New app/services/ollama_keeper.py: the backend starts it without a window and checks once a minute.

### 2026-12-20 - Demo video
- reports/ULTRON_Demo_2026-12-20.mp4 (3:02, 1600x900, 5.3 MB): every tab, four sample jobs, real test numbers from the Excel report and what is still untested. Hindi voice by the local Supertonic model, Hinglish captions.
- Screens come from cypress/e2e/ultron_demo_tour.cy.ts (17 pass) with made-up people and scripted answers; it is not a recording of live work. Reports and this spec stay out of the GitHub copy.

### 2026-12-21 - Merged on GitHub
- Owner pushed ultron-2026-12-20 (commit 718a77e, 111 files) and merged PR #2 into main (22fe1a8). Checked: main equals the branch, no conflict markers, every pushed file matches the laptop copy. GitHub's `ultron` branch was not updated.
- push_to_github.ps1 still compares against the old `ultron` branch; next time base it on main.

## 2026-12-21 - Cypress run on branch ultron-2026-12-21-web-base-model
- Full run: 67 pass, 4 fail, 57 skipped (live specs need the QA password). Real-world 12/12, demo tour 17/17.
- The 4 failures in `ultron_complete_ui_test.cy.ts` (MCP Hub, Contacts, 2x Spotlight) came from the test setup, not the app: the backend refused the fake login, the app kept reopening sockets and signed out, and after about 15 tests the page's own requests never went out.
- Fix (test file only): a quiet fake WebSocket, and every `/api/v1/**` call stubbed in `beforeEach`. Two runs: 26/26 both times. `tsc` clean.
- Redis was down (rate limiter failing open); started with `scripts/redis_ctl.py`. Note: the running Redis reports `bind *` and protected-mode off, unlike the script's settings — check it later.

## 2026-12-21 22:00 - 5 real jobs typed into the real ULTRON desktop app (owner login, Chat page)
1. "battery kitni hai" - answered 100%. PASS, but it said "plugged in" while Windows/psutil report on battery (power_plugged=False). Check `system.battery`.
2. "calculator kholo" - Calculator opened (CalculatorApp.exe running, window event seen). PASS.
3. "Notepad kholo aur usme ULTRON test 21 December likho" - `ULTRON Note 2026-12-21 220134.txt` on the Desktop with the text. PASS.
4. "YouTube pe kesariya gaana chalao" - Kesariya page opened and played; the owner paused it before the check, so the "Paused" reading came from that. PASS.
5. "calculator band karo" - `app.close` needs approval; the chat only shows the text "requires operator confirmation", no Approve button appears on Chat or Voice & Tasks, so the task hangs as Running. FAIL. Aborted by hand; Calculator left open.

### 2026-12-21 22:20 - fixes from the 5 live jobs
- Approval from chat: a desktop task started in Chat that waited for approval only showed text, so it hung. `chat_service._forward_prompt_to_app` now also sends `nexus.task.waiting_confirmation` / `nexus.task.clarification` to the app, and the Approve & Run box appears. New `tests/test_chat_task_prompt.py` 3/3. (`tests/test_chat_service.py` was already broken: it imports a removed module.)
- `app.close` used `Stop-Process -Name calculator`, but the process is `CalculatorApp`: it now tries the exact name, then windowed processes whose name contains it (`executor.ts`).
- Battery: the charger state now comes from Windows' PowerLineStatus, not Win32_Battery.BatteryStatus.
- Live in the app after the backend restart: "calculator band karo" -> approval box -> Approve -> Calculator closed. "battery kitni hai" -> 92%, no false "plugged in". `tsc` clean.
- Still open: after an approval the result is not posted back into the chat thread (only the nexus channel gets it).

### 2026-12-21 22:30 - MCP servers (plugins)
- 10 configured. After installing `uv` from PyPI into Python 3.12 (owner approved; gives `uvx`), `fetch` connects: 7 connect, 3 fail (brave-search: no API key; notion-mcp and github-remote: no sign-in/token, HTTP error).
- No MCP tool call found in the logs from 16 to 21 December.
- Live: Chat "fetch plugin se https://example.com page padho..." went to the documents (Qdrant) route and answered "could not find an answer". The same goal as `/task` ran ULTRON's own `web.fetch` ("Extracted 171 characters"), not the MCP fetch tool, and did not say the first line.

### 2026-12-21 23:10 - "ye saari kamiyan theek karo" + live memory (all checked in the real app unless noted)
- Security: `/speech/transcribe` now needs login (live: 401 without a token). The WebSocket `access_token` is redacted on the `uvicorn.error` logger and handlers too (live: 0 tokens in today's log). Vite dev server listens on 127.0.0.1 only; `ULTRON_DEV_LAN=1` opens it to the LAN (UI not restarted yet, takes effect on the next `npm run dev`).
- Redis: Redis was never open to the network (Docker publishes it on 127.0.0.1 only). New `app/services/redis_keeper.py` restarts the Redis container, or launches Docker Desktop, when Redis is down (loopback REDIS_URL only).
- Approval from chat: the outcome after Approve/Decline now also appears in the chat thread that started the task (`post_outcome_to_chat`). Unit-tested; not re-run live this time.
- Plugins: a named connected plugin is used ("fetch plugin se ...", "github pe ..."; everyday names like time/memory need the word plugin/MCP). Live: chat -> `mcp__fetch__fetch` -> "Example Domain". Found on the way: the mood classifier crashed on "fetch" (the model tried to call a tool) and that sent every such chat to the documents route; a failed mood guess is now treated as neutral.
- Stuck task: owner guidance is added to the paused goal instead of replacing it; new button "Continue this task step by step" (`retry_task`).
- Live memory: new `app/services/live_memory.py`. Every request and its outcome from chat, voice, task bar, remote task and approvals goes to Redis `ultron:live_memory:<user>` (200 entries, kept 30 days, secrets masked). The step loop reads the last 8; "wahi dobara karo" style requests go to the step loop. Live: chat requests are in Redis.
- Empty answer: when the answer model returned an empty reply, chat showed "I could not find an answer" from the UI and the SQL save failed (NULL msg). It now gives a plain no-answer text, so the turn saves.
- Tests: test_chat_task_prompt 4, test_named_plugins 3, test_stuck_task_keeps_goal 3, test_redis_keeper 3, test_security_fixes_1221 3, test_live_memory 3, test_emotion_failure_is_neutral 1, test_contact_greeting_and_clarification all pass (that file takes ~3 min).
- Still open: STT stand-in model, 3 plugins need sign-in/keys, Teams send / voice approval / laptop watch not yet live-tested, VS Build Tools, QA password for 57 live tests.

## 2026-12-22 morning - last night's voice log, items 1-5 of "kar do", live checks

**Last night 23:36-23:41 (log `logs/2026-12-21/app.log`):** every voice try gave "No speech was detected", also 300-900 KB recordings. Groq Whisper and Deepgram also heard nothing, so the mic sent silence (only the built-in Intel mic is OK now; the Bluetooth headsets show Unknown). Before 23:38 `large-v3-turbo` timed out after 120 s each time: its download is incomplete (20 MB `.incomplete` in the HF cache). A Windows SAPI test WAV transcribes correctly. Change: `local_whisper_provider.py` checks the audio peak (`SILENT_PEAK`) and says the mic sent silence (`tests/test_silent_mic.py`).

**Fixed today (tests in brackets, all 39 tests in these files pass):**
- "Task in progress" stayed on: chat now forwards every `nexus.task.*` event to the app (`test_chat_task_prompt.py`). Live: bar clears.
- A web address in chat goes to the step-by-step task loop; a translation that refuses or loses the URL is ignored (`test_named_plugins.py`, `test_stuck_task_keeps_goal.py`). Live: "https://example.com ki pehli line batao" -> "Example Domain".
- Answer to ULTRON's question / "Continue this task" outcome now also reaches chat and live memory (`nexus.py _run_clarification`).
- "maine pehle kya kaha tha / mere pichle 3 kaam" is answered from live memory with exact requests and local times (`live_memory.asks_about_earlier`, `describe_recent`; `test_live_memory.py`). Live: checked.
- Closing Store apps: Calculator's window belongs to ApplicationFrameHost, so `buildCloseAppCommand` (executor.ts) now falls back to a name match. Live: approved "calculator band karo" -> "Closed CalculatorApp".
- Docker Desktop and Ollama died when the backend's terminal closed (Redis with them, live memory lost). `app/core/detached.py` starts them through WMI so their parent is WmiPrvSE. Checked: a helper survived closing its tab; Docker and Ollama now show parent WmiPrvSE.
- Redis ran with `--save "" --appendonly no` and no volume, so every restart wiped it. The keeper now turns on snapshots (`save 60 1`) whenever Redis runs without them (`keep_snapshots_on`). Checked: after `docker restart jarvis_redis` the live memory entry was still there. Keeper also no longer claims "started its container" when Redis was only slow (`test_redis_keeper.py`, 6 tests).
- `BotBackend/docker-compose.yml`: Redis `--save 60 1 --appendonly yes` and volume `redis_data`. Not applied: the running container was made from `C:\Users\hp\Desktop\jarvesh\BotBackend\docker-compose.yml`.
- Chat message lifts an earlier emergency STOP (useChat.ts), as task bar and voice already did. Found live ("Command dropped: Emergency stop is active"); fix type-checked, not yet run in the app (window was minimized).
- `tests/test_chat_service.py` skipped with a reason (it tests the removed workspace design); `vite.config.ts` `process` type error fixed.

**Still open:** "Choose a tool without naming it" works in the step-by-step loop; chat still sends plain questions without a plugin name, URL or memory word to the documents path. Owner items unchanged (Brave key, Notion/GitHub sign-in, `large-v3-turbo` download about 1.6 GB, VS Build Tools, QA password, headset mic, C: 87% full).

**12:10, from the owner's voice call:**
- Spoken updates repeated "Kaam chal raha hai" / "Abhi bhi isi par laga hoon" every 15 s: most steps never reached the narrator, so it only knew a category. Now every command sent to the desktop (`orchestrator._dispatch`) records action and parameters, and `spoken_status.py` says the real step ("Chrome khol raha hoon", "YouTube par 'kesariya' dhoondh raha hoon", "fetch plugin se..."). Same step still running: "still on it" once, then quiet until the step changes (`tests/nexus/test_spoken_status.py`, 5 tests). Not heard live yet.
- Mic closed itself after 1-2 s and kept reopening (hands-free): one loud tick (mic click, echo of ULTRON's voice, noise) counted as speech, then 0.88 s of quiet ended the turn; hands-free reopened the mic 0.7 s later. Now the first 400 ms are ignored and speech needs about 0.25 s of continuous sound (`NexusProvider.tsx`, `MIC_SETTLE_MS`, `SPEECH_MIN_TICKS`). Type-checked, not tried by voice yet.

**12:15-12:40, "saari kamzoriyan theek karo" (voice call):**
- Rate limiter failed open while Redis was down (3 times today). Now it counts in memory meanwhile (`ratelimit._count_in_memory`; `tests/test_ratelimit_without_redis.py`).
- Choosing a tool without naming it: the intent prompt now lists the connected plugins and their tools (`mcp_manager.connected_tools_summary`) and says email, calendar and files are tasks (`tests/test_intent_knows_tools.py`). Not yet tried live.
- Learning from failures: `app/services/task_lessons.py` keeps a lesson (what failed, what worked) in Redis after a task with a failed step; a later task with a similar goal gets it in its prompt. Typed text is not stored (`tests/test_task_lessons.py`). Successful runs were already kept as macros.
- Model order (owner's decision): free cloud first, then local, then paid, in every chain of `data/model_routing.json` (backup `model_routing.backup_before_cloud_first.json`). STT now starts with Groq Whisper, so the voice goes to Groq; TTS starts with Edge (Hindi voice Swara), Supertonic after it.
- Open question + new words: while ULTRON asks how to go on, what the owner says (voice), types in chat or the task bar is sent as the answer (`NexusProvider.answerOpenQuestion`, `Chat.tsx`). The backend already joins it to the paused goal (`_keep_goal`) and continues from the current screen. Before, a voice or task-bar reply dropped the question and started a fresh task. Type-checked, frontend tests pass; not tried live.
- Not done (owner's yes needed): Kokoro needs `en_core_web_sm` (spaCy model download); recreating the Redis container from the new compose file wipes current Redis data; Google Cloud Console setup needs the owner's Google sign-in.

**12:25-12:45:**
- Inner work on screen, the owner's way: each step and the model's reasoning show for a moment and are replaced by the next; only the final answer stays. Chat's pending bubble shows the current step/thought (`Chat.tsx liveThought`); the Home Command Center shows "Abhi kya chal raha hai" only while a task runs (`CommandCenterArchitecture.tsx LiveThought`). Thoughts are kept per task in `task.thinking` (`NexusProvider.tsx withThought`, last 40, repeats dropped). Type-checked, frontend tests pass; not seen live.
- Task-bar tasks now also speak which step is running (`nexus.py _start_spoken_updates`), unless silent mode (the app now sends `silent` with `nexus.task`).
- How ULTRON uses the terminal: the backend sends `system.shell_exec` (policy: SENSITIVE, needs approval); the app runs it through Tauri `safe_shell_exec` (`os_exec.rs`): hidden PowerShell `-NoProfile -NonInteractive`, a forbidden-word list, output cut at 32 KB. Weakness: no time limit, a hanging command waits forever; fixing it needs a Rust rebuild (VS Build Tools broken).
- Dev server was bound to "localhost", which on this PC is IPv6 only, so 127.0.0.1:1420 (Cypress, e2e scripts, backend origins) got no answer. Now `host: "127.0.0.1"`; checked: 127.0.0.1 and localhost 200, LAN closed.
- Tests: SQL/Qdrant tests (29) pass in a Terminal tab with the backend stopped; earlier failures were the Qdrant folder lock and SQL not reachable from Bash. Nexus folder otherwise passes.

**12:45-12:58:**
- Desktop app first, website second: "open whatsapp" used to go straight to web.whatsapp.com. Now apps that have both (WhatsApp, ChatGPT, Teams, Telegram, Spotify, Slack, Discord, Notion, Outlook, Zoom, Skype) open as `app.open`; the policy adds `web_url` (`policy.py WEB_VERSIONS`), and the desktop opens that site only if the app is not installed (`executor.ts` case `app.open`). Websites with no app (YouTube, Gmail, GitHub...) still open in the browser. Test: `tests/test_desktop_app_first.py`. Not tried live (would show the owner's WhatsApp chats).
- `file.delete` now sends the file to the Recycle Bin instead of deleting it for good; checked on a scratch file. Still needs approval (DANGEROUS).
- Step bar said "Running CMD command 'app.close'"; now it shows the same plain words the voice says ("calculator band kar raha hoon.").
- Live in the app: after an old STOP, "calculator kholo" from chat ran (STOP lifted); "calculator band karo" asked for approval, and after Approve the chat showed "Closed CalculatorApp" and the task bar cleared.
- Tests: SQL/Qdrant 29 pass; router/policy 160 + new pass; today's 37 pass; Cypress complete UI 26/26; frontend tsc and npm test clean.

**13:05 (owner said yes to the download):** installed spaCy `en_core_web_sm` 3.8.0 (about 13 MB, pip, into BotBackend/.venv). Kokoro TTS now makes speech: one line offline (HF_HUB_OFFLINE=1, model already in the Hugging Face cache, 347 MB, nothing new downloaded) gave a 122 KB WAV in 27.7 s, most of it the first model load. Kokoro is a fallback (edge_tts > supertonic > kokoro), so it only speaks when the ones before it fail.

**13:50-14:16, live demo with a big task** ("top 3 tech news dhoondho, saar banao, Documents mein ULTRON_demo_news.txt mein save karo, Notepad mein kholo"). Four real faults found and fixed, then it passed:
1. The contact-memory rule took "...file mein save karo" as "remember a contact" and answered "vault locked". Now it needs a birthday/anniversary word or a date, and never fires on file/folder/app words (`deterministic_memory.py _OCCASION_RE/_FILE_TASK_RE`); the 49 phrases in `test_jarvis_remembers.py` give the same results.
2. The classifier said Web_Search, so only an answer came back. Chat now sends "make/open a file, folder or app" requests to the task loop; "kaise / how to" questions stay answers (`chat_service.py _asks_for_desktop_action`, test `tests/test_chat_sends_desktop_actions.py`).
3. The task loop did not know the date (searched "news 2024") or this PC's user folder (wrote to C:\Users\yogesh). The prompt now has today's date and the home folder (`orchestrator.py _date_and_home_line`); the desktop also reads any C:\Users\<name>\ as the home folder (`executor.ts homePathPrelude`).
4. After the failed save it tried to open the file in Notepad anyway (declined). Not fixed in code yet: the loop should check that a file exists before opening it.
Result on the 4th run: searched "top technology news today 22 December 2026", asked approval, wrote C:\Users\hp\Documents\ULTRON_demo_news.txt (543 bytes, 3 news of the day), opened it in Notepad, answered in chat. The demo file is left in Documents.
- Groq free limit nearly used up today (gpt-oss-20b had 8 of 100 daily requests left at 14:02); later steps ran on qwen / gpt-oss-120b, as the fallback order says.
- APIs: 127 HTTP routes in /openapi.json plus 3 WebSockets. The desktop app calls 100; 27 are not called by the app (auth OTP/password reset 5, documents 4, email 4, nexus rules 4, claude runs 3, admin devices 2, oauth callback, health/ready, chat/messages, user/me, client details). List: scratchpad unused_routes.txt.

**14:30-15:05, the 27 APIs the desktop app never calls**
- Checked who else calls them: the older ChatBot web apps in Desktop\ChatBoT (admin + client web, both pointed at 127.0.0.1:8000) still use GetOtpOnEmail, VerifyOtp, UpdatePassword, ChangePasswordByOldPassword, getClientDetectionEmails and getClientDetailsByUserIdAndDatetime. Those stay; `auth.py` now says why next to them.
- Security fix: `/auth/UpdatePassword` changed any account's password from just an email address. It now needs a correct OTP for that email first, good for one change within 10 minutes (`auth_service._grant_otp_clearance/_take_otp_clearance`, test `tests/test_update_password_needs_otp.py`). The old web apps already call VerifyOtp first, so they keep working. Live check: UpdatePassword without OTP -> 401 "Verify the OTP sent to this email first".
- Removed two dead routes: `/documents/upload-document` (a second URL for the same handler as uploadPdf, nobody calls it) and `/documents/ingestion-status/{id}` (a stub that always said "completed").
- New app screens using routes that had none: Settings -> General -> "Learned Rules" (`components/LearnedRulesCard.tsx`, /nexus/rules: list, add, pause/resume, delete) and Home -> "Work Handed to Claude Code" for admins (`components/ClaudeRunsCard.tsx`, /claude/status, /claude/runs, cancel). Both seen working in the app; the Claude card says the Claude Code CLI is not found by the backend. Client code: `src/api/ultronSelf.ts`, test `tests/ultronSelf.test.mjs` (in npm test).
- Not changed: EmailReviewedBySales is a signed "sales has seen this lead" link, not "the recipient opened my mail". Open tracking would need a public URL for the backend.

**15:10-15:42, keeping prompts small and the same for every model**
- New `app/nexus/application/prompt_budget.py`: the task loop's prompt is now "### GOAL" first, then named parts each with its own size limit (latest output 4,000 chars, steps so far 2,000, owner rules 1,500, PC + memory 3,500, app notes 1,000, web help 1,500), then "### REMEMBER THE GOAL". Whole prompt about 12,000 chars; when it is too big the least important parts are cut first. Plain "### NAME" headings work for every model. Test `tests/nexus/test_prompt_budget.py`.
- Owner rules now reach the step-by-step task loop too (before: only the simple planner). `operator_rules_service.format_rules_for_prompt(goal)`: rules typed by the owner first, then learned rules closest in meaning to the goal (BGE-M3, only if already loaded; else shared words), each cut to 220 chars, all to 1,500. No rule is dropped for being "unrelated": on the owner's 5 real rules the scores were only 0.27-0.43 and general rules apply to every task.
- The simple planner (planner.py) also gets today's date and the home folder now (`prompt_budget.date_and_home_line`, moved out of orchestrator.py). Before, "file banao aur aaj ki date likho" asked to write C:\Users\YourUsername\Documents with "Date: 2024-05-21" (declined). After restart: C:\Users\hp\Documents\ULTRON_prompt_test.txt with "Tuesday, 22 December 2026 15:39" (approved, file written; test file left in Documents).
- screen.read with a question now sends the window's element list (names + (x,y)) with the picture. The main GUI vision loop already sent the element list and Set-of-Mark boxes.
- Tests: 87 passed (planner, orchestrator, rules, prompt budget). Not yet seen live: a multi-step task loop run with the new layout.

**15:43-15:50, live run of a big task with the new prompt layout**
- Task in chat: "top 3 AI news dhoondho, ek line saar, Documents mein ULTRON_ai_news.txt mein save karo, Notepad mein kholo".
- Log line added per step: "ReAct step N prompt: X chars, parts: ...". Live: 4,876 to 7,133 chars per step (limit 12,000), parts GOAL, NOW, LATEST OUTPUT, STEPS SO FAR, OWNER RULES, PC RIGHT NOW AND MEMORY, REMEMBER THE GOAL; CORRECTION showed up after a failed step.
- Search used "today December 22 2026". Step 3 tried to write the file with a PowerShell command: approved, but it failed (no file). ULTRON recovered with file.create (approved): C:\Users\hp\Documents\ULTRON_ai_news.txt, 526 bytes, 3 news of the day. Step 5 opened it in Notepad (checked: a Notepad window with that file is open). Step 6 asked to open Notepad again: declined, so the run ended "Automation Stopped" without a final chat answer.
- Fix after the run (prompt rule, tests pass, backend restarted, not yet seen live): write files with file.create/file.write, never through system.shell_exec; open files with app.open; after an open step returned ok, do not open it again.

**15:55-16:22, owner's task: "Claude app kholo, naya chat, yeh prompt bhejo: branch mein dikkat? ... jawab batao"**
Three tries, it never reached typing the prompt. Four faults found and fixed (tests pass, backend restarted, not yet seen live end to end):
1. Try 1: the quoted prompt held a "?", so `is_pc_order` called the whole message a question; it went to the documents answer. Fix: text inside quotes is ignored for that check (`fast_router._QUOTED_RE`).
2. Same try: the documents answer model copied an approval card from chat history ("Action 'app.launch' requires operator confirmation") though nothing ran. Fix: `answer_service` replaces such invented approvals with an honest "Yeh kaam shuru nahi hua..." reply.
3. Try 2: with Groq's gpt-oss-20b out of daily quota, the fallback intent model called the clear order "Gibberish" and the owner got "Error 400". Fix: a plain PC order wins over "Gibberish" as it did over "cantClassified".
4. Try 3 reached the task loop but could not find the Claude app's message box: screen.read matched only element names, and "text input box for typing a message" is no name; when nothing matched it showed no elements at all, so ULTRON scrolled blind. It then picked the Edit "Terminal input, ULTRON services" (a terminal of the Claude app: typed text there runs as a command). The click failed; I pressed STOP and restarted the backend. Fix in `screen_text`: "input/text box/type..." requests also match Edit/ComboBox controls; boxes named terminal/console/shell match only when the request names a terminal; when nothing matches, the window's element list is returned.
- Also seen: Gemini vision key answers 401 Unauthorized (owner must renew it), Groq quotas used up; vision fell back to local qwen3-vl:8b (slow on CPU).
- Tests: test_pc_order_quotes.py (4) + screen/classifier tests pass; failures only in tests needing the separate test SQL Server and one Qdrant-lock clash with the running backend.

**16:25-16:35, STT and TTS check (no mic: speech made by TTS, then turned back to text by STT, through the real provider chains)**
- TTS chain: edge_tts (online) > supertonic > kokoro > elevenlabs. STT chain: groq whisper > gemini > faster_whisper small (local) > deepgram > elevenlabs. Check used STT local_only (faster_whisper small).
- English: chain TTS 2.3s; local STT 11-12s -> "Hello boss, the file has been saved in your documents folder." (exact).
- Hindi/Hinglish: chain TTS 1.3s; local STT 10s -> Devanagari, meaning right, two words a little off ("फाल", "डोक्यमेंस").
- Local engines alone: Supertonic 3.4s, Kokoro 18.5s (first load); both read back exactly. Kokoro's 8 load errors today were all before 13:00, before en_core_web_sm was installed; none since.
- Log: deepgram "no speech" on 3 clips (fell back fine); "Transcript correction skipped: RuntimeError" twice at 15:58/16:05 = the correction model failed (Groq quota) and the raw transcript was used, as designed.
- Not checked: the real microphone path (needs the owner speaking).

**16:33-16:45, ULTRON as one app, step 1 (owner said "haan, shuru karo")**
- New `BotBackend/run_backend.py`: the one way to start the backend (terminal, desktop app, later a packed .exe). Moves into its own folder first (paths like .env, data/qdrant, app/models are relative), stops with a clear line if port 8000 is taken, understands a PyInstaller .exe. Checked live: run from another folder while 8000 was busy -> "Port 8000 is already in use..." exit 2; then the real backend was started with it from C:\Users\hp\Desktop\ultron (Terminal tab "ultron backend"): warmup ready, the app reconnected at 16:41. The backend was down about 16:35-16:41 during this switch.
- New `ultron-desktop-client/src-tauri/src/backend_launcher.rs`, wired in lib.rs: when the app opens it starts the backend if nothing answers on 127.0.0.1:8000 (ULTRON_BACKEND_DIR, then a packed ultron-backend.exe next to the app, then the BotBackend checkout with its .venv), with no console window; on exit it stops only a backend it started itself. `cargo check --offline` passes. NOT yet run: the app must be rebuilt and reopened (needs the owner to close it; linking may still need VS Build Tools).
- Next steps: PyInstaller build of the backend into ultron-backend.exe (needs pip download of PyInstaller and several GB of disk; E: has 52 GB free, C: 48 GB), models fetched on first run or kept on E:, then the Tauri installer bundling both.



## 2026-12-22 16:45-17:20 - shortcomings fixed, tasks at their time, backend exe

- Fixed: shell commands stop after 120 s (Rust `run_powershell_with_limit`, cargo check passes, needs an app rebuild); ReAct refuses to open a file that does not exist ("save it first").
- Full backend tests: 629 passed, 7 failed + 12 errors, all needing the separate test SQL Server or the Qdrant folder the running backend holds.
- PyInstaller 6.22.3 installed (owner's yes). Recipe `BotBackend/packaging/ultron-backend.spec`, output on E:. First build started but stopped on a missing `aioodbc`; drivers added, rebuild running.
- Tasks at their time (owner's ask: "5 minute baad Teams mein Neeraj ko hello bhejo"):
  - `scheduled_task_runner.py`: "N minute/ghante baad X" (Hindi digits too) becomes an auto-run task; a 30 s loop runs due tasks through the orchestrator (same approval rules), saves each run, and reports unseen runs when the owner's app is connected.
  - Organizer: `user_id`, `auto_run`, `runs` columns (old databases get them), `due_auto_tasks`, `record_run`, `unreported_runs`, `mark_reported`, `set_auto_run`.
  - App: Tasks screen Auto switch and Results per task; "nexus.task.scheduled" and "organizer.runs.report" shown as notices. Old page-only auto-run removed; Cypress test changed to match.
  - Live 17:12: chat "2 minute baad Notepad kholo" -> "17:14 par karunga"; 17:14:12 Notepad opened by itself; run saved "done"; Results shows it.

## 2026-12-22 17:20-17:40 - contacts from conversation, exe works, app restarted on the new build

- Contacts (owner's ask): `app/services/contact_learner.py`. A person named in any request (chat, voice, task bar, approval; via `live_memory.remember`), with a number or email when given, is not saved at once: ULTRON asks aloud and on screen "Kya main Neeraj ko contacts mein save kar doon?", the app opens the mic once after the question, and a spoken or typed yes/no (or Save / Skip in the header) answers it. Hooks: voice turn, chat `handle_message`, task bar, `POST /contacts/suggestion`. Existing contacts are never overwritten. Checked on the real database with a test contact (added, found, removed). Tests: `tests/test_contact_learner.py`.
- Scheduled tasks fix: the owner switched Auto on five daily routines at 17:20/17:30; the 09:00-11:30 ones ran at once because late runs were allowed for 12 hours. Now a task runs only up to 15 minutes after its time, and runs left "running"/"waiting" by a restart are marked failed at start. No message was sent by those runs.
- Backend exe rebuilt with the database drivers: starts, "Application startup complete", /docs 200 on port 8010. Do NOT run it next to the dev backend: both use data/qdrant, and the dev backend then cannot start (it was down 17:29-17:32 for this reason), and both run scheduled tasks.
- Rust build of the app in E:\ULTRON_build\cargo links fine (VS Build Tools work again). The app was closed and started from the new build at 17:34 (old exe kept in E:\ULTRON_build\ultron-desktop-client.old.exe); it reconnected as the owner.
- Docs: new PROJECT_SYNOPSIS.md; README (how ULTRON works, run_backend.py, scheduled tasks, launcher, exe build), START_HERE.md and BotBackend/README.md updated.

## 2026-12-22 17:40 - inbox keeps only the last 2 days

- Owner's ask: notifications and reply drafts older than 2 days leave the Inbox by themselves, seen or not. `notification_drafts.KEEP_SECONDS` (2 days); `get_inbox_state()` drops older items (notifications by `timestamp`, drafts by `created_at`) and saves the file. Items with no time are kept. Tests: `tests/test_inbox_keeps_two_days.py`.
- First run at 17:39 removed 6 old notifications and 14 old drafts. Backup of the file before that: E:\ULTRON_build\inbox_state.backup-2026-12-22.json.

## 2026-12-22 18:00 - a reply goes back to where the notification came from

- Owner's ask: know the full path of every notification (app, tab) and reply there; if not there, the app; if no app, the web.
- `app/services/notification_source.py`: `parse_source` reads the notification's app id and its `launch` value. For website notifications Chrome/Edge store the browser profile and the site there (e.g. profile "Default", https://web.whatsapp.com/); the attribution line is a second way to get the site. Saved as `source` on the notification and on its draft.
- Send (`POST /inbox/drafts/{id}/approve-and-send`): `open_exact_path` first opens the same place as a click on the notification would (Chrome/Edge `--notification-launch-id`, a known app link like msteams:, or the packaged app by its id). Nothing from a notification is run through a shell; unknown link types are ignored. Then `reply_task` gives ULTRON the order: 1. same place, 2. the service's desktop app, 3. the service's website; for an unknown app ULTRON works out its app or site and searches the web.
- Checked on this laptop's notifications: all Chrome ones have a site and profile (WhatsApp and Instagram were recognised). Tests: `tests/test_notification_source.py`. Not yet tried as a live send: that sends a real message, so it waits for the owner.
- Notifications that came before this change have no `source`; their reply uses the app name, then the app/web fallbacks.

## 2026-12-22 18:10 - ULTRON speaks with a male voice

- Owner's ask: male voice instead of female. The first TTS in the chain is Edge, whose voices were all female.
- Edge (`tts_edge_provider.py`): Hindi hi-IN-MadhurNeural, Hinglish en-IN-PrabhatNeural, English en-US-GuyNeural. Kokoro (`.env` and `app/config.py`): am_michael / hm_omega (files already on the laptop). Supertonic was already M1 (male). ElevenLabs default "Adam", Gemini "Charon".
- Backups: E:\ULTRON_build\env.backup-2026-12-22 and model_routing.backup-2026-12-22.json. The routing entry for Edge now reads en-IN-PrabhatNeural (the name was only a label; the voice is picked by language).

## 2026-12-22 18:35 - WhatsApp reply test: what went wrong and the fixes

- A WhatsApp Web message (18:10) was saved as "Google Chrome", so it got no reply draft. Now the watcher names a website notification after its service (web.whatsapp.com -> "WhatsApp"); older saved ones are renamed when the Inbox is read.
- The owner then asked by voice/chat to reply. That path did not use the saved notification route: ULTRON opened Chrome, went to the profile picker and Gmail, called a Google Ads plugin tool (GAQL "gmail_messages", failed, no harm) and stopped after step 14 (18:24).
- Fixes: `notification_source.add_reply_route` (called in `plan_and_execute_task`): a reply/message order naming a person with a recent notification opens that notification's exact path and adds the same/app/web route to the goal. `registry.plugin_fits_goal`: a plugin tool whose name/description shares nothing with the goal (and was not named by the owner) is refused before it runs.
- ULTRON never replies by itself: it only drafts; Send in the Inbox (or a spoken/typed order) sends.
- Tests: tests/test_notification_source.py; tests/nexus passes except the known SQL Server / Qdrant-lock tests.

## 2026-12-22 18:45 - the right Chrome profile

- Owner saw ULTRON open the wrong one of 3 Chrome profiles. A Chrome/Edge website notification names its profile folder ("Default", "Profile 1", ...); `notification_source.profile_info` reads the browser's "Local State" (what the profile picker shows) for that folder's name and signed-in email. Saved as `profile_name` / `profile_email` in the source; older saved items are filled when the Inbox is read.
- Opening: first the notification click (`--notification-launch-id`, opens in its own profile); else the site straight in that profile (`--profile-directory`), so no picker. The route tells ULTRON to stay in the profile by its name and never pick another. Only the name goes to the model; the email stays on the laptop.
- Not given by Windows: which tab. The notification click makes Chrome bring up the tab/page of that site.

## 2026-12-22 18:40-19:10 - full check before daily use, database fix

- Checks: full backend suite 682 passed; failures are the known SQL-Server-test / Qdrant-lock ones, two tests that pass alone (load), and the Kokoro voice test (expected the old female voice; updated). App: tsc 0, all unit tests pass.
- Database: SQL Server LocalDB 2025 showed "Stopped" while an old sqlservr.exe still ran; ODBC Driver 17 could not log in by the (localdb) name and started extra SQL processes. `run_backend.start_local_database` now ends a stale sqlservr of this instance (only one whose command line names the instance folder), starts LocalDB, and gives the backend the instance pipe (MSSQL_SERVER=np:...). Health: database, Redis, Qdrant all ok. Data intact (508 chat rows, 10 contacts, 19 tables).
- My mistake: at 18:48 I closed the backend in the same step as the log check; an owner chat question (18:48:42) was cut off.
- Kokoro: the spaCy check used `spacy.util.is_package`, false for a model installed from its wheel; now `importlib.util.find_spec`. Kokoro speaks male (am_michael / hm_omega).
- Routines that are not PC jobs ("Evening walk") made ULTRON ask "could not map"; now they become a spoken reminder ("Yaad dila raha hoon: ...") and the app shows it (`organizer.reminder`).
- Restarted backend 19:05 and app 19:06; app connected.
- Second mistake (19:07): a check script of mine ran start_local_database while LocalDB said "Stopped" and ended the backend's own SQL process. Fixed in run_backend: if one LocalDB pipe is already serving, the backend uses it and ends nothing. Backend restarted 19:09; database/Redis/Qdrant ok at 19:09, 19:10, 19:12.
- Security: the Gemini health check put the API key in the URL; when Google answered 401 the full URL (with the key) went into errors.log. Now the key goes in the x-goog-api-key header, and every finished log line (tracebacks too) is passed through `logging_config._redact_line` (?key=/api_key=/token= values and known key shapes). 22 old log lines in logs/2026-12-17 and 2026-12-22 were cleaned in place. Owner should make a new Gemini key: the old one was in the log, and Google already refuses it (401).
- Health also shows email (SMTP) failing: the mail server closes the connection (settings or app password).

## 2026-12-22 19:40-20:15 - plugin sign-in tokens encrypted and renewed

- Found: plugin tokens (Notion, GitHub, Google Ads) sat as plain text in .env and .env.bak; mcp_servers.json only had "${MCP_...}" names. Worse, nothing copied those .env lines into os.environ at startup, so after every restart the plugins got an empty token and failed (seen 19:09, 19:15, 20:05). They only worked right after a sign-in.
- New app/services/secret_store.py: Windows DPAPI (current user) file data/plugin_secrets.dpapi. Loaded into os.environ at startup by MCPManager; new plugin keys/tokens go there (off Windows: .env as before).
- One-time move at startup (`_move_dotenv_secrets_to_store`): referenced MCP_* names leave .env and .env.bak once the encrypted copy reads back. Done 20:14: 3 tokens moved, .env/.env.bak clean.
- Sign-in renewal (mcp_oauth): the callback now keeps refresh_token, token endpoint, client id, expiry as MCP_<ID>_OAUTH in the store. Before each connect/tool call the token is renewed when <5 min are left; on a 401 one forced renewal + retry. Notion/GitHub tokens signed in before this have no saved refresh record: they get it at the next sign-in.
- Also fixed: the SSE transport sent the raw "${...}" header text instead of the token.
- Brave Search fails: it has no BRAVE_API_KEY set (owner adds it in MCP Hub; it then goes to the encrypted file).
- Tests: tests/test_plugin_secret_store.py (4) + plugin/env tests: 23 passed.

## 2026-12-22 20:20-20:55 - Google account connector (all Google services) + email diagnosis

- Email (SMTP) failure cause: SMTP_PASSWORD in .env is 68 characters with spaces; a Gmail app password is 16 letters. Gmail drops the connection at login ("Unexpected EOF"). Host/port/TLS are right. Owner makes an app password (needs 2-Step Verification) and puts it in Settings.
- New Google connector, one sign-in for Gmail, Calendar, Drive, Docs, Sheets, Contacts, Tasks:
  - app/services/google_account.py: owner's own OAuth client ("Desktop app"), PKCE sign-in to /api/v1/google/callback, refresh token, renewal; all kept in the encrypted secret store (GOOGLE_OAUTH_CLIENT_ID/SECRET, GOOGLE_ACCOUNT).
  - app/api/v1/google.py: status, client, sign-in, callback, sign-out (setup only from this laptop).
  - app/services/google_tools.py + registry: connector.gmail.search/read/draft/send, connector.gcalendar.events/create, connector.drive.search, connector.docs.read, connector.sheets.read, connector.contacts.search, connector.tasks.list/add. Sending mail, adding events/tasks need approval.
  - Removed nexus/application/connectors_bridge.py: it ran a `gmail`/`gcalendar` CLI that is not installed, and its handlers took one dict while the registry calls handler(**params), so it could never have worked. connector.google.sync is gone; the Gmail watcher now fills data/google_sync.db.
  - app/services/gmail_watcher.py: every 3 min (when connected) new unread mail -> Inbox (+ draft, spoken line). First check only remembers today's mail. Replies to these go through connector.gmail.send with reply_to_id. Chrome Gmail toasts are skipped while Google is connected (no double items).
  - App: Settings > Google account (GoogleAccountCard.tsx, api/google.ts).
- Tests: tests/test_google_account.py (6) with notification/registry tests: 30 passed; app tsc 0, npm test passed.
- 21:14 Owner connected Google (new Desktop-app client "ULTRON New"; the old 13 Dec client's secret could not be shown again). Read-only check on the real account: Gmail search ok (3 mails); Calendar and Tasks API are still turned off in the Cloud project. Tools now say which API to turn on.
- Chat bug: "aaj ki latest email batao" was classified cantClassified and answered from memory chunks, which made up an "emergency stop, inbox locked" reply. chat_service now sends Google-data questions (mail, inbox, calendar, meetings, Drive, Docs, Sheets) to the task loop (`_asks_about_google_data`); how-to questions ("email kaise likhte hain") stay plain answers.
- Backend restarted 21:19.

## 2026-12-22 21:25-22:05 Any Google service; toasts that open their page

- Any Google service, not only the 7 with their own tool (services/google_any_api.py):
  - connector.google.find_api (SAFE): searches Google's public API list (Discovery, cached a day) for the API and method, with full address, parameters and scopes, plus where to turn the API on.
  - connector.google.read (SAFE, GET) and connector.google.change (SENSITIVE, needs approval; POST/PUT/PATCH/DELETE) call any https://*.googleapis.com address with the owner's sign-in. Other hosts are refused.
  - A missing permission: the tool asks google_account.ask_for_scopes (narrowest scope, read-only for GET); status() shows missing_scopes and Settings > Google account shows "Connect Google again to allow". The sign-in URL asks for SCOPES + those extra scopes (GOOGLE_EXTRA_SCOPES in the secret store).
  - Real-account check: find_api found youtube; gmail profile read ok (fields only); YouTube read asked for youtube.readonly as designed (that test request was removed again from the store).
- _asks_about_google_data moved from chat_service to services/routes/google_question.py. Reason: importing chat_service in a test made tests/test_phase3_ring_and_speech.py hang afterwards (old issue of the chat stack import, not of this change).
- Toasts (components/Toast.tsx): hide after 5 s; stay while the mouse is on them; go when the mouse leaves; a toast with a link opens that page and flashes the item (ToastNavigation inside the router). Links: draft ready -> /inbox#draft-<id>; scheduled task and reminder -> /tasks#task-<id> (its results open); runs report -> /tasks; contact saved -> /contacts; contact reminder -> /contacts?search=<name>; model fallback -> /settings?tab=models. Inbox, Tasks, Contacts, Settings read these.
- Tests: tests/test_google_account.py 10 passed (3 new) with phase3 16 passed together; chat tests 10 passed 1 skipped; app tsc 0, npm test passed.
- Backend restarted 21:51 (tab c55), health ready, app connected. Gmail watcher put 1 new mail in the Inbox at 21:50.

## 2026-12-22 22:05-22:30 Laptop list to WhatsApp by ULTRON; spoken approvals; two fixes from the live run

- Owner asked for a laptop list (GPU, AI models, video editing, 80-90k) sent by ULTRON on WhatsApp to the chat "Vishal Tara Bua". Owner approved the text ("Haan, yahi bhejo") and gave the chat name. Task typed into the real ULTRON app (Chat page, new chat).
- Run 1 (22:10): step 4 failed on every model: Groq 413 (input tokens per minute limit 7,000 on qwen3.8-27b and gpt-oss-120b), freeLLM timeout 90 s, Gemini key invalid, local llama3.2 timeout 90 s. Nothing was typed or sent.
  - The tool catalog (9,142 chars) listed all 16 Google tools for every goal. registry.build_strategy_prompt now lists connector.* in full only for Google goals (`_is_google_goal`), one line otherwise: 7,618 chars for the WhatsApp goal.
  - The ReAct step prompt is capped at prompt_budget.REACT_STEP_CHARS = 7,000 (was the 12,000 default).
  - Groq still answered 413 on step 1 of run 2; freeLLMModels answered instead. Groq's limit is 8,000 tokens a minute for this key (response headers); a step with catalog + rules + prompt is close to that. Open: count tokens, or let the provider layer retry Groq with a shorter prompt.
- Run 2 (22:21, after restart): found the chat, typed the list, pressed Enter, read the screen: sent (double ticks, 10:23 pm). The model reworded "(AI ke liye best)" to "(best for AI)".
- Gap found: Enter in WhatsApp Web (chrome.exe) did not wait for approval; only desktop chat apps were checked. orchestrator `_is_chat_app`: a browser counts as a chat app when the goal names one (WhatsApp, Teams, Slack...). Typing text with a line break there also waits for approval. Test in tests/test_ui_step.py.
- Spoken approvals (owner asked to approve by voice as well as by click): services/approval_voice.py marks `nexus.task.waiting_confirmation` with `listen: True` and a `spoken_question` ("Manzoori chahiye: ... Approve karun? Haan ya nahi boliye.") and sends it as audio, from the nexus socket path and from tasks started in chat. NexusProvider opens the mic once after the question is spoken (or after 6 s); "haan approve karo" / "nahi" go through lib/voiceApproval.ts as before. Tests: tests/test_approval_voice.py (3).
- Tests: prompt/registry/Google 15 passed; approval voice + chat prompt 8 passed; ui_step + approval 11 passed; react/orchestrator/policy 17 passed; app tsc 0.
- Backend restarted 22:28 (tab c57), health ready, app connected.

## 2026-12-22 22:33-22:52 Gemini and SMTP keys, mail template, secrets check, on-behalf line, Free LLM check

- Owner put a new GEMINI_API_KEY and a Gmail app password (SMTP_PASSWORD) in Settings > Environment and hot-reloaded. Checked: Gemini answered a one-word test (200); SMTP login to smtp.gmail.com:587 ok (nothing sent). Health: every check ok, status "ok" for the first time.
- Mail template: app/templates/emails/base.html is used by password reset, OTP, admin and chat mails (EmailService.send_template). ULTRON's own email.send (contact_greeting_service.send_direct_email) sent plain <pre> text: now send_template, one paragraph per line.
- Leak fix: api/v1/auth.py logged the password-reset link (with its token) and the OTP code with the address. Now logs only that one was queued. No such lines were in the existing logs.
- Secrets check (values never printed): the new Gemini key and SMTP password appear only in BotBackend/.env and .env.bak (the backup the Settings save makes); not in logs, data/, app/, tests/, the app's source or %LOCALAPPDATA%/%APPDATA% com.ultron.desktop. .env, .env.bak and data/plugin_secrets.dpapi are git-ignored. Settings shows secrets masked; env_manager logs key names only.
- On-behalf line (owner asked): services/on_behalf.py, setting OWNER_FULL_NAME (default "Yogesh Pandey", Settings > Environment). Added once at the end of: email.send mails, connector.gmail.send/draft, Inbox reply drafts; the task loop rule tells the model to end chat messages with it. Text: "— ULTRON (Yogesh Pandey ka assistant). Yeh message Yogesh Pandey ki taraf se bheja gaya hai."
- Sign-ins after restart: app login = rotating refresh token, 30 days (localStorage). Google: refresh token in the encrypted store, renewed by itself. Notion: refresh record saved. GitHub and Google Ads plugin tokens have no refresh record: if their token expires, one more sign-in in MCP Hub saves one.
- Free LLM API (127.0.0.1:31415): 354 models listed. One-word test: ok = free-router, gpt-oss-120b, gpt-oss-20b, qwen3.8-27b, llama-3.3-70b, deepseek-v4.1-flash, qwen3.5-397b, command-a; auto ok (2.6 s, 1.8 s) when asked alone, timed out once with 13 requests at once; fusion and glm-5.3-flash timed out; mistral-large-4 429 (key paused ~24 h); gemma-4-31b-heretic 502.
- Tests: approval/Google/UI/notification/mail set 49 + greeting 11 passed (greeting test updated to the template mail).
- Backend restarted 22:50 (tab c58), health all ok, app connected.

## 2026-12-22 23:25-23:35 Owner's WhatsApp chat test reviewed and fixed

Owner asked in chat (22:55-23:24) to WhatsApp several people. What went wrong (log, user 2):
- Task 1 stopped at the 14-step limit after 14 steps (search, read, type), message typed but not sent; task 2 (owner's correction) also hit 14.
- ui.step "click" on WhatsApp Web's "Search or start a new chat" box failed: "cannot be pressed directly" (a text box has no press). The model then used the search inside an open chat instead.
- Owner's follow-ups "retrty", "send message", "now send the messge", "why" went to RAG/small talk ("I cannot fulfill this request", a made-up "maine abhi tak step nahi chalaya").
- The model wrote its own odd on-behalf sentence.
- Groq: daily request quota almost used (12 of 100 left, resets in ~21 h) and 413 on big step prompts; freeLLM auto timed out once (90 s); Gemini answered.
Fixes:
- windows_ui_step._press: a text box gets SetFocus ("focus") when it has nothing to press; proven by HasKeyboardFocus.
- services/task_followup.py: chat_service remembers the owner's last task; a short continue/retry/send message within 20 min of an unfinished task runs that task again with the owner's words ("do only what is left"). Chat still shows the owner's own words.
- REACT_MAX_STEPS 14 -> 30. Unfinished message now Hinglish: "Kaam poora nahi hua ... 'aage karo' ya 'retry' likhiye/boliye", and logged.
- on_behalf: the line is added by code to messages typed in chat apps (orchestrator._sign_chat_message; 4+ words or 30+ chars, one line because a line break can send half a message); name searches untouched. The model is told not to write its own version.
- Tests: 44 passed, 1 skipped (approval_voice +2, ui_step, greeting, react, chat).
- Backend restarted 23:32 (tab c59).
Open: chat_service logs the owner's query text and model answers at INFO/DEBUG (privacy), not changed yet.

## 2026-12-22 23:36-23-12-23 00:02 Log privacy, unasked WhatsApp send fixed

- Log privacy (owner said yes): classifier no longer logs the query text (length only); answer_service logs length of a non-JSON answer; retrieval logs no query; ReAct step lines hide text/value/body/message/subject/question/query/content/to/find/name params ("<N chars>"), log "reasoning N chars", and keep only ok/verified/stage/mode/process/how/blocked + a short problem from the output; web-help and gave-up lines log lengths. groq/openai/anthropic/google_genai loggers at WARNING (they logged whole requests at DEBUG). Old log files untouched.
- Found: at 23:43:52 (task started 23:36) background.type with press_enter=true in WhatsApp Web (chrome) went out WITHOUT approval to the "Neeraj Bhai" chat: the goal named no chat app, and _sends_chat_message only counted a browser when the goal named one. Fix: a browser also counts when its window title names a chat app (_chat_target_title). Test added (tests/test_ui_step.py). Owner told to check that chat.
- The 23:48 task's only Enter was a search in the browser address bar (not a message).
- Tests: ui_step + approval_voice + react 21 passed; earlier set 45 passed.
- Restarted with the owner's yes at ~00:00 (tab c60); health all ok. The app had disconnected at 23:59:40 and had not reconnected by 00:03.

## 2026-12-23 11:59-12:08 Review of the owner's morning (07:57 start to 11:44)

Sources: log (outcomes of planner tasks are not logged, so) live memory (Redis) and organizer.db runs.
- Worked: YouTube bhajan (08:11), volume 70% when typed (08:19), song paused (08:39), unread mail list (08:52), 08:09 system check, UKSSSC answer via web search (11:44).
- Wrong route (question path instead of task): "Increase the system volume by 70%" (08:18, said "Increasing" but did nothing), "Stop the song" (08:38, "could not find an answer"), "Neera Pande ko message bhejo ki main aa raha hoon" (11:22, replied "Sending message now" with nothing sent). Fix: fast_router._PC_ORDER_RE now also knows stop/send/message/reply/increase/decrease/mute/turn on-off/set volume at the start and bhejo/badhao/kam karo/roko/band kardo plus Devanagari orders. Test added; 32 passed.
- Models: Groq daily quota used up (40 x 429/413), Gemini 429 x4, freeLLM auto timeouts x4, llama3.2 timeouts: 09:00 briefing and 09:11 Teams "1 minute baad" message failed with "Planner error ... Task was NOT run".
- Weak answers: 08:43 mail update gave "Synthesized execution plan for ..." (no content); 08:46 "koi update" only opened the Inbox page; 11:26/11:28 Teams messages ended in clarification; 09:15 triage scheduled run still "waiting" (its question at 09:18 not answered); 11:30 inbox-drafts run "aborted by user".
- Speech: many garbled transcripts (Urdu script at 08:17, "Hilton", "YPZLOCK cardo", 11:29); 08:50-08:51 mic turns of 0.66-0.96 s fully removed by VAD (mic closing too early again); one Edge-TTS failure on a 1-character reply. 08:17 "Emergency stop is active" dropped a command.
- Restart not done: the running backend (PID 15148, started 07:57 by the owner, not by me) holds port 8000; my start in tab c61 said "Nothing started". Today's fix needs the owner to restart.
- 12:08: owner said restart; their backend (PID 15148 + launcher 12560) stopped with that yes, new one started in tab c61. Health all ok, app reconnected. The order-check fix is live now.

## 2026-12-23 12:10-12:31 Voice: wake listener noise, Urdu-script transcripts

- Found: the owner's push-to-talk mic is fine today; the flood of short clips (08:50-08:57 dozens of /speech/transcribe "NO_SPEECH_DETECTED", 0.6-1 s each, ~5 s Whisper CPU each) came from the "Hey Ultron" VAD fallback listener reacting to music/room noise.
- Fix (NexusProvider.tsx, startVadWakeFallback): learns the room noise level (threshold max(0.085, noise x 2.5)); bursts shorter than WAKE_MIN_BURST_MS (700 ms, was 320) are not sent; after an empty result it waits 2, 4, 8 ... up to 20 s.
- Found: 08:17 a spoken volume order came back from Groq Whisper in Urdu script. Fix (fast_stt_provider._transcribe_groq_sync): Arabic-script text or language urdu/punjabi/arabic/persian/sindhi -> asked again with language="hi".
- Garbled words from noise ("Hilton", "YPZLOCK cardo") are not solved by this.
- Tests: approval_voice 9 passed (+1 Urdu test), speech/voice websocket 18 passed, tsc 0, npm test passed. Test runs log into the same app.log (12:27 "boom"/"qwen skip" lines were tests); real .env and model_routing.json untouched.
- Backend restarted 12:28 (tab c62). The app needs a reload/restart for the frontend change (Vite hot-reload covers dev).

## 2026-12-23 12:31-12:40 Bell icon (review list) and idle spoken reminder

Owner asked: one icon showing everything not yet reviewed (the 9:00 run result was missed), and ULTRON telling it aloud when the owner is idle, showing the list on "haan".
- Backend: services/review_items.py (items: scheduled runs from today/yesterday not reviewed + pending Inbox drafts; mark_seen; spoken_summary; answer_to_reminder for a spoken yes/no within 90 s), organizer_service.runs_to_review/mark_reviewed (run["reviewed"]), api/v1/review.py: GET /review/pending, POST /review/seen, POST /review/remind (sends "review.ask" + speaks via approval_voice). api/v1/nexus.py voice turn: a yes/no right after the reminder -> "review.show" + short spoken reply. Seen draft ids in data/review_seen.json.
- Frontend: components/ReviewBell.tsx in the header (count badge, list, click = mark seen + open its page, "Sab dekh liya"), Icon "bell", api/review.ts, lib/reviewReminder.ts (idle 10 min, at most every 45 min, not when busy or silent mode; typed yes/no). NexusProvider: review.ask/review.show events, mic opens once after the spoken reminder, runs report also refreshes the bell.
- Tests: backend review 2 + voice/approval/organizer 36 passed; frontend tsc 0, npm test passed (+ tests/reviewReminder.test.mjs).
- Restarted 12:36 (tab c63), health ok. App was not connected at 12:40 (it disconnected 12:33:58).

## 2026-12-23 12:40-12:46 Spoken result after every task

Owner (voice): "sab bana do". Built the spoken part of "interactive ULTRON":
- New services/task_voice.py: line_for(title, result) -> "<task>: ho gaya." / "<task> nahi ho paaya. Wajah: ..." (model down/429/timeout gets a plain reason) / "<task> ke liye aapka jawab chahiye: <question>". say_result speaks it on the desktop app via say_to_owner (laptop_watch.say: skipped while a task runs, app skips it in silent mode). Approval waits are left to approval_voice ("Approve karun?" + mic).
- scheduled_task_runner.run_task_now: waiting approvals now also asked aloud (approval_voice.prepare/speak) and the result line is spoken (reminders are not repeated).
- chat_service: tasks typed in chat speak the result line; voice turns pass reply_is_spoken=True (they already speak the full reply). task_followup._FOLLOW_UP_MARK renamed FOLLOW_UP_MARK (used to strip the follow-up part from the spoken title).
- Progress during long tasks already existed (nexus/application/spoken_status.py names the real step, never repeats).
- Tests: new tests/test_task_voice.py; voice websocket test expects reply_is_spoken=True; 62 passed related tests.
- Restarted 12:44 (tab c64).

## 2026-12-23 12:47-12:53 Greeting mail "error" (22 Dec 23:52) fixed

Owner asked why yesterday's greeting mail gave an error though SMTP was set. Log: the mail WAS sent by Gmail SMTP (23:52:23 and again 23:52:37), then the audit row failed with IntegrityError: client.memory_audit_logs has CHECK (action IN ('READ','WRITE','DELETE')) (migration 20261104) and the code wrote action "GREETING_EMAIL". The endpoint turned that into a 502, so the owner retried and the same mail went twice.
- contact_greeting_service._audit_greeting_email: action "WRITE", entity "greeting_email"; never raises after a sent mail (logs a warning, rolls back).
- Test added in tests/test_contact_greeting_and_clarification.py; 41 passed. tests/nexus/test_contacts_canary.py fails only because the test process cannot reach SQL Server (needs the live DB).
- Restarted 12:51 (tab c65).

## 2026-12-23 12:55 Deep review (owner: "khatarnak AI banne mein kitna baaki")

Facts: 64 registry tools (+ Google tools + MCP plugins), 134 API routes, 287 backend .py files, 110 test files.
Log 22 Dec: 57 queries, 78 task starts, 145 rate-limit/429 lines, ~110 Groq provider failures, 64 brave-search + 52 notion + 52 github-remote plugin connection failures, 23 live-memory save failures, 24 persona profanity regenerations.
Log 23 Dec: 30 queries; 364 empty wake recordings (NO_SPEECH) 08-12h; own limiter (speech:transcribe 10/min) blocked the owner's speech 22 times (e.g. 09:13). After the 12:28 wake fix only 3 empty ones before the app closed. Emotion classifier fails every message (EmotionClassificationError). brave-search, academy_serviceengineer_se-ai, fetch plugins fail to connect.
Ranked gaps given to the owner: model quota dependence, cloud-STT wake word, no verify-after-act/skill reuse, broken plugins still offered, Redis/live memory, wasted calls (emotion, persona), no activity page/daily self-test, phone access not built.

## 2026-12-23 13:05-13:18 One place for the assistant's name (no more "Techfeature ChatBot")

Owner: the birthday mail showed "Techfeature ChatBot"; ULTRON is "Assistant of Yogesh Pandey"; change the name from one place.
- config.py: ASSISTANT_NAME default "ULTRON" (.env line set to "ULTRON"), new property settings.brand_line = "<ASSISTANT_NAME> — Assistant of <OWNER_FULL_NAME>". OWNER_FULL_NAME added to Settings > Environment > General (env_manager).
- Emails: send_template brand_name default None -> settings.brand_line; schemas/email.py same; base.html fallback "ULTRON". Welcome example title no longer "ChatBot".
- on_behalf signature / is_signed read ASSISTANT_NAME. response_factory page title = brand_line. Lead mail text and Knowledge page text say ULTRON.
- Left alone on purpose: DB name/PROJECT_SLUG "chatbot-backend", PUBLIC_BASE_URL domain, comments about the old ChatBot web apps, created_by="chatbot" data tag, prompt examples.
- Frontend names stay in ultron-desktop-client/src/lib/brand.ts (already "ULTRON").
- Tests: test_names_come_from_one_setting; 46 passed; tsc 0. Restarted 13:16 (tab c66).

## 2026-12-23 13:24-13:30 Backend + desktop app restarted (owner asked)

- The app ran from the owner's VS Code terminal (`npm run tauri dev`, since 08:00). Stopped only that npm tree (taskkill /T on its npm process), not the VS Code terminal.
- Backend restarted in tab c67; app now runs in tab c68 (`npm run tauri dev` in ultron-desktop-client). Window up 13:27, owner connected (nexus x2, chat x1). Health 10 ok (first read right after start showed some fail/degraded while warming up).

## 2026-12-23 13:35-13:40 Commit + push (owner asked: "commit and push the code")

- Commit on branch ultron-2026-12-21-web-base-model (153 files). Pushed to origin (new branch on GitHub).
- Left out: BotBackend/test_output.txt, test_unicode.txt, verify.txt (stray outputs), ultron-desktop-client/tsconfig.node.tsbuildinfo, reports/ (8 MB video + xlsx), and .github/workflows/ci.yml: GitHub refused it because this machine's GitHub login has no "workflow" scope. ci.yml is still on disk, uncommitted.
- Checked before: .env and data/plugin_secrets.dpapi git-ignored; no API keys or personal email addresses in the changes.

## 2026-12-23 14:05 .env.example made complete

Owner asked how someone who pulls the repo knows what to put in .env. BotBackend/.env.example already exists and README says "copy .env.example .env", but 10 settings of the real .env were missing: OLLAMA_BASE_URL/MODEL/VISION_MODEL, FREE_LLM_MODELS_BASE_URL/API_KEY/MODEL, HINGLISH_MODEL, ELEVENLABS_STT/TTS_MODEL, QWEN_ASR_MODEL; also OWNER_FULL_NAME. Added with code defaults and empty keys (no secrets). Now every setting name in the real .env is in the example. Not committed yet.
