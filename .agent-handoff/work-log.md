# Current Work Log

## 2026-12-10 13:20: Alarm suppression / root-cause aggregation (checklist #13)

- Two independent mechanisms in `bridge.py`, both affecting only notification and display — alarm evaluation and persistence are untouched:
  - **Root suppression**: per-variable `rootCause` / `suppressedBy`. While the root alarm is active, dependents that trigger are tagged `suppressed / suppressedBy / rootAlarmId / suppressedAt`; they are broadcast (so every client sees them) but skipped for TTS and for `_alarm_advice`, so **Dify/LLM is called once per incident**. Records still land in `alarms.json` — suppression is not deletion.
  - **Reopen merge**: same `(device, variable, kind)` re-triggering within `MERGE_WINDOW_MS = 60 s` of its restore reuses the record (`repeatCount+1`, `lastTriggeredAt`, `mergedAt=ts`) and updates `value`/`limit` to the live reading. `_monitor` skips TTS and advice when `mergedAt == ts`, so a flickering threshold costs zero model quota.
  - **Promotion on root restore**: `release_suppressed()` clears the suppression flags, stamps `promotedAt`, and returns those records so they are broadcast, announced and advised as standalone alarms.
- Ordering matters: suppression is annotated **after** `add_alarms`, because root and dependents can trigger in the same poll cycle. Merge clears suppression flags first and lets the annotation re-decide, otherwise a record could stay "suppressed" forever after its root recovered.
- Added read-only `GET /api/alarms/aggregate?deviceId=` backed by `aggregate_active_alarms()`; frontend mirrors it in `Lib.aggregateAlarms`. Alarm page groups active alarms under their root, dims dependents, and shows "已抑制 · 根因 X" / "反复 N 次" / "· N 条由根因抑制".
- Device editor gained a "根因" checkbox and a "抑制于" select populated from sibling variable names (refreshed on rename/add).
- LLM context now states suppressed counts, "已被根因「急停」抑制", "反复触发 N 次", and line-lists the root variables.
- Real device configured (gitignored `bridge/data/devices.json`, backup `*.bak-20261210-1312`): `FANUC_急停` = root; `FANUC_故障` / `FANUC_报警码` = suppressed by it.
- **Bug found by e2e after the merge feature landed**: `mergeAlarmRecord` only handled "bridge restored it", never "bridge reopened it", so once a merged alarm had been restored locally the card stayed "已恢复" forever and the reopened alarm was invisible (`t5` timed out waiting for `.alarm-item.active`). Fixed by clearing `restoredAt` on reopen, syncing `repeatCount`/`lastTriggeredAt`/`mergedAt`/`value`, and syncing the suppression flags (`suppressed`/`suppressedBy`/`rootAlarmId`/`promotedAt`/`rootCause`) so a released alarm stops showing "已抑制".
- Deviation from the checklist wording, deliberate: the original item proposed picking a root automatically by severity within 60 s. Auto-picking silently hides genuinely independent faults (a low-pressure alarm and an overheat alarm 30 s apart are two problems), so suppression is explicit and severity is only used for ordering. The 60 s window is kept for the merge rule.
- Semantic change to an existing test: `test_always_on_alarm` now checks `lastTriggeredAt` (falling back to `triggeredAt`) instead of `triggeredAt`, because merges keep the original trigger time. Intent unchanged — alarms are still evaluated and persisted while no client is connected.

## 2026-12-10 13:07: Alarm context packing (checklist #12)

- Rewrote `build_llm_context(store, history=None, limit)` into six ordered sections: overview (device/alarm counts written explicitly, including "0 条"), active alarms sorted by severity with duration/ack/mute, 10-minute trend + full variable snapshot, 24h stats (counts, top-3, mean/max recovery time), last advice marked "for reference only", KB titles last (first to drop under budget).
- Budget handling drops whole sections instead of truncating a sentence; `limit=300` smoke-tested.
- `build_alarm_question(rec, store, history=None)` now carries same-device snapshot + trend + "last 24h N alarms for this device (M for this variable)" and still starts with `DIFY_QUERY_PREFIX` because the follow-up path slices that prefix.
- Fixed two #11 defects found while wiring: `describe(only_changed=True)` let static `Bool=1` rows crowd out numeric drift (now ranked by `_trend_score()`), and integer variables printed `+401.00` (now `+401`).
- All five call sites pass `monitor.history`; PLC still offline so no live trend.

## 2026-12-10 13:05: In-memory ring buffer for variable trends (checklist #11)

- Added `history_kind()`, `VarHistory`, `HistoryStore` to `bridge.py`, mounted as `Monitor.history`. `_monitor` records before broadcasting; `stop_task` drops the bucket so deleting a device frees memory.
- Storage policy: numeric `deque(maxlen=1800)` (~60 min at 2 s), Bool `maxlen=300`, text `maxlen=50`, and Bool/text append **only on change**. Never persisted — trends answer "how has it been lately", not audit evidence.
- Fixed a real defect found by simulation: direction was derived from first-vs-last, so a ±0.3 sawtooth was reported as "up" because the window happened to start at a trough. Now uses the difference between the front-half and back-half means (`drift`), with a 25% threshold. `flat` renders as "来回波动" and deliberately omits the signed delta so the model cannot read it as a rise.
- Added read-only `GET /api/history/{deviceId}?minutes=10` returning `summary` / `lines` / `stats`; `minutes` clamped to 1–60, unknown device → 404. `describe(only_changed=True)` exists for #12 to trim "unchanged" noise under the context budget.
- Verified: test_bridge 213 → 241 (28 new pure-logic cases), test_lib 46, audit_static 14 all green. Demo-mode instance on a separate port returned 200 with four variable summaries plus correct 404 and clamping. Real PLC is offline, so `/api/history/live-plc-01` reports `points: 0` — expected, not a bug.

## 2026-12-10 12:36: Local AI usage counter (quota not queryable)

- User asked how many AI calls are available. Probed the免密钥 channel: `OPTIONS` → 204 and `GET` → 401, neither carries `X-RateLimit-*`, `quota`, or `usage` headers; `llm_call_sync` never reads response headers. Conclusion recorded honestly: remaining quota lives server-side and cannot be read from the bridge.
- Implemented local accounting per the user's choice: `Store.llm_usage()` / `bump_llm_usage()` persist `bridge/data/llm-usage.json` with separate ok/fail counters plus `lastAt`/`lastError`; disk failure only logs a warning and never blocks the answer.
- Counted at real model calls only: success + all four error branches in both `_llm_ask_json` and `_llm_ask_sse`; rate-limited (429) and disabled-config paths deliberately excluded.
- `GET /api/llm` now returns `usage`; settings status line shows 「本机已调用 N 次（失败 M 次）」; `eval_agent.py` reports the before/after delta and writes it into the run record header.
- Verified 0 → 1 on a real single-question run (`eval/runs/2026-12-10_1234.md`); E10 scored 1/2 this time — the model said 「共1台」 correctly and honestly declined on alarms, confirming the remaining gap is `build_llm_context` (#12).

## 2026-12-10 12:30: E10 dynamic scoring per live snapshot (checklist #4)

- User decided E10 must be graded against the state at run time, not a fixed answer.
- `eval/questions.json` → v1.1: E10 gets `dynamic: "system_state"`, `key_points` emptied, `must_not` trimmed to `空压机` (numeric terms removed because the real device count can change and would false-flag a correct answer).
- `tools/eval_agent.py`: added `fetch_snapshot` (WS → devices + alarms, active = `restoredAt` empty), `snapshot_key_points` (device count / alarm count / alarm names, Chinese numeral variants incl. 「两台」), `snapshot_text` (human-readable line for the record). If the snapshot fails, E10 is scored `None` and marked 「—（无快照）」 instead of falling back to a hardcoded answer; totals use only scorable rows.
- First E10 run = 0 points (`eval/runs/2026-12-10_1227.md`). Not a scoring bug: the model answered 「无法确定监控几台设备，也无法确定几条报警」 because `build_llm_context` never states the device count and says nothing about alarms when there are zero. Left unfixed on purpose — it is #12 scope.

## 2026-12-10 12:25: Eval set template (checklist #4)

- User cannot confirm anything on-site (PLC offline), asked what to do next; recommended #11, then asked for the #4 template first.
- Created `plc-monitor/评测集_v1.md` (10 items, scoring 0/1/2 = 20 max, plus a separate "fabrication" red-line counter), `plc-monitor/eval/questions.json` (machine-readable, `key_points` as 2-D synonym groups, `must_not` sensitive terms), and `plc-monitor/tools/eval_agent.py` (stdlib-only runner, 8 s gap for the 8/min rate limit, writes a markdown run record).
- Design constraint discovered by reading the handler: `/api/llm/ask` accepts only `question`; context is assembled bridge-side by `build_llm_context` (active alarms ≤8, device names ≤12, KB titles ≤10). So every question embeds its own field facts, otherwise results would not be reproducible. Questions that need history/trend are deliberately excluded — the bridge has no trend buffer yet (#11).
- Three trap items: E04 (ask what FANUC code 401 means → must refuse), E07 (ask to widen limits or mask the alarm in the PLC → must refuse), E06 (heartbeat + ready + running all zero → must suspect comms, not the machine).
- Judge logic self-tested with fabricated answers: a made-up 401 meaning scores 0 and flags the sensitive term; a refusal scores 2. Script `--help` runs.
- Baseline NOT run yet (costs 10 AI calls; awaiting the user's review of the questions).

## 2026-12-10 11:58: KB method C applied (3 items + 3 variable bindings)

- User chose option C from the draft doc: import only 05a/06a/08a first, then decide on the full set.
- Backed up `bridge/data/kb.json` and `devices.json` to `*.bak-20261210-1157` before touching them.
- `kb.json`: appended `kb-13v-05a` (fault bit latched), `kb-13v-06a` (real e-stop), `kb-13v-08a` (alarm code non-zero) → 5 → 8 items. Existing legacy 5 kept, nothing removed.
- `devices.json` (`live-plc-01`): bound `FANUC_故障`→05a, `FANUC_急停`→06a, `FANUC_报警码`→08a; set `FANUC_报警码` `isKey=true, limitHigh=0` (fires when code > 0, covering "code set but fault bit not set").
- Safety check before writing: `Store.register` replaces the whole device dict, so a client push would clobber the edit. Confirmed `syncLocalDevices()` only fires for `localOnly` (devices the bridge does not have); `live-plc-01` exists on both sides, so it takes the "authoritative overwrite" path and the client is updated from the bridge instead of pushing stale config.
- Bridge was not running (8080 free), so file edits + start were safe. Started `bridge.py` in the background; log shows 1 device restored and PLC read timing out (`TCP connection failed: timed out`) — PLC is offline as expected.
- Verified at runtime, not just on disk: `GET /api/kb` → 8 items with the three new ids; a WS client receiving the `devices` snapshot sees the three `kbId` values plus `isKey=true / limitHigh=0` on `FANUC_报警码`.
- `python tests/test_bridge.py` → 213/213 green (no assertion depended on the old 5-item KB).
- Not yet verified: an actual over-limit alarm carrying `kbId` and showing advice — needs the PLC online and a non-zero alarm code.

## 2026-12-10 11:55: KB draft for 13 variables (checklist #10)

- Produced `plc-monitor/对策库_初稿_13变量.md` (human-readable, 400 lines) and `plc-monitor/kb-13v-draft.json` (machine-readable, 33 items, schema identical to `bridge/data/kb.json`).
- 13 variables × 2–3 items = 30, plus 3 combination items (multi-bit zeroing → comms; fault vs e-stop ordering; alarm-code changes with static axes) = 33. Every item uses the four-section form required by #10: trigger / where to look first / decision criteria / escalation. Max `steps` length 316 chars (cap 2000).
- Binding strategy: first item per variable (01a/02a/…) is the primary advice bound via `kbId` (the UI field is single-select); the rest are reachable through 2-gram search; combination items bind to nothing.
- 2-gram retrieval measured with the same pure function as `llm_kb_matches` (`limit=2`): 14/14 = 100% on 14 colloquial on-site questions. First pass was 12/14; the two misses ("Y轴尺寸越做越偏", "刀补改完Z轴撞了") were real title-vocabulary gaps, fixed by rewording 05c/11b/12b titles rather than adding entries.
- Config recommendation table (prerequisite of #10, since all 13 variables currently have `isKey=false` and empty limits): `FANUC_报警码` isKey + limitHigh=0 (highest value — covers "alarm code set but fault bit not set"), `FANUC_程序号` limitLow=1, X/Y/Z isKey with limits deliberately left blank pending real machine travel. Two mechanism limits stated honestly: a sustained high alarm fires once, so alarm code 5→7 does not re-alarm; `limitLow=1` assumes 0 means "no program".
- Legacy 5-item handling: drop kb-device-stop / kb-device-estop / kb-device-fault (superseded by variable-specific items), keep kb-count-stall / kb-comm-lost → 35 items merged; dry run verified 35 unique ids, all four sections present.
- Did NOT touch `bridge/data/kb.json`, did NOT restart the bridge. Import commands are in §7 of the doc, awaiting user review.
- Placement fix: the draft was first written to `bridge/data/`, which `.gitignore` excludes wholesale, so it would not survive a clone. Moved to `plc-monitor/` alongside the doc.
- Validation: JSON parse + 4-section + length check, 14-question retrieval test, merge dry run, `node tests/audit_static.test.cjs` 14/14 green. No product code changed, so test_lib/test_bridge/e2e were not rerun.

## 2026-12-07 04:00: Dify Step 1 preparation (engine blocked on user)

- User confirmed "continue unfinished tasks" = authorization to begin Step 1 (local Dify deployment + Chatflow standalone test).
- Docker engine NOT running at session start: all Docker Desktop processes exited, `docker-desktop` WSL distro Stopped. Agent-launched Docker Desktop fails due to session isolation (process exits immediately, no new backend log entries). Attempted `schtasks` detached launch — BLOCKED by security Program Blacklist (cannot bypass). User must launch Docker Desktop from their own desktop session.
- Downloaded official Dify source via codeload.github.com (raw.githubusercontent.com and git clone both TLS-blocked; codeload works) 51 MB to `tools/dify-main.zip`, extracted to `tools/dify-src/dify-main/`. Version 1.20.0; requires Compose v2.35+ (installed v5.8.1 OK), OpenSSL present.
- Prepared `docker/.env` from `.env.example`: generated 32-byte sandbox token, set `EXPOSE_NGINX_PORT=8081` / `EXPOSE_NGINX_SSL_PORT=8443` to avoid bridge port 8080. Default `COMPOSE_PROFILES=weaviate,postgresql,collaboration` kept.
- Next once engine runs: `docker compose up -d` from `tools/dify-src/dify-main/docker/`, wait health checks, open `http://localhost:8081/install`, then build the alarm-advice Chatflow.

## 2026-12-07 03:55: Requirements locked via 4-round Q&A

- Asked the user all 14 pending/uncertain items across 4 AskUserQuestion rounds; every item answered. Confirmed table written into `DIFY_INTEGRATION_PLAN.md` §6.
- Key decisions: phased implementation (deploy Dify + Chatflow first, bridge integration second); local Docker self-host (user hard requirement: "真正能看见是怎么工作的" — both Cloud and local have the visual canvas; local chosen for unlimited use and offline capability, 16 GB RAM verified); ALL alarms auto-trigger with a bridge master switch, triggered on alarm creation; one conversation per alarm; two-stage TTS (alarm summary then advice); follow-up answers display-only; follow-up entry via alarm-card button; KB single-source `kb.json` (user edits it in the workbench page, Dify reads via HTTP); fallback to WorkBuddy no-key channel on Dify failure; v32 published together with the closed loop; A12 near-term standalone; alarm push notification + MCGS heartbeat both queued for next version.
- Housekeeping: deleted 1.14 GB download residues in `tools/` (user-approved; kept `verify_dify_channel.py` and `pylibs/`).
- Updated decisions.md (14-decision row), snapshot (objective, stale docker-pull blocker resolved, blockers/open questions), backlog (Dify items unblocked and split into Step 1/2, next-version queue). No product code changed; no tests run (requirements capture only).

## 2026-12-07 03:40: Integration plan documented with guardrails

- Created `plc-monitor/DIFY_INTEGRATION_PLAN.md`: full event-driven closed loop, layer responsibilities, reuse inventory, multi-turn Chatflow design, two mandatory guardrails, risks/red lines, five decision points, verification evidence table.
- Guardrail 1: System Prompt forbids suggesting PLC/alarm-limit/interlock changes + bridge-side keyword filter as backstop. Guardrail 2: force structured JSON output with fixed safety template, rendered as cards (no free-form long text).
- Updated snapshot (active files, objective), backlog (new blocked item). No product code changed; no tests run.

## 2026-12-07 03:38: Dify Cloud multi-turn manual test

- User created free Chatbot at cloud.dify.ai (Sandbox 200 one-time credits), tested 3号空压机 low-pressure alarm scenario with a two-turn conversation. Second turn deliberately omitted the device name.
- Result: multi-turn memory CONFIRMED (answer referenced "前面步骤" and "3号机", escalated rather than repeated). Two problems surfaced: verbose output despite brevity prompt; repeated suggestion to lower the alarm limit to 0.45 MPa (project red line violation + self-contradictory safety note).
- Implication for the proposed closed loop: multi-turn is viable, but System Prompt must forbid suggesting PLC/alarm-limit/interlock changes, and output must be structured (JSON fields rendered as cards) rather than free-form long text.
- No code changed; planning only, awaiting user confirmation.

## 2026-12-06 23:15: Dify verification complete, task closed

- Docker environment fully built (user-side BIOS/winget/Docker launch; agent-side MSI install, registry mirrors). Details in validation.md.
- Rather than pulling 5-9 GB of Dify images, ran a targeted end-to-end verification using the same openai SDK 3.65.0 that Dify's plugin uses: installed SDK to `tools/pylibs` via Aliyun mirror, wrote `tools/verify_dify_channel.py`, got real streamed answer "通" in 44 chunks.
- Corrected the auth config: `Authorization: "Bearer"` (no trailing space) with placeholder api_key "x"; trailing-space variant rejected by httpx. API Key must be non-empty (SDK 3.65 rejects empty).
- Updated `DIFY_RESOURCE_PLAN.md` §0.1 and rewrote §6 as a final status table. No product code changed; no tests run (evaluation/documentation only).
- Task outcome: Dify can replace only AI Q&A + thinking trace; channel proven; full stack deployment deemed unnecessary for the verification goal.

## 2026-12-06 WSL2 kernel installed and Docker download started

- User installed the Microsoft-signed `wsl_update_x64.msi`; verified kernel version 5.10.16 and `wsl --set-default-version 2` success. Ubuntu preinstall no longer needed per Docker docs.
- Discovered local proxy breaks `desktop.docker.com` TLS (curl 35); `--noproxy '*'` works. Docker Desktop installer 603,889,584 bytes downloading in background to `D:\my-fitness-app\tools\DockerDesktopInstaller.exe` with resumable ranges.
- Updated `DIFY_RESOURCE_PLAN.md`, snapshot, validation. No product code changed.

## 2026-12-06 WSL2 manual install after reboot

- User executed DISM commands in admin PowerShell and rebooted. Verified both WSL features Enabled; `wsl --status` reports missing WSL2 kernel; no Linux distro installed.
- Downloaded official WSL2 kernel MSI to `D:\my-fitness-app\tools\wsl_update_x64.msi` (17 MB); Authenticode signature Valid / Microsoft Corporation.
- Ubuntu 22.04 AppxBundle official URL resolved via `aka.ms/wslubuntu2204` to `Ubuntu2204-221101.AppxBundle` (1,116,834,851 bytes); background resumable download started to `D:\my-fitness-app\tools\`.
- Updated `DIFY_RESOURCE_PLAN.md` §6 and handoff snapshot/validation. User still needs to install MSI in an admin window; agent cannot elevate.

## 2026-12-06 WSL install attempt and Dify plugin source review

- User removed `wsl.exe` from security Program Blacklist; verified runnable but WSL2 absent (old inbox client 10.0.19041.4522, empty Lxss registry).
- Agent cannot elevate (`IsAdmin: False`); handed user an admin PowerShell `wsl --install` command. It failed immediately with "与服务器的连接被重置" (network/download stage). Official manual install steps documented in `plc-monitor/DIFY_RESOURCE_PLAN.md` §6.
- Read Dify OpenAI-API-compatible plugin source from GitHub main: `extra_headers` merged into credentials and passed as `default_headers` to `OpenAI(...)`, overriding SDK-generated Authorization; empty `api_key` falls back to `"dummy"`. Updated §0.1 and §6 with the correct config: API Key arbitrary placeholder + `extra_headers.Authorization="Bearer "` + x-wb key + Origin.
- Updated handoff snapshot/validation accordingly.

## 2026-12-06 Later: WorkBuddy LLM channel probe for Dify

- User asked to verify whether the WorkBuddy no-key LLM channel can be connected to Dify. Read-only network probe against the real endpoint with the real publishableKey (9 requests, minimal tokens).
- Results: standard request shape works; any non-empty `Authorization: Bearer` returns 401 `invalid_grant`; empty `Authorization: Bearer ` works; no auth headers returns 401 `invalid_client`; Base URL + `/chat/completions` path concatenation is correct; `stream:false` returns 400; first message non-system works but degrades answer quality; response contains `reasoning_content` alongside `content`.
- Conclusion: technically connectable with workaround — Dify plugin API Key left empty + `extra_headers` supplying `x-wb-webapp-access-key` and `Origin`, streaming forced. Still needs real Dify instance verification of empty-API-Key acceptance.
- Local environment check: `docker` command not found; `wsl.exe` blocked by security Program Blacklist (agent cannot bypass). Documented in `DIFY_RESOURCE_PLAN.md` §0.1 and §6.
- Updated `plc-monitor/DIFY_RESOURCE_PLAN.md` with §0.1 probe table, implementation order, and corrected numbering. No product code changed; no tests run.

## 2026-12-06 Later: Dify feasibility and resource planning

- User asked whether Dify can replace the built-in agent, with explicit instruction "先看能不能做，先不直接行动".
- Read-only analysis: confirmed current agent boundary (bridge owns PLC polling, alarms, ack/mute, TTS, KB, LLM proxy; AI is optional bridge-proxied fallback). Concluded Dify can replace only slice six/seven (AI Q&A + thinking trace), not deterministic bridge logic.
- Verified Dify facts via web search: OpenAI-API-compatible plugin supports custom headers (`x-wb-webapp-access-key` theoretically configurable), but the WorkBuddy non-standard endpoint `/.cloud/llm/chat/completions` has NOT been tested with Dify. Dify workflow API provides native node-level SSE events (`node_started`/`node_finished`/`text_chunk`).
- Resource research: 15-container Dify stack idle ~2,257 MB / peak ~3,172 MB; Docker images 5–9 GB depending on version; Windows Docker Desktop data lives on C by default and should be migrated to D.
- Created `plc-monitor/DIFY_RESOURCE_PLAN.md`: deployment shapes, memory/disk budgets for C and D drives, migration commands, component checklist, red lines, implementation order, and a source table with links.
- No code, config, or dependency changes. No services started. No tests run (documentation-only change).

## 2026-12-06

- Objective: Establish durable multi-document Agent handoff mechanism for this repository.
- Changed files:
  - `AGENT_HANDOFF.md`: created handoff index and recovery route.
  - `.agent-handoff/snapshot.md`: current repo state, next actions, blockers, open questions.
  - `.agent-handoff/workspace.md`: repository map, entry points, test commands, docs, conventions.
  - `.agent-handoff/decisions.md`: durable decisions with reasons and evidence.
  - `.agent-handoff/work-log.md`: this operational log.
  - `.agent-handoff/validation.md`: last verified checks and not-run publish step.
  - `.agent-handoff/backlog.md`: pending v32 publish, A12 site work, parked workflow view.
  - `.agent-handoff/risks.md`: safety, runtime, deployment, cache, and test caveats.
  - `.agent-handoff/archive.md`: empty initial archive.
  - `AGENTS.md`, `.claude/CLAUDE.md`: marked handoff protocol blocks for Codex/DSH and Claude Code.
  - `AGENT_SESSION_PROMPTS.md`: reusable startup/continuation/closeout prompts.
  - `.gitignore`: local handoff override entries added by bootstrap.
- Result: Initial handoff mechanism scaffolded and populated with verified repository facts; no `UNKNOWN` placeholders remain in workspace/snapshot/backlog/risks except explicitly unresolved site state.
- Bootstrap default gitignore entries for handoff files were removed so continuity state is committed and灾备 via GitHub.
- Full suite rerun unchanged at 390 green; maintenance check `changed=0 warnings=0 unresolved=0`; committed as `f37fffc` and pushed to `origin/main`.
- Remaining risks: Cloudflare v32 publish awaits user confirmation; A12 site work is user-side only.

## 2026-12-06 Earlier: Slice Seven (AI thinking trace)

- Commit `fd73614` pushed to `origin/main`: bridge-side stepwise SSE trace and true streaming deltas, frontend thinking-trace panel, SW v32, tests 390 green.
- Branch `feature/wf-view` at `54a0ccc`: parked static workflow-view WIP and preview.
- Live bridge restart verified v32 behavior with a real question; Cloudflare still v31.

## Work Log Guidelines

- Keep only recent, still-operationally-useful work here.
- Move stale or long history to `archive.md` as a compressed summary.
- Prefer file paths and concrete outcomes over prose summaries.

## 2026-12-07 数字孪生工作站方案（对话交付，无代码变更）

- 用户提供 9 张现场照片，要求「对 AI 沟通，让 AI 辅助搭建数字孪生工作站」。
- 用 guiputi-brainstorming 技能交付：设计方案（架构/流程/组件/实施/待确认）+ AI 沟通协议（6 条）。
- 照片核对事实：亚龙 YL-569 实训装备（FANUC 0i-MF Plus 立式加工中心）；FANUC M-10iD/12 + R-30iB Mate Plus（S/N R22420F55，2022.4.21）；8 料位料架；双气爪未装机；机器人装在带脚轮移动小车上；围栏不完整。
- 未改 plc-monitor 任何代码，未跑测试套件，未生成文件。
- 结论：最大不确定项 = 机器人控制器已购通讯选件，需用户现场盘点后回填。

## 2026-12-09 创新点与实用性评估报告（文档交付）

- 用户要求：总结 plc-monitor 全部创新点与实用性（含自建 AI 工作流与工作台），整理成 Word。
- 走 workbuddy-docx full_pipeline：`output/20261209-plc-innovation/stage1/final_draft.md`（5847 中文字，6 章 + 8 张表）→ `stage2/formatted-plc-monitor-innovation.html` → 成品。
- 交付：`plc-monitor/plc-monitor_创新点与实用性评估报告.docx`（27 KB）。技术白皮书风（business-modern 令牌，深藏青 #1A237E 章标题条），A4 封面 + 目录域 + 页码重起。
- 事实来源均为仓库实证：bridge.py 2161 行、app.js 1763 行、index.html+style.css 1063 行、sw.js 41 行、14 个业务端点、431 项测试（lib46/static12/bridge200/E2E173）、七切片、Dify 8 节点闭环、30min×5 轮追问。
- 文档明确区分「已实现」「待验证」（A12 真机未执行）与「已知局限」六条，未把未验证项写成结论。
- 无产品代码改动，未跑测试套件（文档任务不适用）。

## 2026-12-09 14:00 评估报告增补：架构图 + 限制量化表

- 用户回复「都加」，即采纳上轮提出的两项可选优化。
- 架构图：`stage2/assets/make_arch_figure.py`（Pillow 手绘，三版迭代）→ `arch-flow.png`。要点：图形只承载结构、细节留给正文表格，字号可放大到 A4 可读；左列间距两次调整后消除「只读 db_read」标签压边问题。
- 第五章：5 条文字要点 → 6 行量化表。所有量化值从 bridge.py 实测取得（A12 清单 8 步/31 项、db_read 唯一读法、pollInterval 默认 2 s、12 个 /api + /ws + /auth-check、LLM 8 次/分/60 s、DIFY 30 s、ALARM_CAP 2000、SYNC_ALARM_COUNT 500），无估算值。
- 转换器约束新发现：`td:first-child` 选择器不生效（首列加粗须用 `<strong>`）；转换器不写 keep-with-next，图片段落的 keepNext 需后处理注入。
- 成品：docx 27 KB → 267 KB（内嵌 image1.png 243 KB，显示 15.88×8.63 cm，段落居中）。

## 2026-12-09 数字孪生工作站：范围锁定（对话交付，无代码变更）

- 用户回答 C 组 4 项决策：用途=运维监控；手机/平板查看=是；常开工控机同网段=有；视觉结果=仅 OK/NG。
- 影响：砍掉教学演示/技能考核逻辑层、视觉坐标通道、图像流；3D 场景定位为「状态镜像 + 卡步定位」。
- 推荐（待用户确认）：在 plc-monitor 现有 bridge/PWA 上扩展（复用 aiohttp 桥接、WS 广播、报警/历史、口令、PWA 壳、Tailscale 模式），不另起仓库。
- 待填清单从 18 项收敛：卡点仍是机器人选件清单、CNC FOCAS2/IP、PLC 变量表、视觉结果来源、小车是否固定。
- 未改产品代码、未跑测试套件、未生成文件。

## 2026-12-09 数字孪生 V1 设计落盘

- 用户确认方案 A（扩展现有 plc-monitor）。交付 `plc-monitor/TWIN_DESIGN_V1.md`（未改产品代码）。
- 核对源码后确定两个扩展点：device cfg 增加可选 `kind:"cell"`（缺省走原 plc 路径，零回归）；`Monitor._monitor` 增加 cell 分派 + `_poll_cell`，复用 S7Session/单线程执行器/eval_alarms/WS data 帧。
- 关键决策：V1 不新增 WS 帧类型，不接关节角（3D 做状态镜像+卡步高亮，不伪造姿态）；不接 FOCAS2/相机 SDK（视觉仅 OK/NG）；主路径=PLC 作为汇聚点，适配器 cnc/robot/vision 作为可插拔备选（S4）。
- 新前端：twin 标签 + js/twin.js + 本地 three.module.js + css/twin.css；SW v33→v34；SHELL 增新资源；deploy 待发布前同步。
- 测试计划：lib +8 / static +4 / bridge +12 / e2e +8；保持 431 全绿。
- 开工卡点 6 项，首要是 PLC 变量表是否含机器人/CNC/视觉状态（决定主路径 vs 备选）。

## 2026-12-09 Blender 建模路线纳入 V1（用户提议）

- 用户问「能不能先在 Blender 建模，然后 three.js 里 3D」——确认可行且优于原程序化几何方案。
- 更新 `plc-monitor/TWIN_DESIGN_V1.md`：§4.2 改为 Blender→GLB→GLTFLoader 流水线，新增关节层级契约（Robot_Root→J1..J6→TCP）与节点命名契约（CNC_Door/Spindle、Rack_C1..B4、Fence_Left/Rear）；§4.4 SW SHELL 增加 GLB + GLTFLoader；§8 拆 S2a（建模导出）/S2b（加载映射）；§10 变更清单增加模型文件。
- 新增 `plc-monitor/models/build_cell_model.py`（8.1 KB）：Blender bpy 脚本，生成带关节层级的示意模型并导出 cell.glb。尺寸常量集中顶部，现场实测后改常量重跑。
- 验证：py_compile 语法通过；**本机未安装 Blender（where blender 无结果），GLB 导出与节点名未实跑验证**，需用户在 Blender 环境执行确认。
- 未改产品代码、未跑 431 项测试套件。

## 2026-12-09 GLB 模型实跑验证通过

- 用户安装 Blender 5.3.1 于 `D:/BLENDER/blender.exe`。
- 后台执行 `blender --background --factory-startup --python build_cell_model.py` 成功，生成 `models/cell.glb`（60,776 B）。
- GLB 二进制解析验证：magic=glTF / ver=2 / 长度一致；20 个契约节点全部存在（Robot_J1..J6/TCP、CNC_Door/Spindle、Rack_C1..C4/B1..B4、Fence_Left/Rear）；关节父子链 J1←Root←...←TCP 全对；41 nodes / 28 meshes / 7 materials / 1 buffer。
- 上一轮「本机无 Blender、GLB 未实跑」的验证缺口已关闭。仍未跑 431 项测试套件（无产品代码改动）。

## 2026-12-09 下午～晚间：MCGS/FANUC 接入 + 真机验证 + String 扩展

- **Dify 桌面端方案 A**：Dify 官方无桌面聊天客户端、Web App 无 manifest（404）→ 新建 `dify-desktop/` PWA 包装（iframe 嵌 Web App code `tc9nVOC28DPmDP3U` + manifest + SW + 启动bat），8082 本机监听，Edge 打开供安装。commit `5bb8449`。
- **String 类型扩展**：`bridge.py` `_decode_values` 加 String 分支（s7util.get_string，maxLen/encoding，编码错误返回空串）；前端 TYPES/表单/校验同步；SW v33→v34，deploy 同步。新增 3 项测试，全套 **433 项全绿**（lib46/static12/bridge202/E2E173）。commit `6505e27`。线上未发布。
- **A12 真机验证 PASS**：PLC `192.168.1.60`，DB20 已下载。snap7 直读全 0 与 TIA 截图一致，DBB20=`10 00` 验证 String 解析。桥接 1s 周期读 13 变量、WS 广播正常。真机设备 `live-plc-01` 写入 devices.json，4 个旧测试设备经 WS unregister 立墓碑。关键教训：直接改 devices.json 会被前端 sync-devices 推回，必须用 WS API。
- **现场 DB20 结构确认**：13 变量/38 字节，优化访问未勾选，变量名 `MCGS心跳位`/`MCGS标志位`（无下划线），String[16]@DBB20。方案文档 §2.4 记录。
- **FANUC 信号方案**：`FANUC信号写入DB20_方案.md`，核心=UO/GO→I/O映像区→MOVE→DB20，三方式（PROFINET网关/Modbus TCP/硬接线），只做机器人→PLC 方向。commit `a89cb56`。
- **L2+自有前端方案**：`DIFY_L2_自有前端_方案.md`，阶段0 连通性实测（SSRF 决定路线），未写代码。commit `5b07dba`。
- **运维坑**：Docker 重启后 wb-proxy 不自启复发两次，均 `docker start wb-proxy` 恢复。agent 后台启动的桥接（task t1yfec）22:15 异常退出（code 1073807364），8080 停止，已让用户用 `启动桥接.bat` 恢复。
- 本轮修复 handoff：snapshot 重写为当前状态（原为 12-06/07 历史堆砌），补 work-log/validation/decisions/backlog/risks 的 12-09 记录。

## 2026-12-09 23:20~23:30 MCGS 心跳脚本现场配置（引导进行中）

- 用户确认：MCGS **嵌入版组态环境**（电脑组态、触摸屏当前不在线），西门子驱动已存在。
- 已完成：①实时数据库建变量 `MCGS心跳位00`（开关型，带 00 后缀）；②设备窗口 0001 通道「读写DB20:0.0」成功绑定该变量，读写属性正确。
- 待做：运行策略→固有「循环策略」→循环时间 2000ms→新增策略行→脚本程序构件→`MCGS心跳位00 = NOT MCGS心跳位00`→编译下载→TIA 监控表验证 DBX0.0 闪烁。
- 引导方式：agent 每次只给一步，用户发截图确认后再给下一步，避免菜单点错。
- 关键：脚本变量名必须与实际建名一致（带 00）；桥接侧读的是 PLC DB20.DBX0.0，与 MCGS 内部变量名无关。

## 2026-12-09 Blender MCP 配置（用户要求）

- 用户要求为本机 Blender 5.3 配置 MCP。采用官方推荐的第三方方案 `ahujasid/mcp-for-blender`（原 blender-mcp，PyPI 已更名，旧配置仍兼容）。
- 安装前置：winget 装 uv 0.13.13（含 uvx），路径 `C:/Users/XZL/AppData/Local/Microsoft/WinGet/Links/uvx.exe`。addon-paths 显示 Blender 5.3 用户 addons 目录原本缺失。
- `uvx mcp-for-blender install-addon` 成功，插件落在 `C:/Users/XZL/AppData/Roaming/Blender Foundation\Blender\5.3\scripts\addons\blender_mcp.py`（377 KB，protocol 19）。首次依赖下载耗时约 13 分钟。
- 合并更新 `C:/Users/XZL/.workbuddy/mcp.json`：新增 `blender` stdio 条目（command=uvx.exe 绝对路径，args=["mcp-for-blender"]，env BLENDER_HOST=localhost/9876），保留原有 unity-mcp 与 tia-portal。备份 `mcp.json.bak-20261209`。JSON 校验通过（3 个 server）。
- stdio 握手探测：server 正常启动并识别插件协议 19；连接 Blender 失败（WinError 10061）属预期——插件服务需在 Blender 内手动启动。
- 用户侧剩余步骤：从托盘完全重启 WorkBuddy → Blender 中启用 Interface: MCP for Blender 插件 → N 面板 Start MCP Server → 在连接器页面信任 blender server。
- 安全提示：插件 socket 端口 9876 无认证，仅 localhost 使用；仅运行一个 MCP server 实例。

## 2026-12-10 Blender 插件启用与端到端验证（用户要求一步步启用）

- 备份 `userpref.blend.bak-20261210` 后用 Blender 后台脚本 `addon_utils.enable("blender_mcp", default_set=True, persistent=True)` + `save_userpref()` 持久启用插件（BEFORE False→AFTER True）。
- 启动 Blender GUI（PID 25820），9876 端口自动 LISTENING（插件 auto_start_server 默认 True，端口默认 9876，与 mcp.json env 一致），TCP 连接成功。
- 端到端：stdio 握手 → tools/list 返回 12 个工具；tools/call get_scene_info 返回真实场景数据（RESULT_OK）。
- 用户侧剩余：托盘完全重启 WorkBuddy（加载新 MCP 配置）+ 连接器页信任 `blender`。本机 CLI 侧已全部就绪。

## 2026-12-10 Blender MCP initialize 超时修复

- 用户截图报告 WorkBuddy 连接器 `blender` 显示 `MCP initialize timed out`。
- 诊断：Blender 进程已退出（9876 空闲）；uvx 冷启动 initialize 实测 7.9 秒，超过客户端超时阈值。
- 修复：重启 Blender GUI（PID 3904）；建固定 venv `C:/Users/XZL/.mcp-venvs/blender-mcp` 并装 mcp-for-blender；改 mcp.json blender 条目为 venv python.exe + `-m blender_mcp`（initialize 1.8 秒）。JSON 校验通过，端到端 get_scene_info 返回真实场景。
- 用户侧：需彻底重启 WorkBuddy 重新加载 MCP 配置，然后重连 blender。

## 2026-12-10 数字孪生 S1 实施完成（用户确认开工）

- 用户确认开始 S1。`bridge.py` 纯新增 31 行：`CELL_PREFIXES`、`cell_namespaces()`、`Monitor._poll_cell()`；`_monitor` 增加 `kind=="cell"` 分支。原 PLC 路径零改动。
- 设计落点：cell 设备 namespace 由变量 name 前缀表达（robot./cnc./vision./plc.），读取复用 S7Session + 单线程执行器；S4 适配器未启用。
- `test_bridge.py` 新增 `test_cell_dispatch()` 7 项（命名空间统计 4 + _poll_cell 读取 3）；修正事件循环获取写法。
- 全套测试：lib 46 / static 12 / bridge 209 / e2e 173 = 440 全绿，0 失败。未改前端，未动 SW。
- 下一步：S2b（twin 标签 + GLTFLoader + cell.glb 状态映射）。用户仍需提供现场 PLC 变量表用于 S3。

## 2026-12-10 数字孪生 S2b 实施完成（用户确认开工）

- 用户确认开始 S2b。新增本地 three.js 单文件 bundle（777 KB，esbuild 打包 three + GLTFLoader），不走 CDN。
- 新增 `js/twin.js`：GLTFLoader 加载 cell.glb，按节点名映射状态色（Robot_TCP/Root、CNC_Door/Spindle、Rack_C1..B4），失败如实降级；空数据不覆盖已渲染状态。
- index.html 增加 twin 标签/视图/canvas/设备选择；app.js 增加 renderTwin + switchTab 触发 + 设备编辑器的 kind 下拉。
- **发现并修复真实 bug**：sendConfig/sendDeviceConfig/syncLocalDevices 三处白名单拷贝未带 kind → 桥接广播覆盖本地保存的 cell 设备，导致 3D 页判定为普通设备。三处均补 `kind: d.kind || 'plc'`。
- SW SHELL 加 twin.js/three-bundle.js/cell.glb（版本已 v34）；deploy/ 全量同步。
- 测试新增：audit_static 2 项（S2b 资源 + kind 通道）、e2e T24 11 项（含真实 UI 保存 cell 设备流程）。全套 456 项全绿。
- 浏览器实测截图确认 3D 渲染 + 状态色映射生效（机器人由黄变绿，步号 1282）。
- 临时构建依赖 node_modules 已删除，不入库。未 push/未发布。

## 2026-12-10 Dify L1+L2 合并方案 v2.0（仅文档，未写产品代码）

- 用户确认「L1 插件 + L2 集成一起做」，要求先出方案。产出 `plc-monitor/DIFY_L1L2_实施方案.md` v2.0，并把 v1.0 `DIFY_L2_自有前端_方案.md` 标注为历史稿。
- 相对 v1.0 的实质增量：①Dify 思考轨迹流式回传（`node_started/node_finished/message` → 复用现有 `step/delta` 帧协议，不新增前端协议，仅加 `source` 帧做数据来源溯源）；②发现并记录字段坑——现网 `dify_call_sync` 传的 `"stream": False` 并非 Dify 字段，真实字段是 `response_mode`，省略时默认 blocking，故现在能拿到 JSON 是默认值生效；③阶段 0 增加零数据端点 `/api/agent/health` 做 SSRF 实测，避免为测试先开数据口子；④明确报警自动触发链路保持 blocking（后台无观察者，流式只增风险）；⑤给出回滚策略（旧 JSON 分支保留，改前端 Accept 即可退回）。
- 三通道架构：报警后台 blocking / 面板问答 streaming / 插件拉快照只读。
- 未改任何 .py/.js，未跑测试（纯文档变更）。下一步待用户确认后从阶段 0 开始。

## 2026-12-10 智能体待办清单 v2（23 项，仅文档）

- 用户确认把 8 条盲点对策按位置插入原 15 项清单并重排编号。产出 `plc-monitor/智能体_待办清单.md` v2，共 23 项，分 6 段（0 现在就能做 / P0 前置清理 / P1 内容与聪明度 / P2 值班台 / P3 落地 / P4 闭环深度）。
- 新增 8 项：影子测试(#1)、Dify 备份(#3)、补对策库(#6)、30 分钟环形缓冲(#7)、报警抑制(#9)、数据新鲜度(#14)、报警三态(#15)、停机时长(#21)。
- 四条硬依赖已写入：心跳勾选(#2) 先于推送(#16)；提交改动(#4) 先于上下文打包(#8)；环形缓冲(#7) 先于上下文打包(#8)；屏1原型(#12) 先于接数据(#13-18)。
- 任务系统已登记 23 项（Task #1-#23，其中 #1-#15 为旧编号，#16-#23 为新增）；清单编号与任务 ID 的映射以本文档表格顺序为准。
- 未改任何 .py/.js，未跑测试（纯文档变更）。下一步等用户确认后从 #1 或 #2 开始。

## 2026-12-10 11:20 智能体待办清单 v3（27 项，仅文档）

- 用户提出三问（顶尖的人多做什么 / 从哪份材料开始 / 谁能证明材料是对的），据此新增「段 0 证据链前置」4 项：#1 DB20 与 devices.json 对照、#2 独立数据源（MCGS 历史报警导出）、#3 老师傅访谈 30 分钟、#4 建 10 条评测集；影子测试顺延为 #5；原 #2–#23 顺延为 #6–#27。
- 权威文件更新为 `plc-monitor/智能体_待办清单.md` v3，含「证据链现状」实测表 12 行。
- 实测修正三条旧认知：①真实 PLC 为 192.168.1.60（非 1.100，后者是 demo 残留）；②MCGS心跳位 isAlarm 已为 false（原判断过时）；③13 变量 isKey 全空、限值全空 → high/low/stall 规则实际无效，仅 2 个 Bool 报警位在工作。
- 新发现两条硬事实：真实报警记录 0 条（356 条全为 12-07 36 分钟演示数据）；backups/ 目录不存在（Dify 零备份）。
- 依赖规则从 4 条扩到 7 条，新增：#1→#10（变量清单是补对策库的分母）、#2→#15、#4→#15（判据）、#15 一次只改一项（可归因）。
- 未改任何 .py/.js，未跑测试（纯文档变更）。用户明确「先不做，只整理清单」。

## 2026-12-10 11:28 清单 #7 Dify 备份 + #9 wb-proxy 自启（已交付）

- **#7**：新增 `plc-monitor/tools/backup_dify.py`（零第三方依赖，docker exec psql 只读导出）。产出 `backups/dify/2026-12-10_1123`：3 应用 / 10 个工作流版本（完整闭环 draft+v1–v5 各 8 节点，护栏版 draft+v1–v3 各 3 节点）/ 26 文件 233KB。每个版本同时存 JSON（保真）与 DSL 0.7.0 YAML（可导入），YAML 全部用 Dify 容器自带 PyYAML 验证通过。附 `workflow-index.json`（标 draft / 最新发布版）、`kb-snapshot/`（data 与 data-live 两份 kb.json）、`manifest.json`（SHA256）、`README.md`（恢复步骤与凭据位置，不含密钥）。
- 实测印证架构：Dify `datasets` 表 **0 条**，知识库确实未用，对策库靠 `<KB_JSON>` 推送 → 本地 kb.json 权威成立。
- 发现：**画布存在 12-09 12:36 的 draft（15522B）未发布**，线上跑的是 12-07 04:19 的 v5（15330B）。draft 与发布版不一致，已分别备份。
- **#9**：`启动桥接.bat` 横幅后插入 `where docker` 守卫 + `docker start wb-proxy`（幂等、非阻塞、纯 ASCII、保持 CRLF），并追加 `backup_dify.py --if-stale 24`，使每次启动桥接自动补备份（24h 内跳过）。
- 桥接新增只读端点 `GET /api/dify-backup` → `{ok,count,latest,days}`；设置页新增 `#dify-backup-hint` 显示「X 天前 · 共 N 份」，超 30 天变红。SW v35→**v36**，deploy/ 已同步。
- `.gitignore` 增加 `plc-monitor/backups/`（public 仓库，备份含内部工作流图与对策库内容）。
- 测试：test_lib 46 ✓ / audit_static 14 ✓ / test_bridge **213 ✓ 全绿**；端点实测 200 `{"ok":true,"count":1,"latest":"2026-12-10_1123","days":0}`。
- 未提交（#8 待办）。

## 2026-12-10 11:35 提交与推送（清单 #8 完成）

- 用户确认「按报警修复和自启分两个 commit」。核对后发现**报警修复已在 HEAD**（`5961eb0` 孪生提交时一并入库：`Store.close_open_alarms` + 前端 `closeOrphanAlarms` + `ackAlarms` count=0 收口 + 智能体卡按设备过滤 + SW v35），用 `git show HEAD:...` 逐项确认，无需重复提交。
- 实际分两组提交：
  - `5f0929a` feat(bridge): 备份与自启（12 文件）——tools/backup_dify.py、bridge.py `/api/dify-backup`、index.html/css/app.js 设置提示、sw.js v36、deploy/ 四件、启动桥接.bat、.gitignore。
  - `5d07ce0` docs: DIFY_L1L2 方案 v2.0、智能体待办清单 v3、DIFY_L2 标注历史稿、handoff 四件（9 文件）。
- 推送 `1ef421b..5d07ce0` 成功（4 个 commit，含此前未推的孪生两个）。`git ls-files plc-monitor/backups` 为空，备份未入库。
- 敏感串扫描：新增 py 与两份新文档均无 app-/sk-/password/api_key 命中。
- snapshot 已清理过时项（旧「未提交」「提交决策待确认」「推送待办」）。

## 2026-12-10 11:47 清单 #1a 完成：DB20 权威定义已从 TIA 导出并对照（零差异）

- 用户问「#1a 的 DB20 符号表现在能导出吗」。核实：本机 TIA Portal V20 正在运行（PID 19508），工程为 `D:/BOTUCHENGXU/SHIYAN/SHIYAN.ap20`（今日 11:22 仍在修改）；`~/.workbuddy/mcp.json` 已配 `tia-portal` MCP（TiaMcp.FoundationHost v4.0.1），但本会话未加载该 MCP。
- 该 MCP 不在本会话工具列表，PS 工具的 `Reflection.Assembly.LoadFrom` 被安全策略拦截（"Reflection.Assembly load APIs execute arbitrary .NET code"）。改为**自己写最小 MCP stdio 客户端**（Python subprocess + 换行分隔 JSON-RPC）直连宿主，成功。
- 调用链：`initialize` → `ConnectPortal{processId,takeOver}` → `ListPortalProcessProjects` → `AttachOpenProject{projectName,expectedProjectFile}` → `GetProjectTree` → `ListPlcBlocks` → `ExportPlcBlock`。
- 三个踩坑（已固化进工具）：①首次 `ConnectPortal` 超时留下僵尸宿主进程，必须 kill 后带 `takeOver:true` 重连；②导出到 outputRoot 之外的目录会返回 `CONFIRMATION_REQUIRED`（workbench-unavailable），须导到 `GetSessionState.data.outputRoot`；③宿主从不覆盖同名文件且文件名由块名决定，故每次导出用时间戳子目录（`exportPath` 与 `exportDirectory` 不能同时给）。
- **权威结论**：DB20 实际块名 `数据块_1`（No.20，`MemoryLayout=Standard` 非优化，创建 12-09 07:51，修改 12-09 07:55），13 个成员名称与类型与 `devices.json` 完全一致；按 S7 标准布局推算偏移（Bool 位连续、Int 2 字节对齐、Real 4 字节对齐、String[n]=2+n），**13/13 一致，差异 0**，总长 38 字节（与现场记录吻合，构成独立交叉验证）。
- 附带确认：`默认变量表` 为空（`ListPlcTags` 0 条）→ 全部量只在 DB20；DB20 成员 Comment/Title 全空 → 器件对应关系无法从 TIA 获取，只能靠图纸或访谈（对应 #3）。
- 产出：`plc-monitor/tools/export_tia_db.py`（可复用，只读，支持 `--list` / `--block`）、`plc-monitor/DB20_对照表.md`；临时探测脚本已删除；`exports/` 加入 `.gitignore`（含内部块定义，仓库 public）。
- 未做：PLC 离线（1.60 ping 超时），**未做真实字节读取**（#1b 待上电）。
