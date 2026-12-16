# ULTRON — Master Project, Bug & Feature Status

**Owner:** Yogesh Pandey (`Yogi`) · `admin@ultron.ai`  
**Last Updated:** 2026-12-13  

---

## 1. Completed Features
- **Ultron Ember Theme & 3D UI/UX**:
  - Three.js 3D particle sphere (`UltronSphere3D.tsx`) on Login, Sidebar (`xs`), Home (`md`), Voice Console (`lg`), and Widget (`sm`).
  - 3D Maya Avatar with Three.js holographic aura (`MayaAvatar.tsx`) + avatar switcher in Settings (`3D Neural Sphere` ↔ `3D Maya Avatar`).
  - Glassmorphic alerts, callouts, and icon-badged toasts (`Toast.tsx`, `styles.css`).
  - Clean Core vs. Advanced collapsible sidebar (`Layout.tsx`) + Browser Mode guide (`Home.tsx`).
  - Responsive layout for **Desktop**, **Tablet (`<= 1024px`)**, and **Phone (`<= 640px` bottom navigation bar)**.
- **Unrestricted Power & Smart Execution**:
  - `Unrestricted` / `Guarded` permission toggle in Header, Chat, and Console (`NexusProvider.tsx`).
  - Smart intent router (`smartRouter.ts`) + 5-stage task pipeline (`taskPipeline.ts`: Analyze → Probe → Plan → Execute → Verify).
  - Proactive System Watchdog + Owner Standing Instructions (`systemWatchdog.ts`).
- **Local AI Stack & Memory**:
  - Rust/Tauri startup auto-bootstrapper for Ollama, Redis, and Qdrant (`src-tauri/src/commands/services.rs`).
  - Complex-task Ollama model `qwen3-vl:8b` with 5-minute (`300s`) timeout (`BotBackend/.env`, `NexusProvider.tsx`).
  - Redis task history memory (`redis_repository.py`, `orchestrator.py`) + local Qdrant RAG (`qdrantRag.ts`, `Knowledge.tsx`, `Chat.tsx`).
- **Voice, STT, TTS & Animation**:
  - Indian prosody & pitch-analyzed local TTS (`liveSpeech.ts`) + offline local STT (`localStt.ts`).
  - Click-or-Hold mic + Spacebar push-to-talk (`Console.tsx`).
  - Word-by-word animated replies (`AnimatedReply.tsx`).
- **Login, Profile & Connectors**:
  - Password show/hide eye icon + Remember email & password (`Login.tsx`).
  - Connectors Hub UI for Google Workspace OAuth & Microsoft Teams (`Settings.tsx`, `connectors.ts`).
  - Yogesh Pandey (`Yogi`) profile, Hinglish persona, and birthdays (`2005-06-03`, `Neeraj Pandey` `2002-01-09`) populated in `BotBackend` DB.

---

## 2. Bugs Found & Solved
| ID | Issue | Fix | Status |
|---|---|---|---|
| `BUG-01` | Stale `speakText` closure & WS reconnect on `silentMode` toggle | Added `silentModeRef` in `NexusProvider.tsx` | **Solved** |
| `BUG-02` | `.maya-3d-aura-wrap` size mismatch off-centered 3D aura | Added `.maya-3d-aura-wrap .ultron-sphere-3d` 100% sizing | **Solved** |
| `BUG-03` | Excessive React re-renders on `pointermove` in `MayaAvatar` | Updated `pointerRef.current` directly | **Solved** |
| `BUG-04` | Missing `systemWatchdog.ts` tests & false disconnect delta | Added `tests/systemWatchdog.test.mjs` & `open -> closed` guard | **Solved** |
| `BUG-05` | `http_local_request` ignored non-2xx HTTP status codes | Parsed HTTP/1.0 status line in `services.rs` | **Solved** |
| `BUG-06` | `abortTask` didn't stop `liveSpeech` + rapid utterance race | Called `stopLiveSpeech()` & added `utteranceSeq` token | **Solved** |
| `BUG-07` | Chat duplicate send race, file input reset, Maya tooltip | Added `sendingRef` + 2.5s timeout, input reset, dynamic title | **Solved** |
| `BUG-08` | Quick click on `Hold to talk` sent empty audio | Added Click-or-Hold dual gesture + `wantRecordingRef` | **Solved** |
| `BUG-09` | Hinglish `abhi working nahi hai` fallback notice | Normalized fallback text in `NexusProvider.tsx` | **Solved** |

---

## 3. Pending / Optional Items
- **Qdrant Standalone (`127.0.0.1:6333`)**: Open Docker Desktop and run `docker compose up -d` in `BotBackend`.
- **Full Windows PC Control**: Launch `npm run tauri dev` for native screen/UIA/shell automation.
- **Mobile / Phone App Roadmap (Tauri v2 Mobile / Android)**:
  - Responsive phone UI (`<= 640px` bottom nav) is already live.
  - Configurable remote backend URL (Tailscale/LAN) + Android native bridge (`#[cfg_attr(mobile, tauri::mobile_entry_point)]` in `src-tauri/src/lib.rs`) for phone-level access.
- **Git Commit**: Commit all `master` changes when ready.

---

## 4. Verification
- `npm run build` (`tsc && vite build`): **PASS**
- `npm test`: **13/13 unit test suites PASS**
- `npx cypress run --browser electron`: **5/5 E2E UI specs PASS** (`ultron_full_ui.cy.ts`)
