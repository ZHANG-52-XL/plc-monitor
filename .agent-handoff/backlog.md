# Task Backlog

- [x] **#13 报警抑制 / 根因聚合 — COMPLETE 2026-12-10**：显式 `rootCause` / `suppressedBy` 抑制（连带不播报、不调智能体，前端折叠）+ 根因恢复自动提升 + 60 秒重触发合并（`repeatCount`，不重复调 AI）+ `GET /api/alarms/aggregate` + 设备编辑器两个新控件；真机已配「急停为根因，故障/报警码抑制于急停」。test_bridge 290 / test_lib 52 / audit 14 全绿。**待真机确认**：① 急停按下时 Dify 是否只被调 1 次（PLC 离线未实测）；② 连带卡折叠在 iPad 横屏上的可读性；③ 60 秒窗口是否符合现场对「同一次故障」的直觉（可改常量 `MERGE_WINDOW_MS`）。
- [x] **#14 推理结构提示词 — 提示词已交付 2026-12-10（Dify 两处待用户粘贴）**：`提示词_#14_v1.md` 给出 ④A/④B 的 system 全文（五行格式 + 依据三选一 + 4 条反例 + 信息不足格式），并补掉原提示词里「要求附固定安全提醒但从未定义」的缺口；兜底 `LLM_SYSTEM_PROMPT` 已同步并加 A/B 问题分流，TTS 播报剥离方括号标签。test_bridge 296 全绿。**待办**：⓪ **先粘 ①② 节点补丁**（`dify_nodes/node1-facts.py`、`node2-kb-match.py`）—— 实测这两个节点让对策库一条都进不了模型（① 写死 MPa、② 硬编码「气压低」且恒 kb_hit=yes），不先修它们，提示词写得再好也拿不到对策内容；① 用户粘贴到 Dify ④A/④B（**④B 已改六行，需重粘**）—— **导出/校验脚本已就绪**：`python plc-monitor/tools/prompt_14.py --save` 导出两段 txt，粘完可用 `--diff 4A 粘回来的.txt` 核对是否一致；② 粘贴后按文档 §四 的 5 条自检跑一遍（需 2–5 次 AI 额度）；② 观察真实报警下「排除」两条是否真的不同义；③ 若模型仍爱写空话，把反例再加 1 条「只写'检查线路'不写检查哪个点」。
- [ ] **#12 报警上下文打包 — COMPLETE 2026-12-10**：`build_llm_context` 六节 + `build_alarm_question` 带快照/趋势/24h 次数；E10 实测 2/2；test_bridge 262 全绿。**待真机确认**：PLC 上电后趋势段是否出现真实 X/Y/Z 数值漂移（当前离线只有「无采样数据」一行），以及 Dify 收到 600 字上限截断后的回答质量。
- [ ] **#11 环形缓冲 — COMPLETE 2026-12-10**：`HistoryStore` 已接入 `Monitor`，数值 1800 点 / Bool 300 变化点 / 文本 50 变化点，不落盘；`GET /api/history/{deviceId}?minutes=10` 可核对。test_bridge 241 全绿。**待真机确认**：PLC 上电后看 `points` 是否随采样增长、X/Y/Z 趋势是否符合实际加工。
- [ ] **#4 评测集 — E10 动态判分 + 消耗统计已实现 2026-12-10，待跑全量基线**：`评测集_v1.md`（10 题 / 20 分 / 编造红线独立计数）+ `eval/questions.json`（v1.1）+ `tools/eval_agent.py`（提问前抓 WS 快照，动态题无快照则跳过预判；跑前后报消耗差值）。**已定**：E10 按当次实际状态判，不做固定答案。**待办**：① 用户确认 E01/E02 合格线是否符合现场习惯；② 是否用真实高发故障替换偏理论的题；③ `python tools/eval_agent.py` 跑全量基线（10 次 AI 额度）并存档，作为 #11–#14 前后对比基准。**已知**：E10 两次单跑为 0/2 与 1/2，缺口在 `build_llm_context`（不写台数、0 报警时完全不提报警），修复属 #12。**剩余额度查不到**（服务端数据），只有本机计数 `bridge/data/llm-usage.json`。
- [ ] **#10 对策库 — 方式 C 已生效 2026-12-10**：已导入 `kb-13v-05a/06a/08a` 并绑定 3 个变量，`FANUC_报警码` 已开 `isKey + limitHigh=0`（kb.json 5→8 条）。**待办**：① PLC 上电后用真实非零报警码验证「报警→对策」链路（当前 PLC 离线，未验证）；② 观察 1–3 天判断是否全量导剩余 30 条；③ 六项现场事实仍未确认（FANUC 报警码表、X/Y/Z 行程、MCGS标志位用途、程序号编号规则、换料时状态位表现、急停回路串接清单）。
- [x] **A12 真机 S7-1200 连接验证 — COMPLETE 2026-12-09**：PLC 192.168.1.60，DB20 已下载，snap7 直读 + 桥接 13 变量 WS 广播全部 PASS。真机设备 `live-plc-01` 已持久化。用户侧执行，agent 未远程操作 PLC。
- [x] **MCGS/FANUC 方案与现场 DB 结构 — COMPLETE 2026-12-09**：`MCGS_FANUC_接入方案.md` + `FANUC信号写入DB20_方案.md` + DB20 实际 13 变量表已确认（优化访问未勾选）。路径 C（先方案后编码）已交付。
- [x] **String 类型扩展 — COMPLETE 2026-12-09**：桥接可读 String，MCGS_版本号可读取；SW v34；433 项全绿。commit `6505e27`。
- [x] **Dify 桌面端方案 A — COMPLETE 2026-12-09**：`dify-desktop/` PWA 包装，Edge 打开供安装。commit `5bb8449`。
- [x] **Dify 8节点 Chatflow + 桥接闭环 + Obsidian 整理 — COMPLETE 2026-12-07~09**。

- [ ] **现场信号接入（用户侧，进行中）**：MCGS 心跳——变量 `MCGS心跳位00` 已建、0001 通道「读写DB20:0.0」已绑定；**待写循环策略脚本 `MCGS心跳位00 = NOT MCGS心跳位00`（2000ms）并下载到触摸屏**。机器人信号写入 DB20 待用户定通信方式 A/B/C + 实际 I/O 地址。当前 DB20 全 0 是因信号未接入，非故障。
- [ ] **L2 自定义工具 + 自有前端**（用户 2026-12-08 选定）：方案 `DIFY_L2_自有前端_方案.md` 已交付（commit `5b07dba`），**未写代码**。第一步=阶段0 插件→桥接连通性实测（Dify SSRF 风险决定路线 1/2）；需加 GET `/api/agent/snapshot`；3 只读工具；6 阶段可停。
- [ ] **Publish Cloudflare v34**（本地 SW 已 v34，线上仍 v31）：用户确认制。发布流程=同步 deploy/（已同步）→ PowerShell 进程级 Bypass + 清代理 → wrangler pages deploy → 验证 `/sw.js` 返回 `plc-monitor-v34`。
- [ ] **数字孪生工作站（V1 设计已交付）**：`TWIN_DESIGN_V1.md` + Blender GLB 模型 `models/cell.glb`（20 契约节点已验证）。待用户确认「扩展现有 plc-monitor vs 独立项目」+ 6 项现场盘点（机器人选件/CNC FOCAS/PLC 型号/视觉结果来源/小车固定/PLC 变量表）。范围：运维监控、手机LAN、常开工控机、3D 为状态镜像非位姿回放。
- [ ] **下一版排队项**（2026-12-07 用户确认）：报警微信/邮件通知（桥接侧）+ MCGS 心跳位监控——排在闭环后，MCGS 心跳脚本现场配置是本项前置。
- [ ] **Dify 运维**：每次 Docker 重启后必须 `docker start wb-proxy`，否则模型调用报 `Failed to resolve 'wb-proxy'`。建议向用户提议做成启动脚本一步化（未确认）。
- [ ] Parked branch `feature/wf-view`（旧静态工作流图）— 已被 `wf-preview-v2.html` 取代；清理需用户确认。

## Backlog Guidelines

- Keep tasks actionable.
- Remove completed or obsolete items.
- Link items to risks, decisions, or files when useful.
