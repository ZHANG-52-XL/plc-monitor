# Risks, Blockers, And Unknowns

## Current Blockers

- none technical. Cloudflare v32 publish is pending user confirmation, not a technical blocker.

## Current Risks

- On PLC with PUT/GET enabled, any LAN snap7 client can write; network isolation is required. Never add PLC write features to the app.
- Bridge must be restarted after `bridge.py` changes; static files are live but Python code is not hot-reloaded.
- Cloudflare Pages is static-only: AI Q&A, TTS settings, KB edits, and ack/mute require a reachable bridge (LAN or Tailscale). Using `plc-monitor.pages.dev` without bridge address will leave these features unavailable.
- IndexedDB data is local to each device; clearing browser data or PWA removal can lose alarms/settings. Regular JSON export is the user's backup mechanism.
- AI quota is shared with the user's WorkBuddy personal workspace; failures degrade honestly and must not be replaced with fabricated answers.
- Service worker cache issues previously caused stale JS and non-functional buttons; keep network-first strategy and SW version bumps.
- Test-side SSE decoding must aggregate bytes before UTF-8 decode; per-chunk decode can corrupt multibyte Chinese words in assertions.

## Unknowns / Confirmations Needed

- Docker Desktop must be started by user from the desktop session (GUI process exits immediately when launched from agent command/PowerShell session). For live integration: user starts Docker Desktop, then `cd tools/dify-src/dify-main/docker && docker compose up -d`.
- RESOLVED 2026-12-07: Dify Code sandbox cannot reach host bridge — Squid SSRF proxy returns 403 for `172.21.0.1:8080`; request never reaches bridge. Fixed by bridge-pushing KB via query `<KB_JSON>` block (方案 A). Do NOT reintroduce container→host HTTP reads in DSL.
- Dify conversation_id is user-scoped: follow-up must use the same `user` as the first round. Code uses `deviceId` in both paths (consistent). When seeding test data manually, use the same user or Dify returns 404.
- wb-proxy container does NOT auto-restart with Docker Desktop; after Docker restart run `docker start wb-proxy` or the WorkBuddy LLM channel breaks.
- HTTP git proxy is unreliable (persistent 502 since 2026-12-07 ~12:26). RESOLVED for this repo by switching remote to SSH alias `github.com-plc` with dedicated key `~/.ssh/id_ed25519_plc`. If a future push fails with "Permission denied", the GitHub-side SSH key may have been removed — re-add the public key.

## 2026-12-07 13:09

SSH key generated (`~/.ssh/id_ed25519_plc`, ed25519, no passphrase), public key added to GitHub by user. SSH config alias `github.com-plc` → github.com:22 with that IdentityFile. Remote switched from HTTPS to `git@github.com-plc:ZHANG-52-XL/plc-monitor.git`. Push succeeded (`53bd973..4857a97`). Other repos still use HTTPS and remain exposed to proxy outages.
- Whether to publish v32 (+ Step2 frontend) to Cloudflare now: await explicit user approval. Per user flow, commit+push is done but production not published.
- Whether and when to resume parked `feature/wf-view` static workflow work.
- A12 real PLC site status: UNKNOWN; requires user on-site execution and feedback.

## Risk Guidelines

- Keep risks concrete.
- Mark uncertainty as `UNKNOWN`.
- Include the source needed to resolve each unknown when possible.
