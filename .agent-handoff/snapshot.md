# Handoff Snapshot

## Current State

- Last updated: 2026-12-10 22:32（换号后只读复检：服务已停 + 网卡错位）
- Workspace root: `D:\my-fitness-app`（git main，local == origin/main，SSH remote `github.com-plc`）
- Current objective: 真机验证。现场网段已改为 **192.168.0.0/24**（PLC `192.168.0.60`、MCGS 屏 `192.168.0.61`、本机 `192.168.0.30/24`）。桥接已改 IP 并重启（PID 4364），`MCGS心跳位` 正在翻转 → **MCGS→DB20 写入已建立**；但 12 个 FANUC 相关变量仍全 0（FANUC 侧未写入 / 机床未就绪），因此报警链路仍无法用真实信号验证。
- Current status: 遗留项 A 已完成（启动横幅全地址，commit `ab067e4`）；测试 369 桥接 + 52 lib + 14 静态 + 183 e2e 全绿；SW v37 已于 12-10 16:20 发布 Cloudflare。真机侧：`以太网` Up/100Mbps；`ping 192.168.0.60` 3/3 通（1–8ms）、`ping 192.168.0.61` 3/3 通；18:04:15 桥接重启后无 `读取失败`，`/api/history` 的 13 变量全部解析，`MCGS心跳位` 前 10 分钟翻转 6 次（证明 MCGS 在写 DB20），其余 12 项为 0。`devices.json` 已备份为 `devices.json.bak-20261210-1803`。
- Blockers: ⓪ **网卡错位（2026-12-10 22:32 新发现，真机验证的总前置）**：网线实际插在 `以太网 2`（InterfaceIndex 9，100 Mbps Up，DHCP 已启用但该段无 DHCP 服务器 → 只有 `169.254.187.186` 链路本地地址），而静态 IP `192.168.0.30/24` 配在 `以太网`（Index 20，Disconnected / 0 bps）。因此 `ping 192.168.0.60` 不通、ARP 表无 192.168.0.x。修复二选一：把静态 IP 迁到 `以太网 2`，或把网线插回 `以太网` 网口（需用户确认后由用户操作，属网络配置变更）。① FANUC→DB20 通信未建立（12 个 FANUC 变量全 0，需现场确认机床状态与通信方式）；② 真机急停链路（根因抑制、TTS 只播 1 条、Dify 只调 1 次）因此只能等 FANUC 有数据后验证；③ 越限报警可用临时阈值验证（需用户点头改 `devices.json`，先备份）。Cloudflare v37 已发布（线上 app.js/lib.js 与源码 md5 一致）。

- Immediate next actions:
  - ⓪ 用户现场处理网卡错位（静态 IP 迁到 `以太网 2` 或把线插回 `以太网`），然后 `ping 192.168.0.60` 复验
  - 起服务：Docker Desktop → `docker start wb-proxy` → 双击 `plc-monitor\启动桥接.bat` → 看横幅六行 + 判活三件套
  - 现场确认 FANUC 侧为什么没往 DB20 写：机床是否上电/进就绪、FANUC 与 PLC 的通信方式（PROFINET / EtherNet-IP / FOCAS / 硬接线）、是否有程序在运行
  - FANUC 有数据后：越限报警（优先）与急停根因抑制（需 `FANUC_急停=1`）逐项验证
  - 若要提前验报警链路：临时把某变量阈值改成必然越限（改 `devices.json`，先备份，需用户点头）

- Active files:
  - `plc-monitor/bridge/bridge.py`：#13 抑制/合并/聚合 + #12 上下文 + #11 环形缓冲 + 启动横幅地址清单（`_ip_kind`/`_ipconfig_ips`/`same_subnet`/`address_plan`）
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

## 2026-12-10 遗留项 A：启动横幅列出全部可用地址（commit ab067e4）

- **动机**：现场把网段从 `192.168.1.x` 改到 `192.168.0.x` 后，横幅只打 `local_ip()`（默认路由出口 = 手机热点 `172.20.10.4`），值班照填打不开。经验总结 §6.1 的改进方向，本次落地。
- **实现**：`_ip_kind`（lan/tailscale/linklocal/loopback/other，Tailscale 按 `100.64/10` 识别）、`_parse_ipconfig`（正则容忍中英文与 GBK 字节，按 latin-1 透传避免汉字撑长间距漏行）、`_ipconfig_ips`（Windows 兜底枚举）、`local_addresses`、`same_subnet`、`address_plan`（排序：与 PLC 同网段 → 局域网 → Tailscale → 链路本地）。
- **关键判断**：**不用 UDP connect 测 PLC 可达性**。有默认路由时 `connect` 必然"成功"并返回上网网卡地址，PLC 掉了也报通——第一版就这么误判过，已改 `same_subnet`（/24）后测试修正。
- **横幅效果（当前真实状态）**：`手机浏览器打开 http://172.20.10.4:8080（局域网 · 与 PLC 不同网段，只能本网段设备打开）` + 逐行列出 Tailscale 与 `169.254` 链路本地（标注不可访问）+ warning「没有一块已配 IP 的网卡与 PLC（192.168.0.60）同网段」——正好把 ⓪ 号阻塞显性化。
- **测试**：新增 `test_address_plan` 15 项；桥接 354→369 全绿。
- **生效方式**：bridge.py 改动，下次启动 `启动桥接.bat` 时生效（当前 8080 未运行）。
- **已知瑕疵**：`ipconfig` 不输出【已断开】网卡的 IP，所以 `192.168.0.30`（配在 Disconnected 的 `以太网` 上）不会出现在清单里——这是期望行为（断开的网卡地址本来不可用），但也意味着横幅无法提示"你有正确的 IP，只是网卡没连上"。

## 2026-12-10 #14 提示词（等用户粘贴 Dify）

- `提示词_#14_v1.md`：④A/④B 两个 LLM 节点 system 全文，固定五行「判断 / 排除 / 处置 / 升级 / 提醒」；依据三选一 `[依据: 变量=值]`、`[对策库: 标题]`、`[推测]`；「排除」必须两条不同可能各带依据；信息不足用「无法判断 + 需要」；**只给反例不给正例**（正例会被照抄成标准答案）。
- **补掉原提示词缺口**：老版要求「末尾附上固定安全提醒」但这段文字从未定义（节点 ⑧ 只输出 `safe_answer`），模型每次自己编。已写死一行文案。
- 字数 250→300（依据行占位），temperature 保持 0.3（降到 0 会让两条排除写成同义重复）。
- **兜底通道已同步**：`LLM_SYSTEM_PROMPT` 同款结构 + A/B 问题分流（报警走五段、查询走一行事实），因为兜底同时服务自由问答，硬套五段会把"产量多少"写成排故方案。
- `TTSAnnouncer.speak_advice` 播报前剥掉方括号标签（否则 SAPI 会念"左方括号 依据 冒号"）。
- **已实测兜底两分支**（2 次额度，`llm-usage.json` ok=4）：报警类问题五行齐备、每行带依据、报警码 401 只陈述数值不给含义；查询类「现在有几条报警」只回一行事实，未套排故模板。

## 接手第一步（换会话 / 换账号都从这里开始）

- **项目**：`plc-monitor` —— 西门子 S7-1200 只读监控 PWA（`plc-monitor/`）+ Python 桥接（`bridge/bridge.py`）+ 本地 Dify 智能体（8081，报警处置方案）。
- **目录**：必须用 `D://my-fitness-app` 打开。换目录会导致 `.agent-handoff/` 与 `.workbuddy/memory/` 找不到，等于失忆。
- **跑起来**：双击 `plc-monitor\启动桥接.bat`（崩溃 5 秒自重启）；手机开 `http://<电脑IP>:8080`。
- **切换账号时（2026-12-10 22:20）**：桥接 8080 与 Docker/Dify 8081 **均已停止**（Docker Desktop 未运行，日志最后活动 21:04）。新会话先启动 **Docker Desktop**，再双击 `启动桥接.bat`；bat 会自动拉起 wb-proxy 与 Dify 备份。二者与 WorkBuddy 账号无关，但换号期间不会被自动启动。
- **红线**：绝不写 PLC（纯只读）；不加登录/云同步/外网暴露；发布上线与改生产配置必须用户确认；测试全绿才提交。
- **读哪里**：本快照 → `backlog.md`（待办与优先级）→ `validation.md`（最近验证过的命令与结果）→ `risks.md`（踩过的坑）→ `decisions.md`（为什么这么定）。
- **当前一句话**：Dify v7 已发布并端到端验证（命中对策库并引用条目）；#27 实测「代码节点够不到桥接、插件可通」；#4 基线人工 20/20（兜底通道）；桥接由 bat 托管；PLC 因网线未接不可达（`以太网` Disconnected）。

### 换 WorkBuddy 账号的影响面（2026-12-10 核实）

| 项 | 换号后 | 说明 |
|---|---|---|
| 代码 / 测试 / git | ✅ 不受影响 | 都在 `D://my-fitness-app`，SSH 别名 `github.com-plc` |
| 桥接 / 报警 / 对策库 / TTS / 备份 | ✅ 不受影响 | 本机文件 + 进程，与账号无关 |
| Dify 智能体主路（8081） | ✅ 不受影响 | 模型 Key 配在本地 Dify 容器里 |
| Tailscale 远程 | ✅ 不受影响 | 本机客户端登录态 |
| **AI 兜底通道** | ⚠️ 可能失效 | `LLM_DEFAULT_KEY` 是**旧账号**个人工作台应用的 publishable key；换号后大概率 401 → 兜底无方案（Dify 成功时不影响） |
| **Cloudflare 发布** | ⚠️ 需重新登录 | wrangler OAuth 属旧账号 |
| 本会话上下文 | ❌ 丢失 | 全靠本目录 handoff 与 `.workbuddy/memory/` |
| 用户级长期记忆 | ❌ 新账号为空 | 存在旧账号 `C://Users//XZL//.workbuddy//user-*-personal//`，不随账号迁移 |

**换号后恢复兜底**：在新账号里建一个工作台应用，取 publishable key，写入 `bridge/llm-config.json`：
`{"enabled": true, "endpoint": "https://<新应用域名>", "origin": "https://<同域名>", "publishableKey": "wbpk_..."}`，重启桥接。

## Runtime

| 服务 | 状态 | 备注 |
|---|---|---|
| 桥接 8080 | ❌ **已停止**（2026-12-10 22:32 实测无监听；现有 python 进程仅 blender-mcp） | 改 bridge.py 必须重启才生效；现由 `启动桥接.bat` 托管，崩溃 5 秒后自动重启 |
| Dify 8081 | ❌ **已停止**（Docker Desktop 未运行，npipe 不可达） | 启动后必须 `docker start wb-proxy`，否则模型调用报 `Failed to resolve 'wb-proxy'` |
| Cloudflare | **v37（2026-12-10 16:20 发布）** | `plc-monitor.pages.dev`；发布流程：进程级 Bypass + 清代理变量 + wrangler deploy |
| PLC 192.168.0.60 | ❌ 离线（ping False，ARP 无 192.168.0.x） | 见 Blockers ⓪：网线在 `以太网 2`，静态 IP 配在 `以太网` |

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
- 数字孪生（`TWIN_DESIGN_V1.md`）扩展 vs 独立项目仍未定。

## Recovery Summary

- 读本文件 → `risks.md` → `backlog.md`；细节看 `work-log.md` / `validation.md` / `decisions.md`。
- 历史（12-10 之前的报警残留修复、Dify 闭环、String 扩展、真机验证）已归档到 `archive/snapshot-2026-12-10-1335-full.md`。
- 当前功能：桥接六切片智能体 + Dify 闭环 + String 读取 + #11 趋势 + #12 上下文 + #13 抑制聚合。
- 最近一次全套测试：**369 桥接 + 52 lib + 14 静态 + 183 e2e**，全部通过（2026-12-10 22:55，横幅改动后）。注意历史上记的是 e2e 192，本次实测 183 且 0 失败、e2e 无 skip 分支——差额早于本次改动，基线数字待下次改动时重新登记。
- 本文件是 replace-in-place 当前状态，追加历史请写 `work-log.md`；内容不替代源码核查。
