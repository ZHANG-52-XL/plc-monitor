# Workspace Map

## Repository Structure

- `.`: git repository root; project code lives in the `plc-monitor/` subproject.
- `plc-monitor/bridge/bridge.py`: aiohttp + python-snap7 bridge; owns PLC polling, alarm state, KB, TTS, LLM proxy, WebSocket broadcast, and static file serving.
- `plc-monitor/index.html`, `js/`, `css/`, `sw.js`, `manifest.webmanifest`, `icons/`: offline-capable PWA frontend; no framework or build step.
- `plc-monitor/deploy/`: Cloudflare Pages snapshot; must be byte-identical to frontend sources before publish.
- `plc-monitor/tests/`: `test_lib.test.cjs`, `audit_static.test.cjs`, `test_bridge.py`, `e2e/test_app.py`.
- `plc-monitor/启动桥接.bat`: Windows manual bridge launcher with crash auto-restart; D-drive path first, C-drive fallback.
- `plc-monitor/bridge/data/`: runtime data (device config, alarm history, KB, TTS/LLM state); gitignored.
- `AGENT_HANDOFF.md`, `.agent-handoff/`: repository-local agent continuity state.

## Main Entry Points

- Start bridge (real mode): double-click `plc-monitor/启动桥接.bat`; keep the window open. Default URL `http://127.0.0.1:8080`, LAN URL printed at startup.
- Direct Python start: `cd plc-monitor/bridge && python bridge.py` (real) or `python bridge.py --demo` (simulated).
- Frontend entry: `plc-monitor/index.html`; served by bridge at `/`.
- Cloudflare production: `https://plc-monitor.pages.dev` (static only; no `/api/*` backend).
- Tailscale remote: `https://desktop-tr4tc1q.tail25ecc2.ts.net/` (reverse proxy to bridge via `tailscale serve --bg 8080`; 域名中是**数字 1**，不是字母 l——旧记录 `tr4tclq` 为笔误，实测 200)。

## Test Entry Points

Run from `D:\my-fitness-app\plc-monitor`:

- `node tests/test_lib.test.cjs` — frontend pure-function tests.
- `node tests/audit_static.test.cjs` — static contract checks, including source vs `deploy/` byte equality and SW version floor.
- `python tests/test_bridge.py` — bridge HTTP/WS/demo/logic tests on isolated ports; self-contained runner (`main()` at file end).
- `python tests/e2e/test_app.py` — Playwright E2E on isolated ports 8091–8100; independent browser contexts; no user runtime data.
- Full suite at 2026-12-06: 390 checks (lib 46 / static 12 / bridge 159 / E2E 173).

## Docs And Specs

- `plc-monitor/PRD.md`: product requirements and scope.
- `plc-monitor/DEVELOPMENT_PLAN.md`: architecture, environment, and phase plan.
- `plc-monitor/A12_CHECKLIST.md`: on-site S7-1200 connection checklist (pending).
- `plc-monitor/TAILSCALE_SETUP.md`: remote access deployment guide.
- `plc-monitor/REVIEW_2026-12-05.md`: decision and design review notes.
- `plc-monitor/design/`: UI previews and design references.

## Durable Project Context

- Domain: S7-1200 PLC monitoring PWA; Windows bridge + phone/tablet frontend over LAN or Tailscale.
- Read-only red line: never add PLC write functionality. PUT/GET enabled on PLC means any LAN snap7 client can write; recommend network isolation.
- Alarm source of truth: PLC variable bits, not MCGS touchscreen history.
- Local survival functions (alarm detection, acknowledgment/mute, TTS, KB, local search) must not depend on the internet; AI is an optional online fallback.
- Credentials must stay bridge-side: `bridge/password.txt`, `bridge/kb-password.txt`, `bridge/llm-config.json` are gitignored or not committed; frontend must not contain `wbpk_` or direct LLM endpoints.
- User workflow rule: tests green first, then commit and push, then publish only after explicit user confirmation.
- Runtime: bridge code changes require a bridge restart; static frontend files are read live from disk.
- SW strategy: network-first with cache fallback; `/api/*`, `/ws`, `/auth-check` are never cached.

## Project Conventions

- Keep `plc-monitor/deploy/` synchronized byte-for-byte with `index.html`, `sw.js`, `manifest.webmanifest`, `js/app.js`, `js/lib.js`, `css/style.css` before publish.
- Bump `sw.js` cache version on every frontend release.
- Publish command from `plc-monitor/`: `wrangler pages deploy deploy --project-name=plc-monitor --branch=main`; use PowerShell process-scope execution policy bypass with proxy variables cleared.
- Git remote `origin`: `https://github.com/ZHANG-52-XL/plc-monitor.git`, branch `main`.
- Commit messages and handoff notes in Simplified Chinese; no secrets in repository files.
