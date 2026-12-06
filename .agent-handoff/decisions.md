# Decision Log

| Date | Decision | Reason | Evidence |
| --- | --- | --- | --- |
| 2026-12-06 | Use multi-document Agent handoff memory. | Keep current state fast to read while preserving decisions, validation, backlog, and risks in dedicated files. | Bootstrap action via `agent-handoff` skill. |
| 2026-12-06 | Keep handoff files committed in the repository. | They are repository-local continuity state intended to survive across sessions and hosts; no secrets are included. | User request to establish project handoff mechanism; files contain only verified repo facts. |
| 2026-11-27 | PLC alarms derive from PLC variable bits, not MCGS touchscreen history. | Matches available signal source and avoids depending on HMI history. | `plc-monitor/PRD.md`, project memory. |
| 2026-12-05 | Never add PLC write functionality. | Safety red line; PUT/GET already enabled on PLC and LAN clients could write. | Project safety notes; `A12_CHECKLIST.md`. |
| 2026-12-05 | Remote access via Tailscale + `tailscale serve --bg 8080`, not public port exposure. | Automatic HTTPS/WSS reverse proxy without opening router ports or changing bridge code. | `plc-monitor/TAILSCALE_SETUP.md`. |
| 2026-12-05 | Abandon motion/animation library direction and restore WorkBuddy theme UI. | User reviewed and rejected the motion variant; final UI uses theme tokens and calm micro-interactions. | Git history (revert `f7cdc32`), project memory. |
| 2026-12-05 | Service worker uses network-first for static shell, never caches `/api/*`, `/ws`, `/auth-check`. | Cache-first caused iPad to reuse old `app.js` so agent buttons had no handlers. | Commit `58cd47d`; `.agent-handoff/validation.md`. |
| 2026-12-05 | Cross-device config sync uses bridge as authority with soft-delete tombstones. | Keeps devices consistent across clients while preserving offline-added local devices. | Bridge `devices` broadcast and `deleted.json` logic. |
| 2026-12-05 | AI access is optional and bridge-proxied; credentials never reach frontend. | Protects public key/origin contract and keeps local survival functions independent of internet. | `bridge/llm-config.json` handling; static audit assertions. |
| 2026-12-06 | AI thinking trace uses real step events plus true streaming deltas, not fabricated reasoning text. | User requires data authenticity; model internal chain-of-thought is not returned by the channel. | Slice seven implementation (`fd73614`), user-confirmed requirements. |
| 2026-12-06 | Park static workflow SVG view on branch `feature/wf-view`; prioritize thinking trace. | User clarified the real need was to see how the agent works at runtime, not a static architecture diagram. | Branch `feature/wf-view` at `54a0ccc`; user confirmation. |
| 2026-12-06 | Dify, if adopted, would replace only AI Q&A + thinking trace; deterministic bridge logic stays. | Dify has no PLC access and local survival functions must work offline; replacing the whole agent would mean rewriting the bridge. | Read-only analysis; resource plan in `plc-monitor/DIFY_RESOURCE_PLAN.md`; no implementation started. |
| 2026-12-07 | Multi-turn requirement forces Dify app type to Chatflow (not Workflow); the alarm-triggered one-shot path becomes a Chatflow turn with a seeded query. | Multi-turn memory needs `conversation_id` + `/v1/chat-messages`; Workflow is stateless and API-incompatible (`not_chat_app` error). | Dify docs: Chatflow has sys.conversation_id/sys.dialogue_count, conversation variables, LLM memory; current `sendQuestion()` in app.js is single-turn (no conversation_id). |
| 2026-12-07 | Dify closed-loop requirements LOCKED via 4-round Q&A (14 decisions): phased implementation (deploy Dify + Chatflow first, bridge integration second); local Docker self-host; ALL alarms auto-trigger with a bridge master switch; trigger on alarm creation; one conversation per alarm; two-stage TTS (alarm summary, then advice); follow-up answers display-only; follow-up entry via alarm-card button; KB stays bridge-side `kb.json` single source (user edits in workbench, Dify reads via HTTP); on Dify failure fall back to WorkBuddy no-key channel; publish Cloudflare v32 together with the closed loop; delete `tools/` download residues (done, 1.14 GB freed); A12 on-site near-term standalone; alarm push notification + MCGS heartbeat both queued for next version. | User answered every pending item through structured Q&A; visible agent workflow is a hard requirement ("真正能看见是怎么工作的"), satisfied by Dify canvas on local self-host. | `plc-monitor/DIFY_INTEGRATION_PLAN.md` §6 confirmed table; AskUserQuestion rounds 2026-12-07. |

## Decision Guidelines

- Record durable decisions only.
- Include reason and evidence.
- Do not record guesses as decisions.
- If evidence is missing, mark it as `UNKNOWN`.
