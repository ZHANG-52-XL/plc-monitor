# Task Backlog

- [ ] Publish Cloudflare v32 TOGETHER WITH the Dify closed loop (user decision 2026-12-07); then verify production `/sw.js` returns `plc-monitor-v32`.
- [x] Dify feasibility + channel verification — COMPLETE 2026-12-06. Real SDK end-to-end PASS. See `plc-monitor/DIFY_RESOURCE_PLAN.md` §0.1/§6 and `tools/verify_dify_channel.py`.
- [x] Dify Step 1 COMPLETE 2026-12-07: local Dify 1.20.0 deployed + Chatflow built + 3 E2E tests passed. See `DIFY_LOCAL_DEPLOY.md`. Awaiting user review of Step 1 output quality before Step 2.
- [ ] Dify Step 2 (after user validates Step 1 output): bridge integration — see details in the next backlog item.
- [ ] Dify Step 2 (after user validates Step 1 output quality): bridge integration — on alarm creation async POST `/v1/chat-messages` (one conversation per alarm), advice callback + two-stage TTS, alarm-card follow-up button, master switch for AI triggering, fallback to WorkBuddy no-key channel on Dify failure/timeout; then full test suite (currently 390 checks).
- [ ] Next version (queued 2026-12-07, user confirmed both): alarm WeChat/email notification (bridge-side push) and MCGS heartbeat-bit monitoring (requires script config in MCGS) — schedule after the Dify closed loop.
- [ ] A12 on-site S7-1200 connection: user-side execution only, follow `plc-monitor/A12_CHECKLIST.md`; user plans 近期单独安排 (near-term, standalone); do not attempt remotely.
- [ ] If user asks to resume parked visual work: restore local branch `feature/wf-view`, finish static workflow diagram, event timeline, and `demo.html`, then merge/republish after confirmation.
- [ ] After any future non-trivial task, update `.agent-handoff/snapshot.md`, `work-log.md`, `validation.md`, and affected decision/backlog/risk files before final response.

## Backlog Guidelines

- Keep tasks actionable.
- Remove completed or obsolete items.
- Link items to risks, decisions, or files when useful.
