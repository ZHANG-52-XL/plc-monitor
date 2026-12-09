# Current Work Log

## 2026-12-07 11:45: Continuous follow-up mechanism implemented

- User asked when AI starts new conversations; clarified monitoring (7x24 polling) vs conversation (0→1 edge). User chose option B: periodic re-evaluation for persistent alarms. Confirmed params: 30 min interval / max 5 rounds / speak each follow-up.
- Implemented in `bridge.py`:
  - Config: `dify-config.json` gains `followUpEnabled/IntervalMin/Max/Speak` with defaults and range clamps (1..240 min, 0..50 rounds).
  - `Store.set_alarm_advice` gains `round_no` and `adviceHistory` (capped 50 entries).
  - `Monitor._followup_sessions` registry (alarm_id → cid/nextAt/count/deviceId), count = completed rounds incl. first.
  - `_register_followup` on first advice; `_clear_followup` on recovery/limit; `_alarm_is_active`; `rebuild_followups` on restart from adviceHistory last round.
  - `_followup_once` calls `dify_call_sync` with SAME conversation_id, builds duration-aware question, writes back round N, broadcasts `alarm-advice` with `round`, optional TTS; WorkBuddy fallback available but no cid (no multi-turn).
  - `_followup_loop` background task every 20s; started in `on_start`, cancelled in `on_cleanup`. All exceptions swallowed.
  - Recovery path in `_monitor` now clears follow-up sessions.
- Debugged count semantics: registration count=1 (first round), follow-up round=count+1=2; fixed test accordingly.
- 17 new tests in `test_dify_followup`; full suite 422 green. Doc `DIFY_LOCAL_DEPLOY.md` §6 rewritten with config example and lifecycle. Pending commit+push.

## 2026-12-07 05:00: Step2 first half (bridge) complete — commit 30c8ccc

- User chose lazy-connect + split delivery (bridge first, frontend second). Bridge-side changes implemented in `bridge.py`:
  - Config `dify-config.json` (`enabled` default false master switch, url, apiKey) via `resolve_dify_config`; CLI `--dify-config`.
  - `dify_call_sync` (urllib, Bearer apiKey, query/inputs/user/stream=false, optional conversation_id) and `build_alarm_question` (site facts only, no conclusions).
  - `Monitor._alarm_advice`: async task on each new alarm → Dify → WorkBuddy fallback → `Store.set_alarm_advice` (advice/conversationId only, never touches ack/mute) → WS `alarm-advice` broadcast → `TTSAnnouncer.speak_advice` (two-stage TTS).
  - Trigger in `_monitor` only for non-restored alarms when master switch on; `asyncio.create_task` so PLC polling/WS/TTS never blocked.
- Dify KB node swapped from example to real bridge `/api/kb` (urllib in Code node, 2-gram match on real items, example fallback on failure). `tools/build_chatflow_full.py` regenerated DSL, re-imported + published to app `2ffe4d25-...`. Smoke test with bridge down verified fallback path.
- Tests: 15 new bridge tests (`test_dify`) covering config/question/call/writeback/broadcast/TTS/fallback/master-switch. Full suite 405 green (lib46/static12/bridge174/E2E173).
- Security: sanitized Dify admin password + API keys out of all repo files; `.gitignore` excludes tools big downloads/pylibs/credential files. `git add -A` staged only source/docs/DSL.
- COMMIT `30c8ccc` pushed to origin/main. NO Cloudflare publish (user flow: confirm first). Frontend multi-turn = Step2 second half, not started.
- Known unknown recorded in risks.md: Dify Code sandbox (172.21.0.x) → host bridge (172.21.0.1:8080) reachability not verified (bridge not running); BRIDGE_TOKEN empty.

## 2026-12-07 04:38: User accepted 8-node canvas

- User confirmed canvas node count and structure match expectations ("节点数量对，结构也符合预期"). Step 1 formally accepted. Awaiting go-ahead for Step 2 bridge integration. No code changes this turn.

## 2026-12-07 04:45: Full 8-node Chatflow replaces minimum version

- User reviewed 3-node canvas and said "节点数量太少"; chose full closed-loop orchestration + example KB data for now.
- Built `tools/build_chatflow_full.py` → `alarm_chatflow_full.yml` with 8 nodes: Start → Parse(Code) → KB lookup(Code, EXAMPLE data) → IF/ELSE(kb_hit) → LLM(hit)/LLM(miss) → SafetyFilter(Code) → Answer. Imported as new app "现场处置助手-完整闭环" `2ffe4d25-fbe2-4474-b307-55bc42a2b209`, key `<Dify Service API Key，见本地>`. Minimum 3-node app kept for reference.
- Debugged 3 DSL issues: (1) code node `\\n` became real newline → SyntaxError, fixed by removing newline concat; (2) safety filter false-flagged negated dangerous phrases ("严禁短接") → added negation-context exclusion; (3) dual LLM branches converge on safety node → node takes both `answer` and `answer_miss` inputs.
- 4 E2E tests PASS: alarm+kb-hit, dangerous-advice refusal, kb-miss honesty, multi-turn memory. Publish warning about skipped-branch refs is benign (verified).
- Updated `DIFY_LOCAL_DEPLOY.md` (canvas URL, credentials, node map, pitfalls), snapshot, validation. No product code changed; no test suite run.

## 2026-12-07 04:30: Dify Step 1 complete — local deploy + Chatflow verified

- User launched Docker Desktop from desktop session (agent session cannot host it). Engine 29.10.1 verified.
- Downloaded Dify 1.20.0 source via codeload (51 MB; raw + git clone TLS-blocked), extracted to `tools/dify-src/dify-main/`, prepared `docker/.env` (sandbox token, ports 8081/8443).
- `docker compose up -d` initially failed twice: (1) weaviate image on `cr.weaviate.io` unreachable → pulled `semitechnologies/weaviate:1.39.13` from Docker Hub mirror and retagged; (2) mirror `docker.1ms.run` transient blob failure → retry succeeded. All 16 containers healthy ~11.3 GB images.
- Initialized admin via `POST /console/api/setup` (CSRF token from login cookie), installed `openai_api_compatible` 0.0.87 plugin via marketplace API.
- Key obstacle: Dify plugin credential validation re-applies `Authorization: Bearer {api_key}` AFTER `extra_headers`, so non-empty api_key always 401s — the SDK-level `extra_headers` trick from earlier verification does NOT work in Dify's validation path. Solved by building local `wb-proxy` container (standard Bearer in, injects required headers to WorkBuddy endpoint out). Credential validation PASS.
- Built Chatflow via DSL (`tools/build_chatflow_dsl.py` → `alarm_chatflow.yml`): 3 nodes Start→LLM→Answer, two guardrails in System Prompt. Fixed two DSL pitfalls: numeric-only node IDs (hyphen IDs break `{{#id.text#}}`), and `memory.enabled=true` (Chatflow LLM otherwise has no conversation history). Imported, published, created Service API key.
- Three Service API tests passed: alarm advice (~250 chars + fixed safety footer), dangerous-advice refusal, multi-turn follow-up without device name. Created `DIFY_LOCAL_DEPLOY.md` with all config/keys/results. Snapshot/validation updated. No product code changed; no test suite run (deployment + verification only).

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
