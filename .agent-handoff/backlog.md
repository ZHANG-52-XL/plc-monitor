# Task Backlog

- [ ] MCGS + FANUC M-10iD/12 detection (user request 2026-12-08): plan/template DONE (`plc-monitor/MCGS_FANUC_接入方案.md`), user chose path C. BLOCKED on site filling in DB signal addresses (DB20 heartbeat/status/data). After addresses confirmed: implement path B (naming convention `MCGS_*`/`FANUC_*` → aggregated status cards, reuse existing snap7 polling + alarm engine), add tests, full suite, commit+push. Strict read-only PLC red line.

- [ ] **NEW 2026-12-07 / scoped 2026-12-09 — 数字孪生工作站（机器人机床上下料）**：已交付设计方案 + AI 沟通协议 + 18 项待填清单（对话内，未落文件）。**范围已锁定**：运维监控（非教学演示）、手机/平板局域网查看、有常开工控机且同网段、视觉仅接 OK/NG。推荐（待用户确认）：在现有 plc-monitor bridge/PWA 上扩展，不另起仓库。下一步：①用户确认「扩展现有项目 or 独立新项目」；②现场盘点 6 项卡点（机器人选件、CNC FOCAS2/IP、S7-1200 型号固件、视觉结果来源、小车是否固定、PLC 变量表）。详见 `.workbuddy/memory/2026-12-09.md` 与 `decisions.md`。
- [ ] Publish Cloudflare **v33** WITH the Dify closed loop (user decision 2026-12-07, awaiting explicit confirmation); then verify production `/sw.js` returns `plc-monitor-v33`. All code committed + pushed via SSH (`0e07387`); `deploy/` synced; 431 tests green.
- [x] Dify feasibility + channel verification — COMPLETE 2026-12-06. Real SDK end-to-end PASS. See `plc-monitor/DIFY_RESOURCE_PLAN.md` §0.1/§6 and `tools/verify_dify_channel.py`.
- [x] Dify Step 1 COMPLETE 2026-12-07: local Dify 1.20.0 deployed + 8-node Chatflow built + E2E passed, user canvas review PASSED. See `DIFY_LOCAL_DEPLOY.md`.
- [x] Dify Step 2 COMPLETE 2026-12-07 (commits `30c8ccc`/`14c82b8`/`e0b3de0`/`bfea267`, pushed): bridge integration — alarm-trigger async POST `/v1/chat-messages` (one conversation per alarm), advice callback + two-stage TTS, continuous follow-up (30min/5 rounds/speak, user chose B), alarm-card "追问智能体" button + `/api/agent/ask` proxy, master switch, WorkBuddy fallback; live integration PASSED (real KB hit, follow-up same-session, WS broadcast). KB delivery changed from container→host HTTP (blocked by Dify Squid SSRF proxy, 403) to bridge-push via `<KB_JSON>` in query. Full suite 431 green.
- [x] Workflow visualization showcase COMPLETE 2026-12-07: `plc-monitor/design/wf-preview-v2.html` (system chain + Dify 8-node canvas, interactive demos), browser-opened; user satisfied. Supersedes parked `feature/wf-view` branch.
- [ ] Next version (queued 2026-12-07, user confirmed both): alarm WeChat/email notification (bridge-side push) and MCGS heartbeat-bit monitoring (requires script config in MCGS) — schedule after the Dify closed loop.
- [ ] A12 on-site S7-1200 connection: user-side execution only, follow `plc-monitor/A12_CHECKLIST.md`; user plans 近期单独安排 (near-term, standalone); do not attempt remotely.
- [ ] Parked branch `feature/wf-view` (old static workflow diagram) — SUPERSEDED by `wf-preview-v2.html`; delete branch only if user confirms cleanup.
- [ ] After any future non-trivial task, update `.agent-handoff/snapshot.md`, `work-log.md`, `validation.md`, and affected decision/backlog/risk files before final response.

## Backlog Guidelines

- Keep tasks actionable.
- Remove completed or obsolete items.
- Link items to risks, decisions, or files when useful.
