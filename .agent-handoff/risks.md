# Risks, Blockers, And Unknowns

## Current Blockers

- 桥接 8080 当前**运行中**（PID 28296，2026-12-10 13:20 重启加载 #13 代码；由 agent 后台任务启动，会话结束可能退出，长期运行需用户双击 `启动桥接.bat`）。PLC 192.168.1.60 仍离线。
- Cloudflare v37 发布待用户确认（用户确认制，非技术 blocker；线上仍是 v31）。

## Current Risks

- **#13 合并会降低报警记录粒度**：同一报警键 60 秒内「恢复→再触发」只留一条记录（`repeatCount` 累加），审计时看到的是「反复 N 次」而非 N 条独立记录。若现场需要逐次留痕（如用于考核或事故复盘），应把 `MERGE_WINDOW_MS` 调小或设为 0。**这是刻意的取舍，不是缺陷**。
- **#13 抑制依赖配置正确性**：`suppressedBy` 指向的变量名写错（或改名后未同步）会导致「应该被抑制的报警照常刷屏」；反向写错（把独立故障配成抑制）会隐藏真实问题。改完配置后应在设备编辑器里核对一遍变量名。快照/backup 导入会保留这两个字段。
- **wb-proxy 不自启**：每次 Docker Desktop 重启后容器 Exited(255)，Dify 模型调用报 `Failed to resolve 'wb-proxy'`（12-09 复发两次）。修复：`docker start wb-proxy`。
- **前端 sync-devices 覆盖**：直接写 `bridge/data/devices.json` 会被在线前端的 IndexedDB 旧设备推回覆盖。设备变更必须走 WS API（unregister 立墓碑 + config）。
- **桥接启动方式**：agent 后台任务启动的桥接在会话结束时可能被 Windows 终止；生产运行必须用 `启动桥接.bat`（用户双击）。
- **现场 DB20 全 0**：真机验证读到全 0 属正常（MCGS 心跳脚本与机器人信号未接入），不可误判为通信故障。判定依据：snap7 直读成功 + WS 广播正常 = 链路通。
- **MCGS 变量名带后缀**：现场建的变量是 `MCGS心跳位00`（不是方案文档的 `MCGS心跳位`），脚本必须写实际名，否则翻转不生效且 MCGS 不一定报错。桥接读 PLC DB20.DBX0.0 与此名无关。
- **FANUC 通信方式未定**：PROFINET 网关 / Modbus TCP / 硬接线三选一未确认；机器人 UO/GO 的实际 I/O 地址 UNKNOWN，需现场提供才能写 MOVE 程序段。
- **Dify 凭据**：管理员密码已由用户找到但未落盘（正确做法）；部署文档写"见 memory"实际为空——后续勿在文档里写不存在的凭据位置。
- L2 阶段 0 未实测：Dify 插件能否 HTTP 到宿主机桥接 UNKNOWN（SSRF 风险决定架构路线 1/2）。

- On PLC with PUT/GET enabled, any LAN snap7 client can write; network isolation is required. Never add PLC write features to the app.
- Bridge must be restarted after `bridge.py` changes; static files are live but Python code is not hot-reloaded.
- Cloudflare Pages is static-only: AI Q&A, TTS settings, KB edits, and ack/mute require a reachable bridge (LAN or Tailscale). Using `plc-monitor.pages.dev` without bridge address will leave these features unavailable.
- IndexedDB data is local to each device; clearing browser data or PWA removal can lose alarms/settings. Regular JSON export is the user's backup mechanism.
- AI quota is shared with the user's WorkBuddy personal workspace; failures degrade honestly and must not be replaced with fabricated answers.
- Service worker cache issues previously caused stale JS and non-functional buttons; keep network-first strategy and SW version bumps.
- Test-side SSE decoding must aggregate bytes before UTF-8 decode; per-chunk decode can corrupt multibyte Chinese words in assertions.

## Unknowns / Confirmations Needed

- **证据链缺失（2026-12-10 11:16 核实，当前最高优先级风险）**：所有可用数据均为二手或演示数据——①真实报警记录 **0 条**（356 条全为 12-07 12:48–13:24 的 demo-1/preview-dev 数据）；②`bridge/data/devices.json` 的 13 变量定义**未经 TIA 符号表核对**，且库内无任何 PLC 原始工程/电气图纸；③13 变量 **isKey 全 false、limitHigh/limitLow/stallMinutes 全空** → high/low/stall 三类规则实际无效，仅 FANUC_故障/FANUC_急停 两个 Bool 在工作；④`backups/` 不存在，Dify 工作流与知识库**零备份**；⑤PLC 192.168.1.60 **当前离线**，无法读真实字节。**影响**：补齐前，任何「AI 变聪明了」的判断都不可证。解法见清单段 0（#1–#4）。**独立证人只能在测量侧**（PLC 字节 / MCGS 历史 / 物理停机 / 老师傅或第三方工程师）；AI 与用户同属生成侧，不可互相作证。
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

## 2026-12-10 12:36

- **Remaining AI quota is not observable from this project** (verified, not assumed): `OPTIONS /.cloud/llm/chat/completions` → 204 and `GET` → 401 carry no `X-RateLimit-*`, `quota`, or `usage` headers, and `llm_call_sync` reads only the response body. The new `llm-usage.json` counter answers 「本机用了多少次」 only. Do not tell the user a remaining-call number.
- **The counter under-counts after a bridge restart**: it persists to disk, so totals survive restarts, but any calls made before 2026-12-10 12:34 (and any made while the bridge was down) are not counted. Treat the number as "since the counter existed", not lifetime.
- **Rate-limited requests are intentionally not counted**: 429 responses and disabled-config refusals never reach the model, so `ok+fail` is a lower bound on HTTP hits but an accurate count of model calls.

## 2026-12-10 12:30

- **E10 no longer scores 0 — context packing fixed the root cause (2026-12-10)**: `build_llm_context` now writes 「在监控设备 N 台；当前进行中报警 M 条」 unconditionally and states missing data explicitly, so E10 reached 2/2. Keep the judge as-is; do not loosen it to make numbers look better.
- **Trend section is unverified against a live PLC**: with the PLC offline every device reports 「无采样数据」, so the trend lines (`0.783 → 0.82`, 「来回波动」) have only been proven on simulated samples. After power-up, check `GET /api/history/live-plc-01` shows growing `points` and that X/Y/Z values match real machining before trusting AI trend statements.
- **`LLM_ALARM_FACTS_MAX=600` truncation is untested against real Dify**: the question is cut by characters, so a truncation could land mid-value. If real Dify answers look confused after an alarm with 13 sampled variables, raise the cap or drop the snapshot before the trend.
- **E10 partial credit can mislead**: an answer with the right device count but a wrong alarm count still scores 1 by design. Human review must override; the record file prints the actual snapshot beside the answer for this reason.
- **E10 numeric matching is substring-based**: 「1 台」 also matches inside 「11 台」. Irrelevant at the current 1-device scale, but revisit if the plant ever monitors double-digit devices.
- **`eval/runs/` is tracked**: run records contain real AI answers and device names. If the repo must stay free of operational content, add `plc-monitor/eval/runs/` to `.gitignore` — decision pending.

## 2026-12-10 11:55

- **Trend buffer is empty until the PLC is online**: `HistoryStore` only records successful samples, so `/api/history/live-plc-01` returns `points: 0` while 192.168.1.60 is unreachable. Do not interpret an empty trend as "the feature is broken". Also: trends are **memory-only and lost on restart** — after a bridge restart the first 10-minute window needs 10 minutes of samples before it is meaningful.
- **Trend window is bounded by maxlen, not by wall clock**: numeric buffers hold 1800 points ≈ 60 minutes at the default 2 s interval. If a device's `pollInterval` is raised (e.g. 10 s), 1800 points covers 5 hours and a "10 minute" window still works; if it is lowered to 1 s, coverage drops to 30 minutes. `HISTORY_MAX_MINUTES = 60` is a request clamp, not a guarantee that 60 minutes of data exists.
- **Bool buffers keep only 300 change points**: a fast-toggling bit (heartbeat every 10 s) fills 300 points in ~50 minutes, so a 60-minute query on such a bit silently starts mid-window. Acceptable for the 10-minute default, but do not widen the window for heartbeat-type variables without raising `HISTORY_MAXLEN_BOOL`.
- **KB draft is partially active**: `kb.json` now has 8 items (5 legacy + 05a/06a/08a). The other 30 draft items are still inactive, so an alarm on e.g. `FANUC_就绪` or a coordinate will find no specific advice. Do not report #10 as complete.
- **`limitHigh=0` is configured but unproven**: PLC is offline, so no `high` alarm has ever fired from `FANUC_报警码`. The edge logic is `raw > limit`, which is correct for "code non-zero", but the full alarm→advice path is unverified until the PLC is powered.
- **Axis limits are intentionally blank**: `FANUC_X/Y/Z坐标` travel limits are unknown. Writing guessed numbers would either mask a real over-travel or produce constant false alarms. Source to resolve: machine parameter page or nameplate (on site).
- **MCGS heartbeat cannot auto-alarm today**: the bridge records Bool values but has no "no-toggle timeout" rule, so a dead touchscreen is only detectable by eyeballing the trend. Closing this needs a code change (new rule kind), which is outside #10.
- **KB content publication**: the draft and doc now live under `plc-monitor/` (tracked). They describe in-plant handling procedures. `.gitignore` previously excluded Dify backups partly because they contain KB content, so the user may want these two files ignored too — decision pending.
- **`FANUC_报警码` as a threshold**: using `limitHigh=0` fires once per sustained episode, so a changing code (5→7) does not re-alarm and the stored `value` stays at the first code. Not a bug, but operators must read history to see code changes.

## Risk Guidelines

- Keep risks concrete.
- Mark uncertainty as `UNKNOWN`.
- Include the source needed to resolve each unknown when possible.
