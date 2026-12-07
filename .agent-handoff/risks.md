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
- Dify Code sandbox network reachability to host bridge: UNKNOWN. Sandbox container lives on `docker_ssrf_proxy_network` (172.21.0.x), gateway 172.21.0.1. The KB node uses `http://172.21.0.1:8080/api/kb` with example fallback, but the bridge was not running during Step2 testing, so real connectivity is unverified. Must be checked on-site with bridge running; if unreachable, fall back to example or move KB read to bridge side.
- Dify KB node token: `BRIDGE_TOKEN` in `tools/build_chatflow_full.py` is empty; if the bridge access password is set, the node will get 401 from `/api/kb`. Must set the token in the Dify node code when deploying with a password-protected bridge.
- Whether to publish v32 (+ Step2 frontend) to Cloudflare now: await explicit user approval. Per user flow, commit+push is done but production not published.
- Whether and when to resume parked `feature/wf-view` static workflow work.
- A12 real PLC site status: UNKNOWN; requires user on-site execution and feedback.

## Risk Guidelines

- Keep risks concrete.
- Mark uncertainty as `UNKNOWN`.
- Include the source needed to resolve each unknown when possible.
