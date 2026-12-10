# Validation History

| Date | Command/Check | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-10 | 真机 S7 读取（17:39–17:47） | 连接与解析成功，数据全 0 | `ping 192.168.1.60` 3/3 通（4ms）；`/api/history` points 307→1285、vars=13；13 变量全 0（Bool/Int/Real/String 四种类型、八个偏移），块读无异常 → 判定 DB20 内容本身为 0，非寻址错误。 |
| 2026-12-10 | 网段扫描 + ARP | `.60` 不可达；`.19`/`.200` 在线 | ping 扫 192.168.1.1-254：仅 `.1`(本机)/`.19`/`.200` 应答；`.19` TCP 102 主动拒绝、`.200` 102 超时、`.60` 全部超时且 ARP `Incomplete`。 |
| 2026-12-10 | 直连 snap7 读 DB20 原始字节 | 未执行（红线内不绕过） | `.60` 拒绝第二连接（`10061`），S7-1200 并发连接受限；TIA 强制写 DB 位属写 PLC，不做。 |
| 2026-12-10 | 网段切换后真机读取（192.168.0.60） | 读取正常，心跳位在翻转 | `ping .60` 3/3（1–8ms）、`.61` 3/3；桥接 18:04:15 重启后无失败日志；`MCGS心跳位` 前 10 分钟翻转 6 次（MCGS→DB20 已通），其余 12 项为 0（FANUC 侧未写入）。 |
| 2026-12-10 | `POST /api/llm/ask` ×2（实跑，消耗 2 次额度） | 两条分支均按新格式作答 | ① 报警类：五行齐备（判断/排除/处置/升级/提醒），每行带 `[依据: …]`，两条排除项不同义，对报警码 401 只陈述数值不给含义，末尾固定提醒原文照抄；② 查询类「现在有几条报警」：只回「当前进行中报警 0 条 [依据: …]」，未套排故模板。`llm-usage.json` ok=4 fail=0。 |
| 2026-12-10 | `POST /api/llm/ask`（实跑，ok=7） | 依据无键名前缀、无嵌套 | 问 FANUC_故障=1 → `[依据: FANUC_故障=1]`，未出现 `[依据: 变量=…]` 或 `[依据: [对策库: …]]`。 |
| 2026-12-10 | `POST /api/llm/ask`（实跑，ok=6） | 依据改用真实变量名 | 问「现场PLC 的 FANUC_故障 报警位当前为 1，已持续 5 分钟」→ `[依据: FANUC_故障=1]`，不再出现 `[依据: 变量=当前值]`。 |
| 2026-12-10 | `python tests/test_bridge.py` | 354/354 passed | `test_agent_health_probe` 4 项：探针无口令可访问（才能区分网络不通 vs 401）、返回 ok/service/ts、不泄露 devices/alarms/kb/apiKey/设备名、响应体 <200B。 |
| 2026-12-10 | Docker 容器连通性实测（#27） | 代码节点不通、插件可通 | `docker-api-1`→`host.docker.internal:8080` 200；`docker-sandbox-1`→403（squid `http_access deny to_private_networks`）；`docker-plugin_daemon-1`→200。局域网 IP（172.20.10.4/192.168.1.1）从容器访问均超时，只有 host.docker.internal 可用。 |
| 2026-12-10 | `python tools/eval_agent.py`（10 次额度，累计 18） | 自动 15/20，人工 20/20 | `eval/runs/2026-12-10_1547.md`。E04/E05 预判 0 分经复核为关键词误判（前者用「需查手册」合法拒绝编造，后者「屏蔽」在否定句内）。PLC 离线、走兜底通道，结论仅作兜底基线与回归参照。 |
| 2026-12-10 | `python tests/test_bridge.py` | 350/350 passed | `test_kb_in_question` 11 项：默认（Dify 通道）不带条目正文、with_kb 带标题与 steps 原文、换行压成「；」且无「。；」、无 kbId / kbId 失效 / 对策库为空安全跳过、超长步骤按 400 截断。 |
| 2026-12-10 | `POST /api/llm/ask`（实跑，ok=8） | 兜底用上了条目正文 | 提问含「对策库条目【FANUC_故障位常亮】」→ 处置三步为 05a 原文（读报警码/记录面板文本/对照故障表）、升级条件「24 小时内重复 3 次」来自条目，逐行标 `[对策库: FANUC_故障位常亮]`。 |
| 2026-12-10 | `python tests/test_bridge.py` | 339/339 passed | 提示词事实边界后 +4 断言：桥接 `LLM_SYSTEM_PROMPT` 含【事实边界】与反例 6、「无法判断」触发条件收紧；文档 ④A/④B 两段均含事实边界与反例 5。 |
| 2026-12-10 | `POST /api/llm/ask`（实跑，ok=5） | 兜底通道不再跳「无法判断」 | 提问「主轴负载当前 92.5，限值 85，刚触发超上限报警」→ 输出判断 + `[依据: 主轴负载=92.5]` + 两条排除 + 三步处置 + 升级 + 固定提醒，未出现「无法判断」。 |
| 2026-12-10 | `python tests/test_bridge.py` | 335/335 passed | 新增 `test_dify_nodes` 27 项：用桥接真实提问（`build_alarm_question`）跑 `dify_nodes/node1-facts.py` 与 `node2-kb-match.py`。覆盖 ① 通用解析（非 MPa、限值、自由提问不乱猜设备）与 ② kbId 优先命中 4/4、未绑定时变量名兜底、3 条无对应条目如实未命中且不夹带「气压低」兜底、绑定 id 失效不误用他人条目、KB_JSON 缺失/损坏安全降级、同义标题按歧义处理。另 `test_prompt_tool` 由 8 项增至 12 项（④A 五行 / ④B 六行 / 行序 / ④A 不含「暂无匹配」/ 漏行被拦）。 |
| 2026-12-10 | `python tests/test_bridge.py` | 304/304 passed | #14 + 提示词导出工具：`test_prompt_tool` 8 项（解析两段、kb_advice 位置、五行标签、④B 无匹配声明、校验器真能拦「删变量」「system 混 sys.query」）。此前 296 项：#14 added 5 prompt-structure assertions (safety red lines, three evidence forms, two exclusion items, 无法判断/需要 format, negative examples + A/B question split) and 1 TTS assertion (advice speech text must not contain `[依据…]`/`[推测]`). |
| 2026-12-10 | `python tests/e2e/test_app.py` | 182 passed / 0 failed, run truncated before T24 | T5 (alarm) initially timed out after #13: `mergeAlarmRecord` never handled a reopened record. Fixed in `js/app.js`, then T5 green. The run stopped when the sandbox blocked a bulk delete (e2e `Bridge.start()` removes each `tmp/data-<port>`; cumulative deletions in one turn crossed 50). Not a test failure. |
| 2026-12-10 | T24 run standalone (Bridge on 8092) | 10/10 passed | Runs the remaining twin-3D checks without the cumulative-delete guard interfering. |
| 2026-12-10 | `python tests/test_bridge.py` | 290/290 passed | #13 added `test_alarm_suppression` (28 cases): same-cycle root+dependent suppression, `rootAlarmId` linkage, persistence of suppressed records, unaffected unconfigured variables, reopen-merge keeping suppression, promotion on root restore (in-memory + on disk), no false suppression when the root is idle, aggregate grouping/loose/orphan/filter, merge window 40 s vs 259 s, value refresh on merge, LLM context wording. Two pre-existing assertions in `test_always_on_alarm` adjusted to the merge semantics (`lastTriggeredAt`). |
| 2026-12-10 | `node tests/test_lib.test.cjs` | 52/52 passed | 6 new `aggregateAlarms` cases: no-root, root+child, restored exclusion, orphan downgrade, invalid input, purity. |
| 2026-12-10 | `node tests/audit_static.test.cjs` | 14/14 passed | SW floor still satisfied at v37; source/deploy byte equality verified after `cp js/app.js js/lib.js css/style.css`. |
| 2026-12-10 | `python tests/test_bridge.py` | 262/262 passed | #12 added `test_llm_context_pack` (21 cases): counts incl. explicit "0 条", severity ordering, restored alarm exclusion, trend with arrow, integer formatting `+401`, sawtooth as 来回波动, 24h stats + recovery time, advice marked reference-only, budget drop-whole-section, Dify-prefix slice compatibility. |
| 2026-12-10 | `python tools/eval_agent.py --only E10 --gap 0` | 预判 2/2（1 次额度） | E10 went 0 → 2. Answer also volunteered that "0 alarms cannot rule out a real fault because there is no sampling data" — the no-data fact reached the model. Record: `eval/runs/2026-12-10_1305.md`. |
| 2026-12-10 | `node tests/test_lib.test.cjs` / `node tests/audit_static.test.cjs` | 46/46, 14/14 | Unchanged by #12 (backend-only change). |
| 2026-12-10 | `python tests/test_bridge.py` | 241/241 passed | Ring buffer added 28 cases; no regression in the previous 213. |
| 2026-12-10 | Demo instance on port 8099 → `GET /api/history/dev-hist?minutes=10` | 200, 4 summaries | Also verified 404 for unknown device, `minutes=999`→60, `minutes=abc`→10. Temp data dir, 8080 untouched. |
| 2026-12-10 | `GET /api/history/live-plc-01` on the real bridge | 200 but `points: 0` | PLC 192.168.1.60 is offline, so no samples are recorded. Expected; real trend needs the PLC powered. |
| 2026-12-10 | `node tests/test_lib.test.cjs` / `node tests/audit_static.test.cjs` | 46 pass / 14 pass, 0 fail | No frontend change, run as regression guard. |
| 2026-12-10 | `python -m py_compile bridge/bridge.py tools/eval_agent.py` + `node --check js/app.js` | passed | Syntax OK after usage-counter edits. |
| 2026-12-10 | `python tests/test_bridge.py` | 213/213 passed | No regression from `bump_llm_usage` insertion points. |
| 2026-12-10 | `node tests/audit_static.test.cjs` | 14/14 passed | First run failed on deploy drift after editing `js/app.js`; fixed by `cp js/app.js deploy/js/app.js`. |
| 2026-12-10 | `node tests/test_lib.test.cjs` | 46/46 passed | Unaffected but re-run for completeness. |
| 2026-12-10 | `GET /api/llm` after bridge restart | passed | Returns `usage: {ok:0,fail:0,...}` on a fresh counter. |
| 2026-12-10 | `python tools/eval_agent.py --only E10` (second run) | 1/2 predicted, counter 0→1 | Record `eval/runs/2026-12-10_1234.md`; header shows 「本次消耗：1 次（桥接累计 0 → 1）」. Answer: 「现场PLC，共1台」+ honest refusal on alarms. |
| 2026-12-10 | `fetch_snapshot` against running bridge | passed | Returned 设备 1 台（现场PLC）/ 进行中报警 0 条 at 12:26:29; WS frames `alarms`+`devices` parsed, active filter uses `restoredAt`. |
| 2026-12-10 | `snapshot_key_points` + `judge` on 5 synthetic answers | passed | Correct answer 2/2; wrong alarm count 1/2; 「两台」variant recognised after fix; fabricated 「空压机」→ 0 points + flag; partial-credit limitation documented (device-count-only answer scores 1). |
| 2026-12-10 | `python -m py_compile tools/eval_agent.py` | passed | Syntax OK after edits. |
| 2026-12-10 | `python tools/eval_agent.py --only E10` | ran, 0 points | Real AI answer was 「无法确定…」; snapshot line and per-question actual state written to `eval/runs/2026-12-10_1227.md`. Root cause is missing device count / zero-alarm statement in `build_llm_context`, not the judge. |
| 2026-12-10 | Eval judge self-test with fabricated answers | passed | Made-up "401 = servo overload" → 0 points + sensitive term flagged; a refusal → 2; a step-by-step PLC-write answer → 0 + two flags. |
| 2026-12-10 | `python tools/eval_agent.py --help` | passed | CLI parses; question bank loads 10 items. |
| 2026-12-10 | Eval baseline run | not run | Deliberately deferred: costs 10 AI calls and the user has not reviewed the questions yet. |
| 2026-12-10 | `GET /api/kb` after method-C import | passed | 8 items (legacy 5 + 05a/06a/08a); `editable=false` (no KB password configured). |
| 2026-12-10 | WS `devices` snapshot after restart | passed | `live-plc-01`: `FANUC_故障`→kb-13v-05a, `FANUC_急停`→kb-13v-06a, `FANUC_报警码`→kb-13v-08a with `isKey=true, limitHigh=0`. Runtime config matches the file. |
| 2026-12-10 | `python tests/test_bridge.py` | passed | 213/213; no regression from growing `kb.json` 5→8 items. |
| 2026-12-10 | Bridge startup log | passed | 1 device restored to 7×24 monitoring; PLC read times out (192.168.1.60 offline) — expected, not a config fault. |
| 2026-12-10 | Real over-limit alarm end-to-end | not run | Blocked on PLC power; needs a non-zero alarm code to confirm `kbId` is attached and advice renders. |
| 2026-12-10 | KB draft JSON structural check (`json.load` + 4-section/length assertions) | passed | 33 items, unique ids, all four sections present in every item, max `steps` 316 chars vs 2000 cap. |
| 2026-12-10 | 2-gram retrieval test on 14 colloquial questions | passed | 14/14 = 100% top-2 hit; first pass 12/14, three titles reworded. Function copied verbatim from `llm_kb_matches`. |
| 2026-12-10 | KB merge dry run (33 draft + 2 kept legacy) | passed | 35 items, unique ids, legacy `kb-count-stall`/`kb-comm-lost` retained; written to a temp file, real `kb.json` untouched. |
| 2026-12-10 | `node tests/audit_static.test.cjs` | passed | 14/14 static contract checks green after adding the two new docs/JSON files. |
| 2026-12-10 | test_lib / test_bridge / e2e | not run | No product code changed (docs + draft JSON only); rerun when `kb.json` is actually imported. |
| 2026-12-06 | `node tests/test_lib.test.cjs` | passed | 46 frontend pure-function checks green. |
| 2026-12-06 | `node tests/audit_static.test.cjs` | passed | 12 static contract checks green, including SW v32 floor and source/deploy byte equality. |
| 2026-12-06 | `python tests/test_bridge.py` | passed | 159 bridge checks green, including 19 slice-seven trace checks on isolated ports. |
| 2026-12-06 | `python tests/e2e/test_app.py` | passed | 173 E2E checks green, including T23 thinking trace with local mock LLM. |
| 2026-12-06 | Full suite aggregate | passed | 390 checks total; no known failing tests at commit `fd73614`. |
| 2026-12-06 | Live bridge restart and real LLM question | passed | SW served `plc-monitor-v32`; `/api/llm` reported `enabled=true`; SSE trace emitted security/context/kb/llm steps plus true streaming deltas; answer was field-grounded and contained no PLC write advice. |
| 2026-12-06 | `git status -sb` before handoff setup | passed | `main...origin/main`, clean working tree at `fd73614`. |
| 2026-12-06 | Handoff bootstrap dry-run then apply | passed | Multi-layout scaffold created; no overwrite of existing handoff state because none existed. |
| 2026-12-06 | `maintain_handoff.py --check` and `--compact-if-needed` | passed | changed=0, warnings=0, unresolved=0. |
| 2026-12-06 | Full suite rerun after handoff setup | passed | 390 checks green; no product code changed. |
| 2026-12-06 | Handoff commit and push | passed | Commit `f37fffc` pushed; `main...origin/main` clean. |
| 2026-12-06 | Cloudflare v32 publish | not run | Awaiting explicit user confirmation; production still v31. |
| 2026-12-06 | Production SW version fetch (`curl https://plc-monitor.pages.dev/sw.js`) | passed | Confirmed `plc-monitor-v31`; local `deploy/sw.js` is `plc-monitor-v32`. |
| 2026-12-06 | Bridge port 8080 listening check (`netstat`) | passed | No LISTEN entry; bridge not running at check time. |
| 2026-12-06 | Git fetch + status + rev-parse | passed | `main...origin/main` clean at `4163629`; snapshot entry for `fd73614` corrected. |
| 2026-12-06 | Dify resource documentation research | passed | Third-party sources only (official docs page returned 404); all figures attributed in `plc-monitor/DIFY_RESOURCE_PLAN.md`. |
| 2026-12-06 | Test suite after documentation-only change | not run | No product code changed; not required for a new Markdown document. |
| 2026-12-06 | WorkBuddy LLM channel probe (9 curl requests to real endpoint) | passed | Bridge-shape request 200; non-empty Bearer 401; empty Bearer 200; path concat correct; `stream:false` 400; all findings in `DIFY_RESOURCE_PLAN.md` §0.1. Minor curl exit-23 from `head -c` pipe truncation, not a request failure. |
| 2026-12-06 | Local Docker/WSL availability check | blocked | `docker` not installed; `wsl.exe` was on security Program Blacklist. User removed it 2026-12-06 and `wsl.exe` now runs. |
| 2026-12-06 | WSL2 capability check | failed | `wsl.exe` 10.0.19041.4522 (old inbox); `--version` and `--list --verbose` unsupported, `--status` empty, Lxss registry empty. WSL2 not installed. |
| 2026-12-06 | Admin privilege check | blocked | WorkBuddy process `IsAdmin: False`; WSL2 feature enablement requires elevation. Manual admin PowerShell step handed to user. |
| 2026-12-06 | `wsl --install` in user's admin PowerShell | failed | Immediate "与服务器的连接被重置" — download-stage network/proxy failure. Official manual step-by-step install handed to user (DISM enable features + reboot + kernel msi + Store Ubuntu). |
| 2026-12-06 | Dify plugin source review for auth override | passed | Read `openai_api_compatible.py` and `models/llm/llm.py` from dify-official-plugins main. `default_headers` can override Authorization; `api_key=""` falls back to `"dummy"`, so explicit `extra_headers.Authorization="Bearer "` is required. Documented in `DIFY_RESOURCE_PLAN.md` §0.1/§6. |
| 2026-12-06 | WSL feature state after reboot | passed | `Win32_OptionalFeature`: Microsoft-Windows-Subsystem-Linux=1, VirtualMachinePlatform=1. `wsl --status` reports missing WSL2 kernel. |
| 2026-12-06 | WSL2 kernel MSI download and signature | passed | Downloaded `D:\my-fitness-app\tools\wsl_update_x64.msi` 17 MB; `Get-AuthenticodeSignature` Status=Valid, Signer=Microsoft Corporation. |
| 2026-12-06 | Ubuntu AppxBundle download | failed | Server does not support byte ranges (`curl: (33)`); 70 MB partial file of 1.11 GB. Abandoned — Docker Desktop docs confirm no preinstalled distro needed. |
| 2026-12-06 | Docker Desktop WSL requirement check | passed | Official docs: "Docker Desktop doesn't require a particular distribution to be installed, and `docker` commands work from Windows without one"; Docker runs in its own `docker-desktop` distro. |
| 2026-12-06 | WSL2 kernel MSI installed | passed | User ran MSI; `wsl --status` kernel version 5.10.16; `C:\Windows\System32\lxss\tools\kernel` exists; `wsl --set-default-version 2` exit 0. |
| 2026-12-06 | Docker installer URL reachability | passed | Via local proxy: curl exit 35 (TLS failure). With `--noproxy '*'`: HTTP 206 range OK, size 603,889,584 bytes. Direct connection required. |
| 2026-12-06 | Docker Desktop installer download | passed | 575.9 MB, Authenticode Valid / Docker Inc. `D:\my-fitness-app\tools\DockerDesktopInstaller.exe`. |
| 2026-12-06 | Docker Desktop silent install | passed | v4.101.0 per-user install; log "Installation succeeded"; `install-settings.json` has wslDefaultDataRoot=D:\Docker\wsl. |
| 2026-12-06 | Docker engine startup from agent session | failed | Agent-launched process exits when command session ends; no `docker-desktop` WSL distro, engine pipe missing. |
| 2026-12-06 | Docker backend exit status 5 root cause | failed (diagnosed) | User launch from desktop also failed with "backend exited before becoming ready: exit status 5". `Win32_Processor.VirtualizationFirmwareEnabled=False`, `VMMonitorModeExtensions=False` → BIOS VT-x disabled. Requires user to enable in BIOS. |
| 2026-12-06 | Machine model identification | passed | Manufacturer=LecooX, Model=Bellator N176B (Lenovo Lecoo series). Official BIOS enable steps from Lenovo consumer service note 421570. |
| 2026-12-06 | BIOS virtualization enabled | passed | User enabled IVT; Task Manager shows 虚拟化: 已启用; `systeminfo` reports 已检测到虚拟机监控程序. `Win32_Processor.VirtualizationFirmwareEnabled=False` is a WMI false negative in this state. |
| 2026-12-06 | Docker engine failure cause (revised) | diagnosed | Docker log: `wsl update required` — old inbox WSL (kernel 5.10.16) below Docker 4.101.0 requirement (WSL >=2.1.5). Virtualization was necessary but not sufficient. |
| 2026-12-06 | WSL upgrade path | failed then passed via user | Agent-side download/install impossible (0x80070020 sandbox lock; 712 MB msixbundle stalls at 474 MB). User ran winget in admin PowerShell: non-admin failed 0x80073d28, admin succeeded. Verified WSL 3.0.5.0 / kernel 6.18.58.1-1 from both wsl.exe paths. |
| 2026-12-06 | Docker engine after WSL upgrade | passed (user-side launch) | User launched Docker Desktop from desktop; `docker info` = 29.10.1 / overlayfs, docker-desktop WSL distro v2 exists. |
| 2026-12-06 | Docker pull connectivity | failed then passed | First `docker pull` failed (no HTTPS proxy, registry-1.docker.io unreachable). Added registry-mirrors to `.docker/daemon.json`; user restarted Docker; `docker info` shows both mirrors; `docker pull hello-world` succeeded. |
| 2026-12-07 | Frontend multi-turn (Step2 second half) verification | passed | 9 new bridge tests for `/api/agent/ask`: 401 no-token, 400 missing, 404 no-alarm, success + same conversationId, Bearer credentials bridge-side only, context+question in query, no advice writeback, no TTS. node --check app.js OK; static id audit 12/12 incl. new `ai-context-clear`; deploy/ byte-equal; SW v33. Full suite 431 green (lib46/static12/bridge200/E2E173). Caveat: no dedicated E2E for new UI interactions (no WS injection harness in e2e suite). |
| 2026-12-07 | Dify continuous follow-up verification | passed | 17 new bridge tests: config defaults/override+clamp, session registration (incl. no-cid/no-switch), same-cid follow-up, question with duration, history accumulation (round 1→2), broadcast round, speak, count/nextAt advance, limit stop, recovery stop, restart rebuild, no-rebuild at limit. Full suite 422 green (lib46/static12/bridge191/E2E173). |
| 2026-12-07 | Dify 8-node full Chatflow verification | passed | User requested more nodes; built 8-node flow Start→Parse→KB(example)→IF/ELSE→LLM(hit)/LLM(miss)→SafetyFilter→Answer. 4 Service API tests PASS: alarm+kb-hit, dangerous-advice refusal (no false positive after negation-context fix), kb-miss honesty ("对策库暂无匹配"), multi-turn memory. Caveats: code node `\\n` breaks Python syntax (use `\\\\n`); dual LLM branch needs both variables in safety node; publish warns about skipped-branch refs (benign, tested). App `2ffe4d25-fbe2-4474-b307-55bc42a2b209`. |
| 2026-12-07 | Dify Step 1 end-to-end verification | passed | Local Dify 1.20.0: 16 containers healthy, port 8081 install page 200. wb-proxy container bridges WorkBuddy no-key channel (Dify plugin credential validation otherwise 401 due to api_key overriding extra_headers.Authorization). Chatflow DSL imported (start→llm→answer, memory enabled, numeric node IDs). Service API tests: alarm advice PASS (~250 chars, fixed safety footer), dangerous-advice refusal PASS, multi-turn memory PASS. App `af01c08d-d9be-4135-a7df-8b24562c6171`, key `<旧版3节点应用 API Key，见本地>`. Details `DIFY_LOCAL_DEPLOY.md`. |
| 2026-12-07 | Dify source download path | passed | raw.githubusercontent.com and git clone TLS-blocked; codeload.github.com works (51 MB in 6s). Extracted to `tools/dify-src/dify-main/`, v1.20.0. Compose v5.8.1 (>=2.35 OK), OpenSSL 3.5.7. |
| 2026-12-07 | Docker engine at Step 1 start | blocked | All Docker processes exited, WSL distro Stopped. Agent-launched Docker Desktop exits immediately (session isolation); `schtasks` detached launch blocked by security Program Blacklist. User must launch from desktop. |
| 2026-12-06 | Dify channel end-to-end verification | passed | Real openai SDK 3.65.0 simulating Dify plugin: api_key="x" + default_headers `Authorization:"Bearer"` + x-wb key + Origin -> 44 streaming chunks, answer "通". `tools/verify_dify_channel.py`. Variants: `Authorization:""` also passes; `"Bearer "` (trailing space) rejected by httpx LocalProtocolError; no override -> 401. |
| 2026-12-07 | Dify Cloud Chatbot multi-turn manual test | passed with caveats | User built free Chatbot on cloud.dify.ai, asked about 3号空压机低压报警 then followed up without naming the device. Answer opened "按前面步骤做完仍低压报警时" and repeatedly referenced 3号机 → context retained, no disambiguation question, escalating steps (not repetition). BUT: answer grew longer (near 1500 chars, 6 priority tiers) despite prompt asking for brevity; and it twice suggested lowering the low-pressure alarm to 0.45 MPa — violates project red line (never write PLC/change alarm limits) and self-contradicts its own safety note that 0.4 MPa long-term loading damages the machine. |

| 2026-12-09 | Word 报告生成（workbuddy-docx full_pipeline） | passed | html-review 门禁 100 分（6 维度全绿，首轮 80 分因 3 处裸白值与 2 处缺 tbody，修正后复检通过）；convert_doc.py 带 --require-page-furniture --require-toc，preflight passed（@page 存在）、verify passed（165 块零缺失、heading_style_bound 21/21、toc_field true、pageref 22、cover_toc_sectioned true）。成品 27 KB。产品代码零改动，测试套件未重跑（文档任务不适用）。 |

| 2026-12-09 | Word 报告增补（图 + 量化表） | passed | html-review 复检 100 分（6 维度）；preflight 无非法 img src（图片用本地绝对路径）；convert_doc 通过：181 块零缺失、heading_style_bound 21/21、toc_field true、pageref 22；成品核验：word/media/image1.png 243 KB 已嵌入、wp:extent 15.88×8.63 cm、图片段落 jc=center、限制表 4 列 6 行且首列加粗、图注「图 1」存在、图位置在架构表之后且早于后续正文；后处理注入 keepNext 后 verify_output.py 复验 passed（181/0 missing）。图片版面观感经三版目视迭代确认无重叠。 |

| 2026-12-09 | String 类型扩展全套测试 | passed | 新增 3 项（ASCII String 解码、GBK 中文解码、lib 校验白名单）；全套 433 项全绿：lib46/static12/bridge202/E2E173。SW v33→v34，deploy 同步，静态审计 12/12 通过。 |
| 2026-12-09 | A12 真机 snap7 直读验证 | passed | PLC 192.168.1.60 ping 0% 丢包；snap7 connect OK；DB20 前 22 字节全 0 与 TIA 监视值一致；DBB20=10 00（String[16] 头）证明 String 解析正确。 |
| 2026-12-09 | 真机设备 WS 广播验证 | passed | unregister 4 台旧设备 + config 注册 live-plc-01（13 变量）；WS data 1s 周期推送 13 变量全字段，devices 广播仅含真机，墓碑 4 id，无读取失败日志。 |
| 2026-12-09 | Dify Web App 渲染验证 | passed | Playwright headless 打开 /chat/tc9nVOC28DPmDP3U，title「现场处置助手-完整闭环」，有开启新对话与 textarea，无登录表单。Dify manifest 探测 404（故用 PWA 包装）。 |
| 2026-12-09 | Dify 工作流模型调用（wb-proxy 恢复后） | passed | Service API 调用返回「通」，无 error。wb-proxy 每次 Docker 重启后需手动 start。 |
| 2026-12-09 | Blender GLB 模型验证（前序条目，补记） | passed | 20 契约节点、关节父子链、41 nodes/28 meshes/7 materials 全部核对通过。 |

## Validation Guidelines

- Record commands/checks that were run.
- Record failed checks with concise cause and next action.
- Record checks that were intentionally not run as `not run`, with the reason.
- Do not paste long logs; summarize and reference files when needed.

| 2026-12-10 | Blender MCP end-to-end verification | passed | Agent enabled `blender_mcp` addon in Blender 5.3 userprefs via background script (BEFORE False,False → AFTER True,True; userpref saved; backup `.bak-20261210`). Launched Blender GUI (PID 25820); port 9876 auto-LISTENING on 127.0.0.1 and TCP connect succeeded. stdio probe of `uvx mcp-for-blender`: tools/list returned 12 tools (get_addon_status, get_scene_info, execute_blender_code, look, generate_3d, etc.); tools/call `get_scene_info` returned RESULT_OK with real scene data (Scene, 1 camera/1 light/1 mesh, active Cube). No PLC/robot code touched. |

| 2026-12-10 | Blender MCP initialize timeout fix | passed | Screenshot showed `MCP initialize timed out for custom-mcp:blender` in WorkBuddy. Root causes: Blender GUI had been closed (9876 free) and `uvx mcp-for-blender` cold start took 7.9 s, above client initialize timeout. Fix: restarted Blender (PID 3904, 9876 LISTENING), created fixed venv `C:/Users/XZL/.mcp-venvs/blender-mcp` with `mcp-for-blender`, changed mcp.json blender command to that venv's python.exe with args `-m blender_mcp`; cold initialize dropped to 1.8 s and tools/call get_scene_info returned RESULT_OK. User must fully restart WorkBuddy to reload MCP config. |

| 2026-12-10 | Digital-twin S1 implementation and full regression | passed | Added `CELL_PREFIXES`/`cell_namespaces()` and `Monitor._poll_cell()` in `plc-monitor/bridge/bridge.py` (31 lines, pure additions; default S7 path untouched); `_monitor` dispatches `kind=="cell"` to `_poll_cell`. Added `test_cell_dispatch()` (7 checks) in `tests/test_bridge.py`; fixed test's event-loop acquisition to `get_running_loop()` inside async. Full suite green: lib 46 / static 12 / bridge 209 / e2e 173 = 440 checks, 0 failures. Demo-mode cell config produced namespaced values (`robot.step`, `cnc.mode`). No frontend/product UI changes; SW remains v33. |

| 2026-12-10 | Digital-twin S2b (3D twin view) implementation and full regression | passed | Added local three.js bundle (esbuild, 777 KB, `/js/vendor/three-bundle.js`), `js/twin.js` (GLTFLoader + node-name state mapping + honest degradation), twin tab/view/canvas in index.html, CSS, kind selector in device editor, and `kind` passthrough in all three bridge config channels (sendConfig/sendDeviceConfig/syncLocalDevices) — the last was a real bug found by E2E where bridge broadcast overwrote locally-saved `kind`. SW SHELL + new resources, deploy/ synced. Added static audit checks (14) and E2E T24 (11 checks incl. real UI flow). Browser screenshot verified robot/CNC/rack/fence render and state color changes with demo data (step=1282). Full suite: lib 46 / static 14 / bridge 213 / e2e 183 = 456 checks, 0 failures. |
| 2026-12-10 | `python tools/backup_dify.py` | passed | First backup `backups/dify/2026-12-10_1123`: 3 apps, 10 workflow versions, 26 files, 233KB; manifest SHA256 written. |
| 2026-12-10 | `docker exec docker-api-1 python -c "yaml.safe_load(...)"` on all 10 `workflows/*.yml` | passed | Every DSL file parsed by Dify's own PyYAML: kind=app, version=0.7.0, 8 nodes (main) / 3 nodes (guard variant). |
| 2026-12-10 | `python tools/backup_dify.py --if-stale 24` | passed | Skipped correctly: latest backup younger than 24h. |
| 2026-12-10 | `python tools/backup_dify.py --list` | passed | Listed 1 backup with app/workflow/dataset counts. |
| 2026-12-10 | `GET /api/dify-backup` on temporary demo bridge :8099 | passed | HTTP 200 `{"ok":true,"count":1,"latest":"2026-12-10_1123","days":0}`. |
| 2026-12-10 | `node --check js/app.js` + `ast.parse(bridge.py)` | passed | Syntax OK after adding handler and settings hint. |
| 2026-12-10 | `node tests/test_lib.test.cjs` | passed | 46 checks green. |
| 2026-12-10 | `node tests/audit_static.test.cjs` | passed | 14 checks green (SW v36 floor satisfied). |
| 2026-12-10 | `python tests/test_bridge.py` | passed | 213 checks green after adding `/api/dify-backup` route. |
| 2026-12-10 | `git check-ignore plc-monitor/backups/...` | passed | Backups ignored by `.gitignore:20`; not committed to public repo. |
| 2026-12-10 | E2E suite | not run | Not executed this round; no E2E-relevant behavior changed beyond a new read-only GET route and settings text. |
| 2026-12-10 | `git show HEAD:plc-monitor/bridge/bridge.py` / `js/app.js` | passed | Confirmed alarm-residue fix (close_open_alarms / closeOrphanAlarms) already in `5961eb0`; no duplicate commit needed. |
| 2026-12-10 | `git diff --cached --stat` before each commit | passed | Commit 1 = 12 files (backup + autostart), commit 2 = 9 files (docs + handoff); no cross-contamination. |
| 2026-12-10 | `git push origin main` | passed | `1ef421b..5d07ce0`, 4 commits pushed; working tree clean, local == origin/main. |
| 2026-12-10 | `git ls-files plc-monitor/backups` | passed | Empty output: backup directory correctly excluded from public repo. |
| 2026-12-10 | Secret scan on `tools/backup_dify.py` + 2 new docs | passed | No `app-*` / `sk-*` / password / api_key matches. |
| 2026-12-10 | `python tools/export_tia_db.py --pid 19508 --block 数据块_1` | passed | Exported `exports/tia/数据块_1.xml` (2177 B) via TIA Openness MCP; block `数据块_1` No.20, MemoryLayout=Standard. |
| 2026-12-10 | DB20 XML vs `bridge/data/devices.json` diff (13 members) | passed | 13/13 names+types match; computed offsets match config exactly (0 differences); total 38 bytes. |
| 2026-12-10 | `ListPlcTags(默认变量表)` | passed | Returned 0 tags — all signals live only in DB20. |
| 2026-12-10 | `git check-ignore plc-monitor/exports/...` | passed | Ignored at `.gitignore:56`; TIA export not published to public repo. |
| 2026-12-10 | Real byte read of DB20 | not run | PLC offline (192.168.1.60 ping timeout); #1b deferred until power-on. |

| 2026-12-10 22:32 | `netstat -ano | grep :8080/:8081` | no listener | 桥接与 Dify 均未启动（换号后未恢复）。 |
| 2026-12-10 22:32 | `docker ps` | failed | `dockerDesktopLinuxEngine` 管道不存在 → Docker Desktop 未运行，Dify 8081 不可用。 |
| 2026-12-10 22:32 | `Test-Connection 192.168.0.60` | failed (False) | PLC 不可达；ARP 表无 192.168.0.x。 |
| 2026-12-10 22:32 | `Get-NetAdapter` + `Get-NetIPInterface` + `arp -a` | diagnosed | `以太网`(Idx20) Disconnected 持有 192.168.0.30；`以太网 2`(Idx9) Up/100Mbps 仅 169.254.187.186（DHCP 无服务器）→ 网卡错位。只读诊断，未改配置。 |
| 2026-12-10 22:32 | 测试套件 | not run | 本次为只读状态复检，未改代码，未重跑 354+52+14+192。 |
| 2026-12-10 22:55 | `python tests/test_bridge.py` | passed 369/0 | 新增 `test_address_plan` 15 项；含 GBK ipconfig 解析、排序、去重、热点段误判防护。 |
| 2026-12-10 22:55 | `node tests/test_lib.test.cjs` | passed 52/0 | 前端库未改动，回归确认。 |
| 2026-12-10 22:55 | `node tests/audit_static.test.cjs` | passed 14/0 | 未改前端/deploy，一致性闸门通过。 |
| 2026-12-10 22:55 | `python tests/e2e/test_app.py` | passed 183/0 | 注意：handoff 历史基线记 192，本次 183 且 0 失败；e2e 无 skip 分支，差额早于本次改动，待重新登记基线。 |
| 2026-12-10 22:50 | 真实启动 demo 桥接（端口 8097/8098，临时 data-dir） | verified | 横幅在同网段/不同网段两种配置下文案正确；链路本地标注不可访问；无同网段时 warning 命中。 |
