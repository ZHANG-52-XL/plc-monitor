# Handoff Snapshot

## Current State

- Last updated: 2026-12-09 23:30
- Workspace root: `D:\my-fitness-app`　|　Latest commit: `a89cb56`（main，local == origin/main，SSH remote）
- **当前主线：MCGS/FANUC 真机接入 + 数字孪生预研（均未进入产品代码）**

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
| 桥接 8080 | ❌ 停（agent 后台任务退出） | 用户需双击 `启动桥接.bat` 恢复；真机配置已持久化 |
| Dify 8081 | ✅ 运行（16 容器） | 画布 `http://127.0.0.1:8081/app/2ffe4d25-.../workflow` |
| wb-proxy | ✅ 已启动（20:31） | Docker 重启后需手动 start |
| Cloudflare | v31（旧） | 本地 SW v34；发布待用户确认 |

### 现场待用户执行（不在 agent 能力范围）

- **MCGS 心跳脚本配置（进行中，23:30）**：用户在电脑上用「MCGS 嵌入版组态环境」逐步操作，触摸屏当前不在线（配完需下载才生效）。已完成：①西门子驱动已存在；②实时数据库建变量 **`MCGS心跳位00`**（开关型，注意带 `00` 后缀）；③设备窗口 0001 通道「读写DB20:0.0」已绑定该变量，读写属性正确。**待做**：运行策略 → 双击固有「循环策略」→ 循环时间设 2000ms → 新增策略行 → 拖入「脚本程序」构件 → 写 `MCGS心跳位00 = NOT MCGS心跳位00`（变量名必须带00）→ 编译下载到触摸屏 → TIA 监控表看 DBX0.0 每 2 秒闪烁。Agent 正逐步引导，用户每步发截图确认。
- 机器人信号写入 DB20（选定通信方式 + 现场 I/O 地址后，agent 可写具体 MOVE 程序段）
- Dify 密码已由用户找到（未记入任何文件，正确做法）
- **推送待办**：handoff 修复 commit `50342f8` 未推送（SSH 22 端口被重置），本地 ahead 1；网络恢复后 `git push`。

### Immediate next actions

0. **续接 MCGS 心跳配置（用户正在逐步操作，下一步是写脚本）**：见上节进度。用户发来脚本截图后确认 `MCGS心跳位00 = NOT MCGS心跳位00` 与循环 2000ms，再指导下载验证。
1. 用户双击 `启动桥接.bat` 恢复 8080，确认 App 显示「现场PLC」13 变量在线。
2. 若用户要做 L2：从阶段 0 连通性实测开始（决定插件架构路线）。
3. 若用户要发布：Cloudflare 从 `plc-monitor/deploy/` 发布（PowerShell 进程级 Bypass + 清代理），验证 `/sw.js` 返回 `plc-monitor-v34`。
4. 数字孪生工作站（V1 设计 `TWIN_DESIGN_V1.md`）仍待用户确认「扩展现有 vs 独立新项目」与现场盘点。

### 稳定约束（长期有效）

- 只读红线：绝不写 PLC；PUT/GET 已开 → 局域网任意客户端可写 → 建议网段隔离。
- Git remote：SSH 别名 `git@github.com-plc:ZHANG-52-XL/plc-monitor.git`，key `~/.ssh/id_ed25519_plc`（HTTP 代理 502 不可靠）。
- 用户流程：改代码 → 测试全绿 → commit + push → **用户确认才发布**。
- SW network-first + activate reload；`/api|/ws|/auth-check` 不缓存；每次前端发版 bump 版本（现 v34）。
- 桥接 Python 代码改动需重启才生效；静态文件实时。Docker GUI 必须由用户从桌面启动。
- Dify SSRF：容器→宿主机 HTTP 被拦截（403），知识库靠桥接 `<KB_JSON>` 推送；勿重新引入容器反读。
- 凭据不下发前端、不入库：`bridge/password.txt`、`dify-config.json`、`llm-config.json` 等 gitignored；Dify 管理员邮箱 `admin@plc-monitor.local`，密码不落盘。

### Active files

- `plc-monitor/bridge/bridge.py`（String 扩展 + 13 变量真机配置在 `bridge/data/devices.json`，后者 gitignored）
- `plc-monitor/js/app.js`、`js/lib.js`、`sw.js`、`deploy/`（SW v34 已同步）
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
- 当前功能状态：桥接六切片智能体 + Dify 闭环 + String 读取；SW v34；真机 13 变量已验证读取。
- 全套测试最近一次：433 项全绿（2026-12-09，String 扩展后）。
- 本文件是 replace-in-place 当前状态，不要追加历史；历史见 work-log。
- 不替代源码核查。
