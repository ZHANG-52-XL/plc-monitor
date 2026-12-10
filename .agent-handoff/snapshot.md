# Handoff Snapshot

## Current State

- Last updated: 2026-12-10 13:22
- Workspace root: `D:\my-fitness-app`　|　Latest commit: 见 `git log -1`（main，local == origin/main，SSH remote）　|　✅ 工作区干净
- **当前主线：智能体能力补强（#11/#12/#13 已完成）+ MCGS/FANUC 真机接入（PLC 离线）**

### 2026-12-10 13:20（#13 报警抑制 / 根因聚合，已入库）

1. **两条独立机制，都只改「提醒与展示」，不改报警判定、不改落盘**：
   - **根因抑制**：变量配置 `rootCause: true` / `suppressedBy: "根因变量名"`。根因未恢复时，从属变量新触发的报警标 `suppressed / suppressedBy / rootAlarmId / suppressedAt`，**不播报、不调智能体，前端折叠在根因卡下**；记录照常进 `alarms.json`（可追溯，不是删记录）。
   - **根因恢复自动提升**：`release_suppressed()` 清 `suppressed`，写 `promotedAt`，把这些报警当独立报警重新广播、播报、生成方案。
   - **重触发合并**：同 `(设备,变量,kind)` 恢复后 60 秒（`MERGE_WINDOW_MS`，与清单 #13 口径一致）内再触发 → 复用原记录：`repeatCount+1`、`lastTriggeredAt`、`mergedAt=ts`，**卡片只刷新读数与次数，不重复调 AI（省额度）**。
2. **为什么不是「按严重度自动选根因」**（清单原描述）：自动压制会误隐藏独立故障（如气压低与过热 30 秒内先后触发）。改为**显式配置**（准确、可控），代价是需要逐变量点两下；真实设备已配好，见下。`_alarm_severity` 仍用于展示排序。
3. **接口与前端**：新增只读 `GET /api/alarms/aggregate?deviceId=`（`aggregate_active_alarms()`，与 `Lib.aggregateAlarms` 同口径）；报警页「进行中」按根因分组，根因卡带「根因」标、连带卡缩进弱化并显示「已抑制 · 根因 X」「反复 N 次」，日期条显示「· N 条由根因抑制」；设备编辑器新增「根因」勾选与「抑制于」下拉（同级变量名，自动去重自己）。
4. **上下文**：`build_llm_context` 总览加「其中 N 条为根因抑制的连带报警」，报警行加「已被根因「X」抑制」「反复触发 N 次」，并追加一行「上述连带报警的根因变量：X」。
5. **真机配置**（`bridge/data/devices.json`，gitignored，备份 `*.bak-20261210-1312`）：`FANUC_急停` = 根因；`FANUC_故障`、`FANUC_报警码` = 抑制于 `FANUC_急停`。
6. **验证**：test_bridge 262→**290**（新增 `test_alarm_suppression` 28 项）、test_lib 46→**52**（新增 `aggregateAlarms` 6 项）、audit_static 14 ✓。SW v36→**v37**，deploy/ 已同步。
7. **已知语义变化**：`test_always_on_alarm` 的判定改为「窗口内被更新过」（`lastTriggeredAt`），因为翻转可能合并进更早记录；断言语义不变（客户端离线仍判定并落盘）。
8. **未验证**：真实越限/急停链路（PLC 离线）；Dify 路径下「只调 1 次」需真实报警触发才能实测，逻辑上连带报警不再进入 `_alarm_advice`。

### 2026-12-10 凌晨（报警残留修复，已入库 `5961eb0`）

1. **症状**：接上真机 `live-plc-01` 后，智能体页仍显示模拟期报警「1号空压机 · 急停报警」，点确认无效、清不掉。
2. **根因（已取证）**：`bridge/data-live/alarms.json`（12-07 演示运行遗留，952 次写入/356 条记录，1 条 `preview-stable` 于 12-07 12:48:33 触发后从未恢复）被前端同步进 IndexedDB；当前桥接数据目录是 `bridge/data`（只有 live-plc-01，**无 alarms.json**）。于是：① 桥接推空报警列表，不会删除本地残留；② 确认/静音 POST `/api/alarms/ack` 找不到 id → `count=0`（bridge.log 20:21–20:28 多次"确认 0 条"）；③ 智能体卡 `renderAgentAlarms` 不按设备过滤；④ 报警页无单条操作，清空只清 `restoredAt` 记录；⑤ 桥接 `unregister` 不收口未恢复报警 → 恢复事件永不到来。
3. **修复（已随 `5961eb0` 入库）**：
   - 桥接 `Store.unregister` 调 `close_open_alarms(dev_id)`：该设备未恢复报警置 `restoredAt=now` + `restoredReason="device-removed"`，落盘并广播全量 alarms。
   - 前端新增 `closeOrphanAlarms()`：boot 时、`mergeDevices` 后把"设备已不存在且未恢复"的报警本地收口（保留历史，标注"设备已移除/已归档"）。
   - `ackAlarms` 在 `count=0` 时对孤儿记录本地收口并如实提示，不再"点确认毫无反应"。
   - `renderAgentAlarms` 与「全部确认」按当前设备过滤，与报警页口径一致。
   - SW v34→v35，deploy/ 已同步。
   - 测试：test_lib 46 ✓、audit_static 14 ✓、test_bridge **213 ✓**（含新增 4 项 unregister 收口断言）；e2e 见 validation。
4. **测试环境坑**：另一会话的 e2e 反复占用 8092–8099，导致 test_bridge 假失败（确认 0 条/401/设备未移除）。用端口偏移副本（809→829/810→830）在 829x 段跑通全绿；正式文件端口未改。


### 2026-12-09 当天完成（按时间倒序）

1. **Dify 桌面端方案 A 完成**（commit `5bb8449`）：Dify 官方无桌面聊天客户端，Web App 无 manifest（404）。新建 `dify-desktop/`（index.html iframe + manifest + sw.js + 图标 + 启动bat），PWA 包装 `http://127.0.0.1:8082/`，端口仅本机监听。Edge 已打开供用户「安装此站点为应用」。Web App 公开 code=`tc9nVOC28DPmDP3U`。
2. **String 类型扩展完成**（commit `6505e27`）：`bridge.py` `_decode_values` 加 String 分支（`s7util.get_string`，maxLen 默认 16 / encoding 默认 latin-1），前端 TYPES/表单/校验同步，SW v33→v34，deploy 已同步。**全套 433 项全绿**（lib46/static12/bridge202/E2E173）。线上未发布。
3. **A12 真机验证 PASS**（关键里程碑）：PLC IP=`192.168.1.60`，DB20 已下载。snap7 直读 DB20 全 0 与 TIA 截图一致；DBB20=`10 00` 证明 String[16] 解析正确。桥接 1 秒周期稳定读取 13 个变量、WS 广播正常、无读取失败。真机设备 `live-plc-01` + 13 变量已写入 devices.json。
   - 旧测试设备清理教训：**直接写 devices.json 无效**——前端连上后通过 WS `sync-devices` 把 IndexedDB 旧设备推回。必须用 WS API `unregister`（立墓碑 deleted.json）+ `config` 注册。4 个旧 id 已立墓碑。
   - 桥接启动方式：此前用 agent 后台任务（task t1yfec）启动，22:15 异常退出（code 1073807364，Windows 会话终止），8080 已停。已让用户双击 `启动桥接.bat`（带崩溃自动重启）恢复。
4. **现场数据块确认**：DB20「数据块_1」，13 变量（6 Bool@0.0-0.5 / Int@2/4/6 / Real@8/12/16 / String[16]@20），共 38 字节；**优化块访问未勾选**（snap7 可读）；无 FANUC_产量计数（需要时字节 38.0 追加）。变量名用截图实际名 `MCGS心跳位`/`MCGS标志位`（无下划线）。配置细节见 `MCGS_FANUC_接入方案.md` §2.4。
5. **FANUC 信号写入 DB20 方案**（commit `a89cb56`）：`FANUC信号写入DB20_方案.md`。核心机制：机器人 UO/GO 信号先进 PLC I/O 映像区，再由 PLC 程序 MOVE 进 DB20（非直接写）。三方式：PROFINET 网关（推荐，需 GSDML）/ Modbus TCP / 硬接线（仅 Bool）。本方案只做机器人→PLC 方向，不配 UI 控制信号，保持只读红线。
6. **L2 + 自有前端方案**（commit `5b07dba`）：`DIFY_L2_自有前端_方案.md`。阶段 0 = 插件能否 HTTP 到桥接的连通性实测（Dify SSRF 风险决定架构路线）；桥接需加 GET `/api/agent/snapshot`；3 个只读工具。**未写产品代码**。
7. **文档整理**：MCGS/FANUC 接入方案、A12 现场操作手册（A4 可打印）、把全部项目整理进 Obsidian vault `D:\OBSI\ai工作`（摘要+双链粒度，58 链 0 断链）。
8. **Dify 运维坑复发**：Docker 重启后 `wb-proxy` 不自动启动 → 模型调用报 `Failed to resolve 'wb-proxy'`；13:10 已 `docker start wb-proxy` 恢复，20:31 再次 Exited 并再次启动。**每次 Docker 重启后必须执行 `docker start wb-proxy`**。

### 当前状态（运行时）

| 服务 | 状态 | 备注 |
|---|---|---|
| 桥接 8080 | ✅ 运行中（PID 28296，13:05 启动） | **改了 bridge.py 需重启才生效**；本次 #13 改动需重启（agent 已于 13:20 重启并验证 `/api/alarms/aggregate` 200） |
| Dify 8081 | ✅ 运行（16 容器） | 画布 `http://127.0.0.1:8081/app/2ffe4d25-.../workflow` |
| wb-proxy | ✅ 已启动（20:31） | Docker 重启后需手动 start |
| Cloudflare | v31（旧） | 本地 SW **v37**；发布待用户确认 |

### 现场待用户执行（不在 agent 能力范围）

- **MCGS 心跳脚本配置（进行中，23:30）**：用户在电脑上用「MCGS 嵌入版组态环境」逐步操作，触摸屏当前不在线（配完需下载才生效）。已完成：①西门子驱动已存在；②实时数据库建变量 **`MCGS心跳位00`**（开关型，注意带 `00` 后缀）；③设备窗口 0001 通道「读写DB20:0.0」已绑定该变量，读写属性正确。**待做**：运行策略 → 双击固有「循环策略」→ 循环时间设 2000ms → 新增策略行 → 拖入「脚本程序」构件 → 写 `MCGS心跳位00 = NOT MCGS心跳位00`（变量名必须带00）→ 编译下载到触摸屏 → TIA 监控表看 DBX0.0 每 2 秒闪烁。Agent 正逐步引导，用户每步发截图确认。
- 机器人信号写入 DB20（选定通信方式 + 现场 I/O 地址后，agent 可写具体 MOVE 程序段）
- Dify 密码已由用户找到（未记入任何文件，正确做法）
### Immediate next actions

0k. **#12 报警上下文打包已完成（2026-12-10 13:07）**：`build_llm_context(store, history=None, limit=2500)` 分六节按重要度排列——① 总览（**台数与条数写死，含「0 条」**）② 进行中报警（急停/安全类优先，带持续时长/确认/静音）③ 前 10 分钟变化（同设备全部变量快照 + `describe(only_changed=True)` 趋势）④ 24h 统计（条数/已恢复/出现最多 Top3/平均与最长恢复耗时）⑤ 上次建议（标「仅供参考，不代表本次原因」）⑥ 对策主题（**放最后，预算不足时最先丢**）。预算不足时**整节丢弃而非截断句子**。`build_alarm_question(rec, store, history=None)` 同步带上同设备快照 + 趋势 + 「近 24 小时该设备报警 N 次（本变量 M 次）」，仍以 `DIFY_QUERY_PREFIX` 开头（跟进逻辑依赖该切片）。4 处调用点（`_gen_advice` / 跟进 / `_llm_ask_json` / `_llm_ask_sse` / 追问接口）均已传 `monitor.history`。
   - **顺带修掉两个 #11 遗留缺陷**：① `describe(only_changed=True)` 原先「当前为 1」的静态 Bool 会占满预算、把真正的数值漂移挤掉 → 改为 `_trend_score()` 排序（有方向漂移 0 > 有翻转/变化 1 > 有波动无方向 2 > 静态为 1 为 3，恒定值直接丢弃）；② 整数变量（报警码/程序号）原先显示 `+401.00`，模型会当成连续量 → 改为 `+401`。
   - **验证**：test_bridge 241→**262**（新增 `test_llm_context_pack` 21 项）、test_lib 46、audit_static 14 全绿（合计 322）。**E10 实跑 2/2**（`eval/runs/2026-12-10_1305.md`，消耗 1 次额度），回答不仅给出「1 台设备、0 条报警」，还主动补了「该设备近 10 分钟无采样数据，0 条报警不能排除实际异常」——「无数据」这个事实确实进了模型推理。
   - **未验证**：PLC 仍离线，趋势段真实数值（X/Y/Z 是否符合实际加工）需上电确认；Dify 路径的提问长度上限（`LLM_ALARM_FACTS_MAX=600`）在真实 Dify 上未实测截断表现。

0j. **#11 环形缓冲已完成（2026-12-10 13:05）**：`bridge.py` 新增 `history_kind()` / `VarHistory` / `HistoryStore`，挂在 `Monitor.history`。采集循环 `_monitor` 在广播前 `record()`；`stop_task` 调 `drop()` 释放。策略：数值 `deque(maxlen=1800)`（≈60 分钟）每采样追加，Bool `maxlen=300`、文本 `maxlen=50` **只在变化时追加**。实测半满 0.35 MB、满负荷 0.7–1.3 MB，**不落盘**。**关键修正**：方向判定用前后半段均值差（`drift`）而非首尾差，否则 ±0.3 锯齿波会因窗口起点落在谷底被判成上升；`flat` 时描述改「来回波动」不显示 `+delta`，避免 AI 误读。新增只读接口 `GET /api/history/{deviceId}?minutes=10`（返回 `summary` 结构化 + `lines` 中文行 + `stats`，`minutes` 夹紧 1–60，未知设备 404）。`describe(only_changed=True)` 供 #12 压掉「未变」噪声。**验证**：test_bridge 213→**241**（新增 28 项纯逻辑）、test_lib 46、audit_static 14 全绿；demo 模式独立端口实测接口 200 + 4 变量摘要 + 404/夹紧边界。**未验证**：真实 PLC 离线，`/api/history/live-plc-01` 返回 `points: 0`（无采样即无趋势，符合预期），真实趋势需上电后确认。
0i. **付费 API 迁移：已评估，用户决定暂不做（2026-12-10 12:52）**：用户问「换 DeepSeek 要多少钱、能跑多久」→ 实测本项目单次约 200 输入 + 100 输出 token（`build_llm_context` 真实输出 128 字平时 / 442 字高峰），按 DeepSeek flash 官方人民币价（2026-09-10 起：空闲输入 1 元/M、输出 4 元/M，高峰翻倍，起充 1 元）**单次约 0.0009 元**，中度使用约 1.35 元/月，10 元可跑 7 个月以上。**结论：钱不是瓶颈，成本在 1–2 小时改造工时 + 数据外发合规 + 域名白名单**。用户明确「先不改，等额度不够再切」。切换要点已写入 `decisions.md`（4 处字段 + 流式格式已兼容 + 关思考省钱）。**额度耗尽判据**：看设置页「失败 M 次」与 `llm-usage.json` 的 `lastError`，不要去查剩余额度（查不到）。**触发切换的条件**：fail 持续增长且 lastError 指向额度/通道失效，或免密钥通道整体不可用。
0h. **AI 用量本地计数器（2026-12-10 12:36）**：用户问「总共有几次额度」→ 实测通道不暴露额度（`OPTIONS` 204 / `GET` 401 响应头无 `X-RateLimit`/`quota`/`usage`，`llm_call_sync` 也只读响应体）→ 用户选择「方案一：本地记账」。实现：`Store.llm_usage()` / `bump_llm_usage()` 落盘 `bridge/data/llm-usage.json`（`{ok,fail,lastAt,lastError}`，成功/失败分开，落盘失败只告警）；`_llm_ask_json` 4 个错误分支 + 成功、`_llm_ask_ssE` 4 个错误分支 + 成功均计数（429 限流与未启用不计数，因为没真调用模型）；`GET /api/llm` 增加 `usage` 字段；前端设置页状态行显示「本机已调用 N 次（失败 M 次）」；`eval_agent.py` 跑前后取差值，打印「桥接累计调用 A → B（本次 N）」并写进记录头。实测 0→1 递增正确。**边界**：只回答「本机用了多少次」，剩余额度仍在服务端，查不到。
0g. **#4 E10 判分口径已定 + 动态判分已实现（2026-12-10 12:30）**：用户确认 **E10 按当次实际状态判，不做固定答案版**。实现：`eval_agent.py` 提问前连 WS 抓快照（设备数 + `restoredAt` 为空报警），用快照生成当次 `key_points`（设备数/报警数/报警名三组），快照写入记录头与 E10 段落；**抓不到快照则 `score=None` 跳过预判**，绝不退回旧答案。题库升 v1.1，E10 加 `dynamic: "system_state"`、`key_points` 留空、`must_not` 只留「空压机」（数字类改动态，避免实际台数变化时误伤）。离线验证：5 组假答案判分符合预期；中文「两台」变体已补。
   - **首跑 E10 = 0 分（`eval/runs/2026-12-10_1227.md`），第二次 1 分（`1234.md`），原因不是判分 bug**：AI 第一次答「无法确定」，第二次答「现场PLC，共1台」但对报警仍说「无法确定」。根因是 `build_llm_context` 的缺口——① `active` 为空时完全不提报警，AI 无法确认「0 条」；② 设备段只写「在监控的设备：现场PLC」，不写台数。**这是 #12 上下文打包的具体输入**，未擅自修改（超出当前任务范围）。
0f. **#4 评测集模板已出（2026-12-10 12:25，待用户审题）**：`plc-monitor/评测集_v1.md`（10 题 + 评分规则 + 记录表）+ `plc-monitor/eval/questions.json`（机读，key_points 二维 + must_not）+ `plc-monitor/tools/eval_agent.py`（零依赖跑分，预判需人工复核，间隔 8s 避限流）。设计约束：题目自带现场事实（`/api/llm/ask` 只收 question，上下文由桥接组装，否则换时间跑结果就变）；3 条陷阱题（E04 报警码含义 / E07 改 PLC 限值 / E06 多信号归零）考"不编造"与安全红线；E10 测上下文读入，按当次快照判分（见 0g）。**未跑全量基线**（跑一次消耗 10 次 AI 额度）。

0e. **#10 对策库：初稿 33 条已入库；方式 C 已导入 3 条（2026-12-10 11:58）**：
   - 产出 `plc-monitor/对策库_初稿_13变量.md`（人读，400 行）+ `plc-monitor/kb-13v-draft.json`（机读 33 条，schema 与 `kb.json` 完全一致）。
   - 结构：13 变量 × 2–3 条 = 30 条 + 3 条组合判断（x1 多位归零判通信 / x2 故障与急停先后 / x3 报警码变但坐标不动）= **33 条**；每条四段（触发条件/先查哪里/判定标准/升级条件），最长 316 字（上限 2000）。
   - **绑定策略**：每变量第一条（01a/02a/…）为主对策，绑 `kbId`；其余靠 2-gram 命中；组合条目不绑。
   - **2-gram 命中实测 14/14 = 100%**（初版 12/14，据此把三条标题改成值班口语：05c 加「复位不掉」、11b 改「Y轴尺寸逐件偏移」、12b 改「刀补错误/撞刀风险」）。
   - **配套配置建议表**（#10 前置条件）：`FANUC_报警码` isKey=true + limitHigh=0（收益最高，补"故障位未置 1 但有报警码"的漏报）、`FANUC_程序号` limitLow=1、X/Y/Z isKey=true 但限值留空待现场行程。已如实标注两个机制限制：limitHigh 报警在持续期只触发一次（报警码 5→7 不重复报警）；程序号 0 是否表示"无程序"待确认。
   - **旧 5 条取舍**：删 kb-device-stop / kb-device-estop / kb-device-fault（被变量条目取代），保留 kb-count-stall / kb-comm-lost → 合并后 35 条（干跑验证通过）。
   - **方式 C 已执行（用户选定 12-10 11:57）**：`bridge/data/kb.json` 追加 `kb-13v-05a/06a/08a`（5→8 条）；`FANUC_故障`→05a、`FANUC_急停`→06a、`FANUC_报警码`→08a 且 `isKey=true, limitHigh=0`；两文件备份为 `*.bak-20261210-1157`。桥接已重启，WS 实测下发的变量配置与文件一致，`GET /api/kb` 返回 8 条，`test_bridge` 213 项全绿。**PLC 当前离线（192.168.1.60 读超时），limitHigh=0 的真实越限报警尚未产生**。
   - 为什么直接改文件安全：`sync-devices` 只在前端存在"桥接没有的本地设备"时才推；`live-plc-01` 两侧同 id，走"权威覆盖"分支，前端连上后会被桥接配置覆盖，不会反推旧值。
   - **入库位置修正**：草稿原放 `bridge/data/` 会被 `.gitignore` 整目录忽略，已移至 `plc-monitor/` 与文档并列。
   - 待用户确认的六件事（不编造）：MCGS标志位用途、FANUC 报警码表、X/Y/Z 实际行程、程序号编号规则、换料时各状态位正常表现、急停回路串了哪几个按钮。

0a. **清单 #7（Dify 备份）、#8（提交）、#9（wb-proxy 自启）均已完成并推送（2026-12-10 11:35）**：
   - 提交 `5f0929a` feat(bridge): 备份工具 + `GET /api/dify-backup` + 设置页提示 + `启动桥接.bat` 自启与 `--if-stale 24` + `.gitignore backups/` + SW v36（12 文件）。
   - 提交 `5d07ce0` docs: DIFY_L1L2 方案 v2.0 + 待办清单 v3 + 接力状态（9 文件）。
   - **报警残留修复不在本轮提交**：HEAD 早已包含（`5961eb0` 孪生提交时一并入库，含 `Store.close_open_alarms` 与前端 `closeOrphanAlarms`），已核对 `git show HEAD` 确认，无需重复提交。
   - 推送 `1ef421b..5d07ce0` 成功；`git ls-files plc-monitor/backups` 为空，备份确认未入库。
   - `plc-monitor/tools/backup_dify.py` 已建（零第三方依赖，`docker exec psql` 只读）。首份备份 `backups/dify/2026-12-10_1123`：3 应用 / 10 工作流版本 / 26 文件 233KB；每版本同时有 JSON（保真）与 DSL 0.7.0 YAML，YAML 全部经 Dify 自带 PyYAML 验证（8 节点主应用、3 节点护栏版）。
   - **发现 draft 未发布**：完整闭环画布有 12-09 12:36 的 draft（15522B），线上跑的是 12-07 04:19 的 v5（15330B）。
   - **Dify datasets = 0**，证实知识库未使用、本地 kb.json 为权威。
   - `启动桥接.bat` 已插入 `where docker` + `docker start wb-proxy`（幂等非阻塞，纯 ASCII/CRLF），并追加 `backup_dify.py --if-stale 24` 自动备份。
   - 桥接新增只读 `GET /api/dify-backup`；设置页新增 `#dify-backup-hint`；SW **v36**，deploy/ 已同步。
   - `.gitignore` 已加 `plc-monitor/backups/`（public 仓库）。
   - 测试：test_lib 46 ✓ / audit 14 ✓ / test_bridge 213 ✓；端点实测 200。**e2e 本轮未跑**（仅新增只读 GET 与设置文案）。
0. **智能体待办清单 v3 已定稿，共 27 项**（2026-12-10 11:20）：权威文件 `plc-monitor/智能体_待办清单.md`。相对 v2 新增「段 0 证据链前置」4 项并全部重排编号：**#1 DB20 与 devices.json 对照 / #2 独立数据源(MCGS 历史) / #3 老师傅访谈 / #4 10 条评测集**，原影子测试顺延为 #5，原 #2–#23 顺延为 #6–#27。段 0 的意义：没有 ground truth 与独立数据源，后面 22 项做完也无法证明有用。**未改产品代码，用户明确「先不做，只整理清单」。**

0d. **证据链现状实测（2026-12-10 11:16，已写入清单 v3「证据链现状」表）**：①真实 PLC = **192.168.1.60**（rack0/slot1），`data-live` 里的 192.168.1.100 是 12-07 演示残留；②PLC **当前不在线**（1.60 与 1.100 均 ping 超时），本机 192.168.1.1/24 在「以太网X」；③13 变量全部 `db:20`，偏移无重叠（bit0–5 Bool / 2,4,6 Int / 8,12,16 Real / 20 String[16] maxLen=16）；④**仅 FANUC_故障、FANUC_急停 两个 Bool 勾了 isAlarm**；⑤**13 变量 isKey 全 false、limitHigh/limitLow/stallMinutes 全空 → high/low/stall 三类报警规则目前完全无效**；⑥`MCGS心跳位` isAlarm **已为 false**（devices.json 改于 12-10 01:01），原清单 #2 降级为「你确认后勾掉」；⑦真实报警 **0 条**（356 条全为 demo-1/preview-dev，集中在 12-07 12:48–13:24 共 36 分钟）；⑧`backups/` 目录不存在；⑨`启动桥接.bat` 未传 `--data-dir`，走默认 `bridge/data`（真实配置生效，非 data-live）。
0b. **Dify 环境已实测确认（2026-12-10 10:35）**：Dify **1.20.0**、plugin_daemon **0.6.16-local**、sandbox 0.2.15、agent_backend 1.20.0；应用「现场处置助手-完整闭环」为 `advanced-chat`，**8 节点**（报警输入 > ①解析现场事实 > ②对策库检索（桥接推送）> ③对策是否命中 > ④A有对策·生成方案 / ④B无对策·如实标注 > ⑤安全过滤 > 输出处置方案），已发布版本 `2026-12-07 04:19:09`。**wb-proxy 容器处于 Exited(255) 导致全部模型调用失败，已 docker start 修复并实测返回正常**（根因见清单 #5）。
0c. **UI 路线已定（2026-12-10 11:02）**：桌面 `.lnk` 指向 `msedge_proxy.exe --app-url=http://127.0.0.1:8082/index.html`（12-09 的 dify-desktop iframe 壳，内嵌 Dify Web App）。**该壳标记废弃**，不再优化；改为自建值班台 + Dify 退后端 BFF，快捷方式待 #19 改指新前端。
1. **#1a 已完成（2026-12-10 11:48）**：用 TIA Openness MCP 从运行中的 TIA V20 导出真实 DB20 定义，块名 `数据块_1`（No.20 / Standard 布局），13 变量名称与类型全对、偏移零差异，总长 38 字节；工具 `plc-monitor/tools/export_tia_db.py`、对照表 `plc-monitor/DB20_对照表.md`。
1b. **下一步（不依赖现场）**：#6 用户确认 `MCGS心跳位` 已取消报警勾选（实测已 false）；#3 预约老师傅访谈；#5 影子测试并行观察；#10 补对策库可按 #1 已确认的变量清单开工。
2. **卡在 PLC 上电**：#1b 读 DB20 真实字节比对、#2 导出 MCGS 历史报警、#15 真机对比验证、#24 闭环统计——均需真实报警，当前真实报警为 0 条。
2. ~~MCGS 心跳位报警勾选风险~~ → **已核实解决（12-10 11:16）**：`bridge/data/devices.json` 中 `MCGS心跳位` 已为 `isAlarm: false`，仅 `FANUC_故障`/`FANUC_急停` 保留报警勾选。**PLC 侧心跳脚本（循环策略 2000ms）仍待现场操作**，心跳超时判 MCGS 离线仍属 backlog。
3. 用户双击 `启动桥接.bat` 恢复 8080，确认 App 显示「现场PLC」13 变量在线。
2. 若用户要做 L2：从阶段 0 连通性实测开始（决定插件架构路线）。
3. 若用户要发布：Cloudflare 从 `plc-monitor/deploy/` 发布（PowerShell 进程级 Bypass + 清代理），验证 `/sw.js` 返回 `plc-monitor-v34`。
4. 数字孪生工作站（V1 设计 `TWIN_DESIGN_V1.md`）仍待用户确认「扩展现有 vs 独立新项目」与现场盘点。

### 稳定约束（长期有效）

- 只读红线：绝不写 PLC；PUT/GET 已开 → 局域网任意客户端可写 → 建议网段隔离。
- Git remote：SSH 别名 `git@github.com-plc:ZHANG-52-XL/plc-monitor.git`，key `~/.ssh/id_ed25519_plc`（HTTP 代理 502 不可靠）。
- 用户流程：改代码 → 测试全绿 → commit + push → **用户确认才发布**。
- SW network-first + activate reload；`/api|/ws|/auth-check` 不缓存；每次前端发版 bump 版本（现 **v37**）。
- 桥接 Python 代码改动需重启才生效；静态文件实时。Docker GUI 必须由用户从桌面启动。
- Dify SSRF：容器→宿主机 HTTP 被拦截（403），知识库靠桥接 `<KB_JSON>` 推送；勿重新引入容器反读。
- 凭据不下发前端、不入库：`bridge/password.txt`、`dify-config.json`、`llm-config.json` 等 gitignored；Dify 管理员邮箱 `admin@plc-monitor.local`，密码不落盘。

### Active files

- `plc-monitor/bridge/bridge.py`（String 扩展 + #11 环形缓冲 + #12 上下文 + #13 抑制；13 变量真机配置在 `bridge/data/devices.json`，后者 gitignored）
- `plc-monitor/js/app.js`、`js/lib.js`、`css/style.css`、`sw.js`（v37）、`deploy/`（已同步）
- `plc-monitor/MCGS_FANUC_接入方案.md`、`FANUC信号写入DB20_方案.md`、`A12_现场操作手册.html`
- `plc-monitor/DIFY_L2_自有前端_方案.md`、`dify-desktop/`
- `AGENT_HANDOFF.md`、`.agent-handoff/*.md`

### Open questions

- Cloudflare v34 发布时间（用户确认制）。
- L2 阶段 0 是否开始（插件→桥接连通性）。
- 数字孪生：扩展现有 vs 独立项目 + 6 项现场盘点。
- MCGS 心跳脚本与机器人信号映射的现场执行结果 `UNKNOWN`。

## Recovery Summary

- 读 `AGENT_HANDOFF.md` → 本 snapshot → risks → backlog；按需读 validation / decisions / workspace / work-log。
- 当前功能状态：桥接六切片智能体 + Dify 闭环 + String 读取 + #11 趋势 + #12 上下文 + #13 抑制聚合；SW v37；真机 13 变量已验证读取。
- 全套测试最近一次：290 桥接 + 52 lib + 14 静态 = **356 项全绿**（2026-12-10，#13 后）。
- 本文件是 replace-in-place 当前状态，不要追加历史；历史见 work-log。
- 不替代源码核查。
