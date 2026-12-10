# Dify L1 + L2 合并实施方案（v2.0）

> 日期：2026-12-10　|　取代：`DIFY_L2_自有前端_方案.md` v1.0（2026-12-09）
> 目标：让 Dify 智能体**能主动查现场实时数据**（L1 插件），并把**思考过程流式回传**到自有前端（L2 集成）。
> 硬约束：绝不写 PLC；数据必须真实、注明来源、不编造；凭据只留桥接侧；每阶段可停。

---

## 0. 术语对齐（避免与上一轮沟通混淆）

上一轮对话里我按「改造深度」把插件叫 L1、把 API 集成叫 L2；仓库里 v1.0 文档把两者合称「L2」。
本方案统一改用**阶段号**，映射如下：

| 本方案 | 内容 | 上一轮说法 |
|---|---|---|
| **P1** | Dify 工具插件（读现场数据） | L1 |
| **P2** | 桥接流式改造 + 前端轨迹/溯源 | L2 |
| P0 | 连通性与协议实测 | —（新增） |

---

## 1. 目标与边界

### 1.1 要做的

1. **P1**：三个只读工具插件，让 Chatflow 能主动问桥接「现在什么状态」「最近报了什么」「对策库怎么说」。
2. **P2**：把 Dify 的 `node_started / node_finished` 事件转成前端轨迹条，把 `message` 事件转成逐字输出——**复用已上线的思考轨迹 UI**，不重写前端。
3. 回答下方显示**数据来源**（桥接快照 @ 时间戳 / 对策库命中条目），落实「注明来源」红线。

### 1.2 明确不做

- 不改 Dify 核心源码（不 fork `api/` `web/`）
- 不改品牌、不动 Dify 前端 LOGO（协议第二条）
- 不写 PLC、不加任何写操作工具
- 不做多租户 / 对外 SaaS
- 报警自动触发链路**保持 blocking**（见 §2 理由）

---

## 2. 三条数据通道（总览）

```
① 报警自动触发（后台，无人观察）
   报警 → 桥接 dify_call_sync(blocking) → advice 落盘 → TTS 播报
   ▶ 不改造。保命链路要最简，流式只增加断连风险。

② 面板问答（有人看，P2 新增）
   前端 → 桥接 POST /api/agent/ask (Accept: text/event-stream)
        → 桥接 dify_call_stream(streaming) → 逐帧 SSE 转发
        → 前端：轨迹条 + 逐字回答 + 数据来源

③ 工具查询（Dify 内部，P1 新增）
   Dify 工具节点 → 插件 → GET /api/agent/snapshot?token=...
   ▶ 只读、口令鉴权、5s 超时；依赖阶段 0 的 SSRF 实测结果
```

**关键取舍**：报警路径不流式。后台没有观察者，流式唯一收益是"日志更细"，代价是长连接管理 + 断连兜底复杂度。面板路径有人看，才值得流式。

---

## 3. 阶段 0：连通性与协议实测（决策点，不改产品代码）

这一阶段只回答两个问题，1 小时内可出结论。

### 3.1 问题一：插件能不能 HTTP 到桥接？（决定架构路线）

已验证事实（2026-12-07）：**Code 沙箱的 HTTP 被 Squid SSRF 代理拦截**（`172.21.0.1:8080` 返回 403，请求不到桥接）。插件走 `dify_plugin` Python 运行时，**是否同样受限未实测**。

| 结果 | 路线 | 后续做法 |
|---|---|---|
| 通 | **路线 2：插件主动拉** | 按本方案 P1 正常做 |
| 不通 | **路线 1：桥接推送** | 插件降级为「解析桥接随 query 推来的快照」，实时性差一档，但功能可用 |

**实测方法**：先在桥接加一个**零数据**端点 `GET /api/agent/health`（只返回 `{"ok":true,"ts":...}`，不泄露任何现场数据），用最小 tool 插件 ping 它。通了再谈数据，避免为测试先开口子。

### 3.2 问题二：streaming 的真实事件序列长什么样？

必须拿到真实样本再写解析器，不能照文档猜。

**已核实的字段坑（重要）**：现网 `dify_call_sync` 传的是 `"stream": False`，但 **Dify 的字段名是 `response_mode`（`streaming`/`blocking`），且省略时默认 blocking**。所以 `stream` 是个无效字段，现在能拿到 JSON 是因为默认值恰好是 blocking。改造时**必须显式传 `response_mode: "streaming"`**，否则拿到的还是阻塞响应。

实测要记录：`workflow_started / node_started / node_finished / message / workflow_finished / message_end` 的**真实字段路径**（尤其 `node_finished.data.execution_metadata.elapsed_time`、`workflow_finished.data.total_tokens`），存成 `tests/fixtures/dify_stream_*.sse` 当解析器测试夹具。

**产出**：`dify-stream-probe.md`（事件样本 + 结论 + 走的哪条路线）。

---

## 4. 阶段 1：桥接改造（P2 主体）

### 4.1 只读快照 API

```
GET /api/agent/health     → {"ok":true,"ts":...}                        （阶段 0 用）
GET /api/agent/snapshot?token=...  → 现场快照（见下）
```

```json
{
  "ok": true, "ts": 1796...,
  "devices": [{"id":"live-plc-01","name":"现场PLC","online":true,"plcError":null,
               "values":{"MCGS心跳位":0,"温度":23.5}}],
  "activeAlarms": [{"id":"...","name":"急停报警","deviceName":"现场PLC",
                    "kind":"bool","triggeredAt":...,"adviceRound":2}],
  "alarmCount24h": 7, "kbCount": 5
}
```

实现要点：
- 复用现有 `token_ok(request)`（与 `/api/kb` 同口径），**未配置口令时按现有策略**（只读放行或 401，与 `/api/kb` 保持一致，不新开特例）
- 数据全部取自 `monitor.store` / 现有状态缓存，**不触发额外 PLC 轮询**
- 只返回白名单字段，**绝不含口令、API Key、Dify 凭据**
- 无设备/无报警 → 空数组，不编造

### 4.2 流式调用（新增，与 `dify_call_sync` 并存）

```python
def parse_dify_sse(raw) -> list[dict]      # 纯函数，可注入文本，零网络
def dify_call_stream(cfg, question, user, conversation_id="", kb_items=None)
    # 生成器，逐条 yield ("trace", {...}) / ("delta", text)
    # 与 llm_call_stream 同款：按 \n\n 切帧，半帧留缓冲
```

`dify_call_sync` **原样保留**，供报警自动触发链路使用（见 §2）。

### 4.3 事件映射表（Dify → 前端帧）

前端已有一套帧协议（`_llm_ask_sse` 在用），**不新增协议，只做映射**：

| Dify 事件 | 前端帧 | 说明 |
|---|---|---|
| `workflow_started` | `step` running「工作流启动」 | 可选，样本多则省略 |
| `node_started`（`title`=知识检索） | `step` running「检索对策库」 | label 取节点 title |
| `node_started`（`node_type`=tool） | `step` running「查询现场数据」 | **P1 插件调用就显示在这** |
| `node_finished` | `step` done + `ms`（`elapsed_time`）+ 输出摘要 | 摘要取真实输出，无输出就写「完成」 |
| `message` / `agent_message` | `delta` + `text`（`answer` 字段） | 逐字输出 |
| `workflow_finished` | `step` done「生成完成」+ tokens | 来自 `total_tokens` |
| `error` | `error` + `end` | 如实转述，不吞 |
| `ping` | 忽略 | — |

新增一种帧，仅此一种：`{"type":"source","items":[{"kind":"snapshot","ts":...},{"kind":"kb","title":"..."}]}` —— 前端在回答下方渲染「数据来源」。

### 4.4 端点协商（保持向后兼容）

`POST /api/agent/ask`（现有）加 Accept 判断，与 `llm_ask_handler` 完全同构：

```
Accept: text/event-stream → SSE 轨迹流
否则                      → 旧 JSON（未升级的前端不受影响）
```

限流沿用现有 `app["agent_log"]`（8 次/分），**不放松**——轨迹会让提问更顺手，额度更容易烧。

---

## 5. 阶段 2：插件（P1）

### 5.1 规格

- 类型 `tool`，Python 3.12，`dify_plugin` SDK
- 结构：`manifest.yaml` + `provider/*.yaml` + `tools/*.yaml` + `tools/*.py` + `main.py`
- 调试走已运行的 `plugin_daemon`（`127.0.0.1:5003`）
- 口令走 `credentials_for_provider` 的 `secret-input`，**不硬编码**

### 5.2 三个工具（全部只读）

| 工具 | 入参 | 返回 | 失败行为 |
|---|---|---|---|
| `get_device_status` | 设备名（可选） | 在线状态 + 变量值 | 「当前无法获取设备状态」+ 原因，不编造 |
| `get_active_alarms` | 无 | 活跃报警 + 方案轮次 | 同上 |
| `get_kb_advice` | 关键词 | 对策库命中条目 | 「对策库暂无匹配」 |

统一约束：超时 5s；返回文本里**必须带时间戳**（前端「数据来源」要用）。

### 5.3 失败即降级

插件挂了 → Chatflow 里保留的 `<KB_JSON>` 推送通道仍然有效 → 回答质量降一档但不断流。这条兜底**不允许删**。

---

## 6. 阶段 3：工作流编排（需你在 Dify 画布操作）

我改不了你的画布，给你操作清单：

1. 打开 `http://127.0.0.1:8081/app/2ffe4d25-.../workflow`
2. 在「② 对策库检索」之后、「④A 生成方案」之前插入 **工具节点**，绑定本插件
3. 工具节点上方的 LLM 节点提示词加一句：**「需要现场实时数据时调用工具；工具失败就按已有信息回答，并说明数据不可得」**
4. 保留现有 `<KB_JSON>` 解析分支不动
5. 发布新版本（记住版本号，写进文档，插件适配依赖它）

---

## 7. 阶段 4：前端

| 改动 | 说明 |
|---|---|
| 轨迹条 | **复用现有组件**，只需接新的 `step` 帧（字段名一致） |
| 数据来源行 | 渲染 `source` 帧：「数据来源：桥接快照 10:12:03 · 对策库《急停处置》」 |
| 流式逐字 | 复用 `delta` 帧处理逻辑，无新代码 |
| 现场快照卡 | 智能体页顶部：设备数/在线数/活跃报警数，点击展开 |
| 断流提示 | 连接中断时显示「已收到 N 字，连接中断」——**不许静默** |
| SW 版本 | v35 → **v36**，`deploy/` 同步 |

---

## 8. 测试计划

| 层 | 新增 | 内容 |
|---|---|---|
| 桥接 | ~24 项 | 快照鉴权/空数据/白名单脱敏；`parse_dify_sse` 用真实夹具（各事件类型、半帧、坏帧、ping）；流式端点 Accept 协商；错误分类（HTTP/超时/空回答） |
| 插件 | ~10 项 | mock HTTP：正常/超时/非 200/空数据；返回文本含时间戳 |
| 前端 | ~8 项 | lib 纯函数（帧归并、来源聚合）；静态契约（轨迹元素存在）；E2E 可注入 |
| 回归 | 全部 | 现有 433 项必须全绿，尤其报警自动触发链路（blocking 未改） |

**测试红线**：解析器只吃夹具文本，不打真实 Dify；e2e 端口用 8091–8093 独立段，不与主环境冲突。

---

## 9. 风险与回滚

| 风险 | 影响 | 对策 |
|---|---|---|
| 插件被 SSRF 拦（**最高**） | P1 失效 | 阶段 0 先测；不通退路线 1，功能降级但可用 |
| `response_mode` 字段写错 | 拿不到流，静默退回 blocking | 阶段 0 实测样本为准；解析器收到 0 个事件即报错，不静默 |
| 插件协议随 Dify 版本变 | 升级后插件失效 | 锁定并记录 Dify 版本号；插件独立版本管理 |
| 流式中断（网络/超时） | 前端停在半句 | 前端显式提示已收字数；桥接侧 30s 超时 |
| 额度消耗上升 | 成本 | 限流保持 8/分；跟进 30min×5 次上限不动 |
| 快照泄露敏感信息 | 安全 | 白名单字段 + 口令 + 只读；`health` 零数据 |
| SW 缓存旧 JS | 点击无反应 | bump v36；network-first 已就位 |

**回滚**：所有改动都新增函数/端点，`dify_call_sync` 与旧 JSON 分支原样保留 → 出问题把前端 Accept 改回普通请求即可退回当前行为，**不需要回滚代码**。

---

## 10. 交付顺序与可停点

| 阶段 | 内容 | 粗估 | 可停 |
|---|---|---|---|
| P0 | 连通性 + 流式协议实测 | 1 小时 | ✅ 决定路线 |
| P1-a | 桥接：health + snapshot + 测试 | 半天 | ✅ |
| P1-b | 桥接：`parse_dify_sse` + `dify_call_stream` + 端点协商 + 测试 | 半天 | ✅ |
| P1-c | 插件三工具 + 单测 | 1 天 | ✅ |
| P2-a | 画布插工具节点（你操作，我给清单） | 半小时 | ✅ |
| P2-b | 前端轨迹/来源/快照卡 + SW v36 | 半天 | ✅ |
| P2-c | 全套测试 → commit → push（发布待你确认） | 1–2 小时 | — |

**顺序理由**：先做桥接（P1-a/b），因为插件和前端都依赖它；插件（P1-c）依赖 P0 结论；画布（P2-a）必须你在 Dify 里点；前端（P2-b）最后接，避免等不到真数据先做假 UI。

---

## 附：事实来源

- `response_mode` 语义与默认值：Dify 官方 API 文档 `docs.dify.ai/zh/api-reference/chat-messages/send-chat-message`（2026-12-10 联网核实：**省略时默认 blocking**）
- SSRF 拦截结论：2026-12-07 现场联调实测（Code 沙箱 → `172.21.0.1:8080` 返回 403）
- 现有代码事实：`bridge.py` 源码核对 —— `dify_call_sync`(L1574)、`llm_call_stream`(L1715)、`_llm_ask_sse`(L1826) 帧协议、`agent_ask_handler`(L1943)、`token_ok` 鉴权
- Dify 运行环境：`bridge/dify-config.json`（8081，Chatflow）、16 容器、`wb-proxy` 需 Docker 重启后手动 `docker start`
