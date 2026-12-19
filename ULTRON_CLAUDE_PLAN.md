# ULTRON + Claude: plan (design only, code abhi nahi likha)

Lakshya: ULTRON ek smart assistant bane jo
- **(A)** Claude ko kaam de sake ("Claude se is repo ka bug fix karwao"), aur
- **(B)** Claude ki madad kar sake: Claude ULTRON ki Windows desktop shaktiyan use kar sake.

## 1. Aaj kya hai (code padh kar)

| Cheez | Haal | Kahan |
|---|---|---|
| MCP **client** (ULTRON doosre MCP servers ke tools use karta hai) | ✅ Hai: stdio/http/sse, OAuth, marketplace, tool toggle | `app/services/mcp_manager.py`, `app/api/v1/admin_mcp.py`, `data/mcp_servers.json` |
| Claude ka `mcpServers` JSON import | ✅ Hai | `mcp_manager.parse_claude_mcp_json` / `import_claude_json` |
| MCP tools planner registry mein (`mcp__*`) | ✅ Hai | `registry.sync_mcp_tools` |
| MCP **server** (Claude ULTRON ke tools bula sake) | ❌ Nahi hai | — |
| Anthropic/Claude LLM provider | ❌ Nahi hai. Providers: groq, gemini, openai, ollama, openai_compatible | `app/providers/llm/` |
| Claude Code ko kaam dena | ❌ Nahi hai | — |
| Code chalane ka safe agent (khatarnak commands ka pattern-check) | ✅ Hai | `app/nexus/application/code_agent.py` |
| Desktop actions (app, type, volume, file, screenshot, clipboard…) | ✅ Hai, desktop app se WS par | `app/nexus/domain/actions.py`, `ultron-desktop-client/src/desktop/executor.ts` |
| Policy + confirmation (risky kaam se pehle poochhna) | ✅ Hai | `policy.py`, `safety_gate.py`, `change_gate.py`, orchestrator `waiting_confirmation` |
| A2A swarm / AI governor (budget, halt) | ✅ Hai | `a2a_swarm.py`, `admin_swarm.py` |

Matlab aadha raasta bana hua hai. ULTRON MCP tools *use* kar sakta hai, par khud MCP *server* nahi hai, aur Claude se baat karne ka koi raasta nahi hai.

## 2. Design A: ULTRON Claude ko chalaye

**Flow:** user ka kehna ("Claude se ultron repo mein login bug fix karwao")
→ fast_router/planner naya action `claude.delegate` chunta hai
→ policy: hamesha **confirmation** card ("Claude ko ye kaam dun? Folder: X, budget: $Y")
→ ClaudeRunner kaam chalata hai, progress WS par UI ko stream hoti hai
→ aakhir mein saaf report: kya badla (diff/files), kitna kharcha, kya fail hua.

**Do tareeke:**
1. **Claude Code CLI (Phase 1, sabse aasaan):** `claude -p "<task>" --output-format stream-json --permission-mode default --max-turns N` chalana, `cwd` = user ka chuna hua folder.
   - Claude Code ke apne permission prompts kaam karte rehte hain.
   - Stream-json events UI par dikhte hain.
2. **Claude Agent SDK / Claude API (Phase 2):** Python SDK se session.
   - Model `claude-sonnet-5-5` (sasta, default) ya `claude-opus-5-5` (mushkil kaam).
   - ULTRON ke apne tools isme jod sakte hain. Isi se "chat ke liye Claude" bhi milta hai, yaani model_routing mein naya provider `anthropic`.

**Files (naye/badlav):**
- `app/nexus/application/claude_runner.py` (naya): subprocess/SDK chalana, stream padhna, timeout, kharcha jodna, cancel.
- `app/providers/llm/anthropic.py` (naya, Phase 2): `factory.py` aur `model_routing.json` mein provider `anthropic`.
- `app/nexus/domain/actions.py` + `registry.py`: actions `claude.delegate`, `claude.status`, `claude.cancel`.
- `policy.py`: `claude.delegate` hamesha HIGH risk, yaani confirmation zaroori.
- `app/api/v1/nexus.py`: WS events `nexus.claude.progress` / `nexus.claude.done`; REST `GET /api/v1/claude/runs`, `POST /api/v1/claude/runs/{id}/cancel`.
- UI: `src/pages/Console.tsx` mein "Claude run" panel (live steps, diff summary, Cancel); Settings mein Claude section (CLI path, default model, budget, allowed folders).
- `.env`: `ANTHROPIC_API_KEY` (sirf Phase 2). Admin env page par masked.

**Safety rules (A):**
- Har Claude run se pehle user ki haan. Folder ek allow-list mein hona chahiye (default: sirf user ke project folders).
- Claude ko diya gaya prompt `mask_secrets` se guzrega. `.env`, keys aur tokens prompt mein kabhi nahi jaayenge.
- Kharche ki seema: har run par `max_turns` aur `$` budget (governor budget se juda). Seema paar ho to run ruk jaaye aur saaf bataye.
- Git push, deploy, mail bhejna, delete jaise kaam Claude se tabhi karwane hain jab user ne alag se haan kahi ho. CLI ko `--permission-mode default` par rakhna hai, `bypassPermissions` kabhi nahi.
- Report imaandar ho: Claude ka exit status aur diff hi sach maana jaaye. "Ho gaya" tabhi jab run success ho.

## 3. Design B: ULTRON Claude ki madad kare (ULTRON = MCP server)

**Flow:** Claude Code / Claude desktop config mein `ultron` MCP server jodta hai
→ tool bulata hai (jaise `ultron_app_open`, `ultron_volume_set`, `ultron_screenshot`, `ultron_docs_search`, `ultron_contacts_find`, `ultron_reminder_add`)
→ ULTRON wahi NEXUS raasta chalata hai: policy → (zaroorat ho to) ULTRON UI par confirmation → desktop executor
→ asli nateeja wapas Claude ko.

**Files:**
- `app/mcp_server/server.py` (naya): MCP server, do tarah se chale:
  - **stdio** (`python -m app.mcp_server`), jo Claude Code mein sabse aasaan hai;
  - **streamable HTTP** `/mcp` (localhost only).
- `app/mcp_server/tools.py` (naya): sirf chune hue actions expose karna, kuch bhi auto nahi.
  - Shuruaat: `app.open`, `input.type_text`, `system.volume`, `system.battery`, `system.info`, `system.screenshot`, `clipboard.get/set`, `file.read/create`, documents RAG search, contacts search, reminders/tasks add.
  - `system.shell_exec`, `file.delete`, `system.lock` shuru mein **band**.
- Auth: har request par ULTRON token (Settings mein "Claude ke liye token banao"). Sirf `127.0.0.1`.
- Settings UI: "Claude ke saath jodo" button, jo Claude Code ke liye `claude mcp add ultron -- <cmd>` line copy karwaye, aur ek tool on/off list.

**Safety rules (B):**
- Har tool call ULTRON ki apni policy se guzrega. Risky kaam (type karna, file likhna, email) par ULTRON UI mein confirmation aayega. Claude khud haan nahi bol sakta.
- Desktop app chal raha ho tabhi desktop tools. Nahi to saaf error "ULTRON desktop app band hai".
- Contacts aur documents ke jawab mein sanitizer (phone/email mask) waise hi lagega jaise abhi.
- Har call ka trace: kisne bulaya (Claude), kya, nateeja.

## 4. ULTRON ko aur smart banana (OpenJarvis se seekh)

| Upgrade | Kya | Kahan |
|---|---|---|
| Loop guard | Same tool + same args 3 baar, ya A-B-A-B chakkar ho to rok do, model ko bata do | `orchestrator.execute_react_loop` |
| Tool error recovery | Galat tool naam ya galat schema par crash nahi; error model ko wapas dekar 1 baar dobara | `planner.py` / orchestrator |
| Traces + chhota eval set | Har task ka trace (steps, time, result) JSONL mein; 30–40 asli instructions ka eval jo har badlav ke baad chale (`tasks.py` jaisa) | `app/services/trace_store.py`, `tests/evals/` |
| `doctor` | Ek endpoint/page: saari keys, models, voice, DB, Redis, Qdrant, desktop link, Claude CLI ek jagah check | `GET /api/v1/health/doctor` + Settings tab |
| Memory facts | Jawab ke baad background mein user ke facts nikaal kar vault/memory mein (user ki marzi se) | `memory` service |
| Mushkil kaam Claude ko | Planner ko pata ho ki coding/lambe reasoning wale kaam `claude.delegate` ko de sakta hai (poochh kar) | planner prompt |

## 5. Phases (andaza)

| Phase | Kya milega | Andaza |
|---|---|---|
| **1 (sabse chhota kaam ka hissa)** | `claude.delegate` via Claude Code CLI: confirmation, folder allow-list, live progress, cancel, imaandar report. Plus loop guard. | 2–3 din |
| 2 | ULTRON MCP server (stdio) 8–10 safe tools ke saath + token + Settings "Claude se jodo" | 2–3 din |
| 3 | Anthropic provider (chat/planner mein Claude model), budget governor se juda | 1–2 din |
| 4 | Traces + eval set + doctor page + tool-error recovery | 2–3 din |
| 5 | Memory fact extraction, HTTP MCP, zyada tools | 2–4 din |

## 6. Khatre

- **Kharcha:** Claude API/Claude Code paise khaata hai. Budget aur max_turns zaroori; default model Sonnet rakhna hai.
- **Galat haathon mein desktop:** MCP server se koi bhi local program ULTRON chala sakta hai. Isliye token, localhost-only, aur risky tools default band.
- **Prompt injection:** Claude ko mila web/doc content ULTRON tools bulwa sakta hai. Har risky call par ULTRON ki confirmation hi aakhri gate hai.
- **Windows par Claude Code:** CLI install/PATH aur Git Bash ki zaroorat. Doctor isse jaanchega.
- **Secrets:** prompts aur traces mein `.env`/keys na jaayein. Pehle se maujood `mask_secrets` har jagah lagana hai.
- **Rust rebuild:** naye desktop actions ko Rust badlav chahiye to VS Build Tools theek karne honge. Isliye shuruaat sirf maujooda actions se.
