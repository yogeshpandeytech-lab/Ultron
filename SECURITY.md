# Security Policy

## Reporting a Vulnerability

This repository is a private project (`yogeshpandeytech-lab/Ultron`). If you discover a security vulnerability, credential leak, or unsafe automation bypass:

1. **Do not** open a public issue or post exploit details in shared logs.
2. Report findings directly to the repository owner with reproduction steps, affected component (`BotBackend`, `ultron-desktop-client`, or `src-tauri`), and potential impact.
3. Rotate any exposed API keys, JWT secrets, or device pairing tokens immediately via **Admin → Environment (`.env`)**.

---

## Built-In Security Controls

ULTRON enforces defense-in-depth across autonomous execution, voice/text intake, remote viewing, and repository hygiene:

| Layer | Protection | Implementation |
| --- | --- | --- |
| **Input & Output Secret Sanitization** | Masks API keys, bearer tokens, and secrets before logs, planner prompts, and Redis persistence | `BotBackend/app/core/sanitizer.py` (`mask_secrets`) |
| **Pre-Commit Secret Scanning** | Scans tracked files for hardcoded credentials, private keys, and high-risk tokens | `scripts/pre_commit_secret_scan.py` |
| **Homoglyph & Confusable Shield** | Folds Unicode confusables and strips zero-width characters before evaluating risky UI targets (`Send`, `Pay`, `Delete`, Hindi equivalents) | `BotBackend/app/nexus/application/safety_gate.py` |
| **Shell Injection Blocker** | Denies piped remote-script execution patterns (`curl \| sh`, `wget \| pwsh`, etc.) | `BotBackend/app/nexus/application/safety_gate.py` |
| **Sensitive Window Privacy Shield** | Blocks pixel capture and pauses visual loops when banking, password managers, mail clients, or denylisted apps are focused; supports private window-only compositing | `BotBackend/app/nexus/application/orchestrator.py`, `windows_background.py`, `uiScan.ts` |
| **Target-Only High-Risk Approval** | Paired remote controllers cannot approve high-risk actions (`system.shell_exec`, destructive ops); confirmation is restricted to the target device | `BotBackend/app/api/v1/nexus.py` |
| **Admin Loopback & JWT Guard** | Admin `.env` and model-routing endpoints require authenticated `admin` role + loopback/strict token validation and preserve masked secrets | `BotBackend/app/api/v1/admin_env.py`, `admin_models.py` |
| **Stream Divergence Protection** | Halts execution cleanly if a retried LLM stream mutates an already-executed step | `BotBackend/app/nexus/application/stream_guard.py` |

---

## Operational Security Checklist

- Never commit `.env`, `ULTRON_OWNER_CREDENTIALS.md`, database files (`*.db`, `data/`), or local credential artifacts.
- Keep `scripts/pre_commit_secret_scan.py` returning `0 violations detected` before every commit or push.
- Review **Privacy & Shield** allowlist/denylist rules before enabling Remote Viewing or autonomous GUI execution.
