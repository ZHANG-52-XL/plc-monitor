# Handoff Snapshot

## Current State

- Last updated: 2026-12-10 13:36
- Workspace root: `D:\my-fitness-app`（git main，local == origin/main，SSH remote `github.com-plc`）
- Current objective: 智能体清单 #13（报警抑制 / 根因聚合）已交付并验证；现在等 PLC 上电做真机验证，再决定 #14（推理结构提示词）与是否发布 Cloudflare。
- Current status: #13 两次提交 `ee9b7b8`（桥接+前端+测试）+ `68d90b9`（前端复活/释放修复）已推送；SW v37，deploy/ 已同步。测试：test_bridge 290、test_lib 52、audit_static 14、e2e 192 全绿。桥接 8080 运行中（PID 29300，13:20 重启，已加载 #13）。
- Blockers: PLC `192.168.1.60` 离线 → 真实越限/急停链路、"急停时 Dify 只调 1 次" 只能靠逻辑推理，无法实测；Cloudflare 线上仍 v31，发布需用户确认。

- Immediate next actions:
  - PLC 上电后：按下急停，看报警页是否「1 条根因 + 2 条已抑制」、TTS 只播 1 条、`llm-usage.json` 只 +1
  - PLC 上电后：核对 `/api/history/live-plc-01?minutes=10` 的 `points` 是否随采样增长、X/Y/Z 趋势是否符合实际加工
  - 用户决定是否继续 #14（推理结构提示词）或跑全量基线评测（10 次 AI 额度）
  - 用户确认后才发布 Cloudflare（流程见下行）
  - 长期运行改双击 `启动桥接.bat`（当前实例是 agent 后台任务，会话结束可能被回收）

- Active files:
  - `plc-monitor/bridge/bridge.py`：#13 抑制/合并/聚合 + #12 上下文 + #11 环形缓冲
  - `plc-monitor/js/app.js`、`js/lib.js`、`css/style.css`、`sw.js`（v37）、`deploy/`（已同步）
  - `plc-monitor/tests/test_bridge.py`、`tests/test_lib.test.cjs`、`tests/e2e/test_app.py`
  - `plc-monitor/智能体_待办清单.md`（#13 已标完成）
  - `plc-monitor/bridge/data/devices.json`（gitignored，真机 13 变量 + 抑制配置）

## 2026-12-10 #13 交付内容（报警抑制 / 根因聚合）

- **根因抑制**：变量配 `rootCause` / `suppressedBy`；根因活动期间连带报警标 `suppressed/rootAlarmId`，不播报、不调智能体，前端折叠在根因卡下。记录照常落盘（不是删除）。
- **根因恢复自动提升**：`release_suppressed()` 清抑制标记 + 写 `promotedAt`，按独立报警重新广播、播报、生成方案。
- **重触发合并**：同 `(设备,变量,kind)` 恢复后 60 秒内再触发 → 复用原记录（`repeatCount+1`、`lastTriggeredAt`、`mergedAt`），卡片只刷新读数，不重复调 AI。
- **接口**：`GET /api/alarms/aggregate?deviceId=`（只读，`aggregate_active_alarms`）；前端 `Lib.aggregateAlarms` 同口径。
- **前端**：报警页进行中按根因分组（根因标「根因」、连带缩进弱化 + 「已抑制 · 根因 X」「反复 N 次」）；设备编辑器新增「根因」勾选与「抑制于」下拉。
- **上下文**：`build_llm_context` 写入抑制条数、被谁抑制、反复次数、根因变量。
- **真机配置**：`FANUC_急停`=根因，`FANUC_故障`/`FANUC_报警码`=抑制于急停（备份 `devices.json.bak-20261210-1312`）。
- **刻意偏离清单**：清单原写「按严重度自动选根因」，实际改为显式配置——自动压制会误隐藏独立故障（气压低与过热 30 秒内先后触发是两个问题）。
- **e2e 抓到的真 bug**：`mergeAlarmRecord` 未处理「桥接复活同一记录」，合并后卡片永远停在「已恢复」（T5 超时）。已修：复活时清 `restoredAt/restoredReason`，同步 `repeatCount/lastTriggeredAt/mergedAt/value` 与抑制字段。
- **语义变化**：`test_always_on_alarm` 与 e2e T9 改按 `lastTriggeredAt` 判定（合并会让 `triggeredAt` 留在窗口外），断言意图不变。

## Runtime

| 服务 | 状态 | 备注 |
|---|---|---|
| 桥接 8080 | ✅ 运行（PID 29300，13:20 启动） | 改了 bridge.py 必须重启才生效；会话结束可能回收，生产用 `启动桥接.bat` |
| Dify 8081 | ✅ 运行（16 容器） | Docker 重启后必须 `docker start wb-proxy`，否则模型调用报 `Failed to resolve 'wb-proxy'` |
| Cloudflare | v31（旧） | 本地 SW v37；发布走 PowerShell 进程级 Bypass + 清代理 |
| PLC 192.168.1.60 | ❌ 离线 | 真机配置已在 devices.json 持久化，上电即恢复监控 |

## Stable constraints

- 只读红线：绝不写 PLC；PLC 侧 PUT/GET 已开 → 局域网任意 snap7 客户端可写 → 建议网段隔离。
- 流程：改代码 → 测试全绿 → commit + push → **用户确认才发布**。
- SW：network-first + activate 后 reload；`/api|/ws|/auth-check` 不缓存；每次前端改动 bump 版本（现 v37）并同步 `deploy/`。
- 前端改动后必须 `cp js/*.js css/*.css deploy/...`，否则 `audit_static` 失败。
- 凭据不入库：`bridge/password.txt`、`dify-config.json`、`llm-config.json`、`bridge/data/` 均 gitignored。
- 直接写 `devices.json` 需谨慎：依赖前端 IndexedDB 同 id 覆盖分支；新增设备应走 WS `config`。
- e2e 整轮跑会在 T24 前被沙箱「单轮批量删除 >50 文件」拦截（每个桥接启动都 rmtree 一个 tmp 目录）；T24 可单独跑。

## Open questions

- 抑制粒度是否够用：只有「一个变量一个根因」；一线是否需要「一条根因抑制多个变量族」或按时间窗自动归组？
- 60 秒合并窗口是否符合现场对「同一次故障」的直觉（常量 `MERGE_WINDOW_MS` 可调，改小=留痕更细）。
- 是否继续 #14 提示词结构化（结论标依据、先列排除项）。
- Cloudflare v37 发布时间；数字孪生（`TWIN_DESIGN_V1.md`）扩展 vs 独立项目仍未定。

## Recovery Summary

- 读本文件 → `risks.md` → `backlog.md`；细节看 `work-log.md` / `validation.md` / `decisions.md`。
- 历史（12-10 之前的报警残留修复、Dify 闭环、String 扩展、真机验证）已归档到 `archive/snapshot-2026-12-10-1335-full.md`。
- 当前功能：桥接六切片智能体 + Dify 闭环 + String 读取 + #11 趋势 + #12 上下文 + #13 抑制聚合。
- 最近一次全套测试：290 桥接 + 52 lib + 14 静态 + 192 e2e，全部通过（2026-12-10）。
- 本文件是 replace-in-place 当前状态，追加历史请写 `work-log.md`；内容不替代源码核查。
