# OpenJarvis deep analysis, and what ULTRON should take from it (2026-12-18, 17:20)

Source: code in `C:\Users\hp\Desktop\open jarvis\src\openjarvis`, its running server, its local databases (opened read-only), and ULTRON's own code. The core parts were read (agent loop, tool runner, memory, approvals, security, skills, learning, scheduler, Teams channel); the evals, engines, mining and most connectors were only listed. Nothing was changed in either project. License: Apache-2.0, so code can be reused with the license notice.

## 1. State of the running copy

| Item | Finding |
|---|---|
| Server | Running on `127.0.0.1:8000`, the same port ULTRON's backend uses. `jarvis gui` defaults to 8000 and ignores `port = 8765` in the config. ULTRON's backend cannot run at the same time. |
| UI | `http://127.0.0.1:5173` |
| Agent runs at 17:18 | All 3 failed: Groq said "Invalid API Key". |
| Model | Server still offers `groq/qwen/qwen3.8-27b`. `config.toml` was changed to Ollama at 17:14, after the server started, so a restart is needed. |
| Knowledge memory | Off: the Rust extension is not built (VS Build Tools are broken on this PC). |

## 2. How it works

1. A question reaches an agent (default: `orchestrator`).
2. The model gets the list of tools and picks one, or answers.
3. Before a tool runs: permission check, private-data check, user confirmation if needed, timeout.
4. After it runs: the result is scanned for hidden instructions if it came from outside, then goes back to the model. Up to 10 rounds.
5. Every run is saved as a trace: steps, time, tokens, result.
6. In the background, facts about the user are pulled out of the chat and saved.
7. Optional: traces are used to improve settings, accepted only if a test score goes up.

It has no Windows control: no code for clicking, typing or reading app windows. Its Teams support needs a registered Microsoft bot; it cannot use the owner's own Teams chat.

## 3. Compared with ULTRON

| Ability | OpenJarvis | ULTRON now | Take it? |
|---|---|---|---|
| Control Windows apps | None | Yes | No |
| Loop guard | Yes | Already added | Done |
| Wrong tool name | Crashed in our earlier test | Step fails, the loop continues | No |
| Hidden instructions in web text | Fenced before the model sees it | Web-agent results are fenced; plain web results and the new web-help tips are **not** | **Yes** |
| Private data leaving the PC | Blocks web search after a secret or personal data was read | Masks secrets in places; no rule across steps | **Yes** |
| Learning from past runs | Counts a pattern only after 3+ runs with good results | Saves a macro after **one** run that was called complete | **Yes** |
| Trace per task | Full steps, time, tokens, searchable | Journal and log only | **Yes** |
| Remembered approvals | Ask once / each time / always, saved on disk, 24 h expiry | Asks every time; waiting tasks are lost on restart | Yes |
| Facts from chat | Background, automatic | Contacts, dates and "always/never" rules only | Yes, local model only |
| Test set | Large benchmark suite | Unit tests only | Small version |
| Doctor check | `jarvis doctor` | `/health/ready` and `/health/engines`; no port or key check found | Small |
| Daily briefing | Yes | Already has one | No |
| Model routing by difficulty | English keywords | Fixed order | Not as is |

## 4. Problem found in ULTRON while comparing

`execute_react_loop` saves a macro when a task is marked complete, has 2+ steps and **at least one** step worked. `data/nexus_workflows.json` holds 14 workflows. One (`macro-91e3964991`) is from the 05:45 run today, which said "Completed: 215" although the result was doubtful. Others are Teams/WhatsApp/Outlook "send" tasks whose steps only open an app or website.

If the same sentence is given again, the match can replay those steps. None has been replayed yet (all counts are 0).

## 5. Limits seen in OpenJarvis's own parts (tried on sample text)

- The injection scanner caught English attacks but missed the same attack in Hinglish. Fencing all outside text is safer than relying on the scan.
- The private-data check caught a password and an email, but missed "OTP 482913".
- The difficulty score rated the Teams task (Hinglish, 4 steps) 0.06, "trivial". It would send hard Hinglish tasks to the weakest model.

## 6. Suggested order

1. **Safe learning:** save a macro only when every needed step is verified, never for sending tasks, and use it only after 3 good runs. Review the 14 saved ones with the owner.
2. **Fence outside text** in the ReAct prompt (`last_output`, `history`, `web_help`).
3. **Private-data rule across steps:** after a secret, OTP or private window is seen, block web search and web requests for that task.
4. **Trace store** (SQLite) with steps, time, model and tokens, plus a page to view it.
5. **Small real-task test set** (10–15 Hinglish tasks, no real sending), run after each change.
6. **Approvals** saved on disk with expiry; "always allow" only for harmless actions, never for sending.
7. **Doctor check:** port 8000 taken, key valid, quota, desktop app answering.
8. **Background facts** from chat, local model only, with a page to view and delete them.

Not worth taking: energy tracking, mining, LoRA training (no GPU here), the 30+ chat channels, the Rust parts.
