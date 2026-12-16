# Contributing to ULTRON

Thank you for contributing to ULTRON. Follow these standards to keep automation deterministic, safe, and low-CPU.

## Development Rules

1. **Never commit secrets or local runtime data**:
   - Keep `.env`, `data/`, `logs/`, and `ULTRON_OWNER_CREDENTIALS.md` untracked.
   - Always run `python scripts/pre_commit_secret_scan.py` and confirm `0 violations detected`.
2. **Preserve desktop cool-down invariants**:
   - Avoid uncapped `requestAnimationFrame` loops, heavy SVG filters (`feGaussianBlur`), or continuous CSS `drop-shadow` animations in WebView2.
   - Gate polling/animation work with `document.hidden` where applicable.
3. **Keep backend tests hermetic**:
   - Mock external HTTP/LLM transports and use `tmp_path` for state stores.
   - Stop any running `BotBackend` daemon before running tests that open the embedded Qdrant store (`data/qdrant` lock).
4. **Verify before pushing**:
   - Backend: run `pytest` on the active test suites (`BotBackend/tests/`).
   - Frontend: run `npm run build` (`tsc && vite build`) and `npm test` inside `ultron-desktop-client/`.
