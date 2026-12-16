# Stonic AI (`stonicai.com`) vs ULTRON: Deep Comparison & Upgrades

> Verified against `stonicai.com` public information and the ULTRON codebase (`c:\Users\hp\Desktop\ultron`).

---

## 1. Side-by-Side Comparison

| Dimension | Stonic AI (`stonicai.com`) | ULTRON (`c:\Users\hp\Desktop\ultron`) |
| :--- | :--- | :--- |
| **Platform** | Windows 10/11 (64-bit) desktop app | **Windows-native** (`Tauri v2` + `Win32` + `Windows UIA` + `FastAPI` + `MSSQL`) |
| **Visual Identity** | Sci-fi JARVIS-style interactive desktop character | **2050 Holographic HUD** + `NeuralCoreCanvas` (60fps audio-reactive orb) + `AnimatedReply` |
| **Character Modes** | Switchable personalities (*Assistant*, *Mentor*, *Friend*) | **Persona & Tone Engine** (`Executive Assistant`, `Technical Mentor`, `Friendly Companion`, `ULTRON Sovereign` presets + Roast 0–3 + Safe Words) |
| **Voice & Text** | Voice & text commands for PC & media control | Voice (`faster-whisper` / Groq / Deepgram + browser `localStt.ts` fallback) + Chat `/task` `/open` `/search` `/stop` + Live Intent Badge |
| **PC & Browser Control** | Open apps, manage files, browser form-filling & extraction | **Hybrid Windows UIA + Vision** (`uiaScript.ts` + `WM_GETTITLEBARINFOEX`), **`<10ms` `FastIntentRouter`** (apps, URLs, YouTube, web search), Delta-Frame Diff, Mouse-Takeover Auto-Pause |
| **Memory & Tools** | Basic preference memory + Stonic Cloud | **Encrypted Owner Vault**, Local `BGE-M3` PDF RAG (`My Files`), Contacts, Inbox & Smart Drafts, Organizer Tasks & Routines, Ambient Briefing, **MCP Hub & Live Internet Marketplace**, **Multi-Device Remote Control**, **AI Swarm & Governor** |
| **Licensing & Lock-in** | Free download + ~$79 lifetime license / Stonic Cloud subscription | **Self-hosted / Local-first** (Ollama local + Groq/Gemini/OpenAI fallback) — zero vendor lock-in |

---

## 2. Where ULTRON Already Leads Stonic AI

1. **Deep Extensibility via MCP Hub:** Live one-click connection to local and internet MCP servers (`registry.modelcontextprotocol.io`) + Claude `mcpServers` JSON import.
2. **Sovereign Encrypted Personal OS:** Not just a character overlay — full SQL + Qdrant RAG + AES-encrypted Vault + Privacy & Shield app/window blocklist.
3. **Deterministic Windows UIA Grounding + Safety:** Reads exact Win32/UIA control bounds, enforces `Esc×3` kill switch and physical mouse-takeover auto-pause.

---

## 3. Upgrades Ported from Stonic AI Comparison

1. **1-Click Character Mode Presets (`Settings -> Persona`):** Instant presets (`Executive Assistant`, `Technical Mentor`, `Friendly Companion`, `ULTRON Sovereign`) in `Settings.tsx`.
2. **`<10ms` URL, Site & Media Fast-Routes (`fast_router.py`):** Instant `browser.open_url` routing for direct URLs, site shortcuts (`youtube`, `gmail`, `github`, `chatgpt`, `linkedin`, `whatsapp`, `google`), and `"play <query> on youtube"` commands without waiting for an LLM turn.

---

## 4. R&D Breakthroughs: How ULTRON Beats BOTH Skydive & Stonic AI

1. **Multi-Step Deterministic Compound Compiler (`FastIntentRouter.match_plan`):**
   - Safe multi-step instructions like `"mute volume and open youtube and open notepad"` or `"open chat tab and navigate to settings"` compile directly into a multi-segment `SegmentedTaskPlan` in `<10ms` with **0 LLM calls** (whereas Skydive & Stonic hit cloud LLM/planning latency). Complex/conditional clauses safely fall back to the LLM planner.
2. **Skydive-Grade Visual Pointer on Windows (`ui.guide` — "Guide Mode"):**
   - Queries like `"where is the Dark Mode toggle?"` or `"highlight Save Changes"` inspect the live Windows UIA tree (`find_element_by_query`), spotlight the exact control's bounding box & coordinates in Live View without clicking, and obey Privacy Shield exclusions.
3. **Always-On Safety & Self-Healing Transport:**
   - **Delta-Frame Deduplication (`computeFrameFingerprint`)**: Skips unchanged frames within 1.5s during 20 FPS streaming.
   - **Human Mouse-Takeover Auto-Pause (`isSyntheticInputWindow`)**: Automatically pauses active GUI tasks when physical user mouse movement is detected.
   - **Auto-Healing WebSocket**: Never stops permanently after 8 retries; recovers automatically on 30s background ticks and window `focus` / `online` events.
