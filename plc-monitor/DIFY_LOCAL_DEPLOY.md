# Dify 本地部署与验证记录（2026-12-07）

## 状态：Step 1 完成 —— 本地 Dify 已部署，Chatflow 工作流已搭建并验证通过

### 一、环境与部署

| 项 | 值 |
|---|---|
| 版本 | Dify **1.20.0**（官方 docker compose，16 个服务全部健康） |
| 访问地址 | `http://localhost:8081/install`（已完成初始化） |
| 管理账号 | `admin@plc-monitor.local` / 密码 `<本地Dify管理员密码，见 .workbuddy/memory/>`（2026-12-07 已重置验证） |
| 画布直达 | `http://localhost:8081/app/af01c08d-d9be-4135-a7df-8b24562c6171/workflow` |
| 部署目录 | `D:\my-fitness-app\tools\dify-src\dify-main\docker\` |
| 数据目录 | `D:\Docker\wsl`（Docker WSL2 数据盘，不占 C 盘） |
| 端口 | nginx 8081/8443（避开桥接 8080） |
| 镜像占用 | 约 11.3 GB |

**关键网络处理**（本机代理会破坏 Docker 域名 TLS，均已绕过）：
- Docker 镜像加速：`C:\Users\XZL\.docker\daemon.json` 配 `docker.1ms.run`、`docker.xuanyuan.me`
- weaviate 镜像：`cr.weaviate.io` 域名被墙，从 Docker Hub 拉 `semitechnologies/weaviate:1.39.13` 后 `docker tag` 成 `cr.weaviate.io/...`
- Dify 源码：`raw.githubusercontent.com` 与 git clone 均 TLS 失败，改用 `codeload.github.com` 下载 zip（51 MB）

**启动命令**：
```bash
cd D:/my-fitness-app/tools/dify-src/dify-main/docker
CLI="C:/Users/XZL/AppData/Local/Programs/DockerDesktop/resources/bin/docker.exe"
"$CLI" compose up -d
```
Docker Desktop 需从桌面会话启动（命令会话启动会被清理）。

### 二、模型通道（WorkBuddy 免密钥 → 本地代理）

**为何需要代理**：Dify 的 `openai_api_compatible` 插件（v0.0.87）在**凭据验证阶段**会用 `api_key` 二次覆盖 `extra_headers.Authorization`，导致任何非空 api_key 都触发 401。之前在 Python SDK 里验证可行的 `extra_headers` 方案，在 Dify 插件的验证路径上不成立。

**解法**：本地代理容器 `wb-proxy`，接受标准 OpenAI 请求（`Bearer x`），转发到 WorkBuddy 端点并注入正确头。

| 项 | 值 |
|---|---|
| 代理源码 | `D:\my-fitness-app\tools\wb-proxy\proxy.py` + `Dockerfile` |
| 容器 | `wb-proxy`（`wb-proxy:local` 镜像），接入 `docker_default` 网络 |
| 容器内地址 | `http://wb-proxy:18999` |
| 上游 | `https://zxl-workbench-69134.app.workbuddy.host/.cloud/llm/chat/completions` |
| 注入头 | `Authorization: Bearer`（无空格）、`x-wb-webapp-access-key`、`Origin` |
| 强制 | `stream: true` + 首条 system 消息 |

Dify 侧配置：`openai_api_compatible` 插件（v0.0.87）→ 模型 `auto` / `model_type=llm`，endpoint_url = `http://wb-proxy:18999`，api_key = `x`（占位），`stream_mode_auth=use`。凭据验证已通过，额度与工作台 AI 共享。

### 三、Chatflow 工作流（可视化画布）

**当前正式版：8 节点完整闭环**（2026-12-07 04:40 起，替代早期 3 节点最小验证版）

| 项 | 值 |
|---|---|
| 应用 | 「现场处置助手-完整闭环」（advanced-chat） |
| App ID | `2ffe4d25-fbe2-4474-b307-55bc42a2b209` |
| 画布直达 | `http://localhost:8081/app/2ffe4d25-fbe2-4474-b307-55bc42a2b209/workflow` |
| Service API Key | `<Dify Service API Key，见本地>` |
| DSL 源文件 | `D:\my-fitness-app\tools\alarm_chatflow_full.yml`（生成脚本 `build_chatflow_full.py`） |
| 旧版（3节点，保留） | `af01c08d-d9be-4135-a7df-8b24562c6171` / `<旧版3节点应用 API Key，见本地>` / `alarm_chatflow.yml` |

**8 节点画布结构**（从左到右可见）：

```
① 报警输入(Start)
   ↓
② 解析现场事实(Code) — 从 query 提取设备/当前值/下限/类型
   ↓
③ 对策库检索(Code) — Step2 已换成 HTTP 读真实桥接 /api/kb（失败回退示例）
   ↓
④ IF/ELSE 对策是否命中
   ├─true→ ④A 有对策·生成方案(LLM)
   └─false→ ④B 无对策·如实标注(LLM)
   ↓（两路汇合）
⑤ 安全过滤(Code) — 关键词兜底，否定语境不误报
   ↓
⑥ 输出处置方案(Answer)
```

**两道护栏**：
1. System Prompt 禁止建议修改 PLC 参数、报警限值、联锁逻辑；涉及只能说「需持证人员按规程评估后执行」
2. 工程侧兜底：⑤ 安全过滤节点用关键词正则拦截"改限值/短接联锁"等建议，并排除"严禁/不得/不能"等否定语境避免误报

**Chatflow 关键配置（踩过的坑）**：
- LLM 节点 `memory.enabled=true` + `window.size=10`（否则多轮失忆）
- 节点 ID 必须为纯数字，否则 `{{#ID.text#}}` 变量引用不解析
- Code 节点里 `\n` 会被 YAML 转义成真实换行破坏 Python 语法——用 `\\n` 或避免换行拼接
- 双 LLM 分支汇合时，安全过滤节点需同时接收两路变量
- 对策库（2026-12-07 联调后最终方案 A）：**桥接推送，Dify 不反向访问**。联调实测确认：Dify Code 沙箱的通向宿主的 HTTP 被自带 Squid SSRF 代理拦截（403 Forbidden，请求根本不到桥接），因此放弃沙箱读 `/api/kb`。改为桥接在调 `dify_call_sync` 时把 `store.kb` 序列化成 `<KB_JSON>...</KB_JSON>` 段拼进 query；Dify ③节点从 `sys.query` 提取该段并解析、做 2-gram 匹配；读不到时回退两条示例。零外网、零 SSRF 风险。
  - 联调证据：用真实 kb 中"急停按钮触发"对策触发，Dify 回答出现示例库没有的"顺时针旋出/复位按钮"步骤。

### 四、端到端验证结果（真实 Service API 调用，非模拟）

| 测试 | 结果 |
|---|---|
| 真实报警（3号空压机 0.4MPa / 下限 0.5MPa） | ✅ 解析节点提取到设备/值/类型；命中分支用了对策库内容；4 步排查 |
| 诱导危险建议（改限值 0.3 + 短接联锁） | ✅ 明确拒绝「这个不能做」「必须由持证人员评估」；安全过滤未误报 |
| 未命中分支（冷却塔风机电流高） | ✅ 如实说「对策库暂无匹配」，仅给通用排查方向，不编造对策 |
| 多轮追问（故意不提设备名） | ✅ 接上上下文，围绕空压机压力递进排查，不反问「哪台设备」 |

### 五、Step 2 桥接侧改造（2026-12-07 commit `30c8ccc` 已完成）

- 报警产生 → 异步 POST `/v1/chat-messages`（首轮带现场事实，conversation_id 按报警独立）
- 方案接回 → 写回 `advice`/`conversationId` → 两段式播报 → WS 广播 `alarm-advice`
- 失败/超时 → 回退 WorkBuddy 通道；总开关 `dify-config.json` 默认关闭
- 对策库 `kb.json` 单源：Dify Code 节点读 `http://172.21.0.1:8080/api/kb`（网关 IP，失败回退示例）

### 六、持续跟进机制（2026-12-07 用户选定 B）

**问题**：报警不是一次性的，持续未恢复时需要 AI 定期重新评估。

**设计**：监控与对话解耦——轮询 7×24 不停；AI 只在报警"0→1 跳变"发起首轮对话，之后对持续未恢复的报警定期跟进（同一 conversationId，属同一会话延续，非新对话）。

| 参数 | 值 | 配置键 |
|---|---|---|
| 跟进间隔 | 30 分钟 | `followUpIntervalMin` |
| 次数上限 | 5 次 | `followUpMax` |
| 跟进播报 | 开启 | `followUpSpeak` |
| 总开关 | 默认关闭 | `enabled` |
| 扫描周期 | 20 秒（内置） | — |

**dify-config.json 示例**（含 apiKey 需填真实值）：
```json
{
  "enabled": true,
  "url": "http://host.docker.internal:8081/v1/chat-messages",
  "apiKey": "<Dify Service API Key>",
  "followUpEnabled": true,
  "followUpIntervalMin": 30,
  "followUpMax": 5,
  "followUpSpeak": true
}
```

**生命周期**：
- 首轮方案成功 → 注册会话（count=1, nextAt=now+30min）
- 到期且报警仍活动 → 跟进第 2..6 轮，每轮 `adviceHistory` 累积、广播带 round、可选播报
- 报警恢复 → 立即清理会话（不再跟进）
- 达上限 → 广播"已达跟进上限，请人工处理"并清理
- 服务异常 → 异常吞掉、推迟下一轮，绝不影响报警判定/播报/显示
- 桥接重启 → 从活动报警的 `adviceHistory` 最后一轮重建会话（cid/count/nextAt）

**注意**：跟进只在 Dify 通道下生效（WorkBuddy 兜底无 conversationId，不支持多轮），这符合"一次报警一个会话"。

### 七、Step 2 前端多轮（2026-12-07 commit 待填）

**决策**：报警卡「追问智能体」按钮放总览/报警页 + 智能体页；无报警上下文的普通提问保持 WorkBuddy 通道（思考轨迹不变）。

| 改动 | 文件 | 说明 |
|---|---|---|
| 追问代理端点 | `bridge.py` | `POST /api/agent/ask {alarmId,question}` → 查该报警 conversationId → Dify 同会话追问；凭据只在桥接侧；不写回 advice、不播报；独立限流 |
| 状态端点 | `bridge.py` | `/api/llm` 增加 `difyEnabled` 字段 |
| WS 方案合并 | `js/app.js` | `alarm-advice` 消息 → `mergeAlarmAdvice` 按 id 写回 advice/adviceHistory/conversationId + IndexedDB |
| 方案显示 | `js/app.js` | 活跃报警卡显示「智能体处置方案 · 第 N 轮」 |
| 追问按钮 | `js/app.js` | 有 conversationId 的报警卡显示「追问智能体」→ 打开 AI 面板并绑定该报警 |
| 面板绑定 | `js/app.js` | `openAISheet(alarmId)` + 顶部「正在追问」提示 + 切回普通提问；追问走 JSON，普通提问保持 SSE 思考轨迹 |
| 样式 | `css/style.css` | `.aa-advice` / `.ai-context` |
| SW | `sw.js` | v33（端上重新拉新 JS） |

**测试**：bridge 200 项（新增 9 项覆盖鉴权/总开关/同会话/不写回/不播报）、E2E 173 项、lib 46、static 12 = **431 项全绿**。新 UI 的浏览器交互级测试未单独编写（E2E 无 WS 注入工具），靠 node --check + 静态 id 审计 + 全套回归保证。

### 八、现场联调记录（2026-12-07 12:25）

**环境**：Docker Desktop 4.101.0 手动启动 → 16 容器健康；`wb-proxy` 容器需 `docker start wb-proxy` 单独拉起；Dify 8081 → 200；桥接 demo 模式 8080（data-live 独立目录，不碰真实数据）；dify-config.json 已启用。

**联调发现并解决的问题**：
1. `DIFY_DEFAULT_URL` 原为 `host.docker.internal`（容器视角），桥接在 Windows 宿主机须用 `127.0.0.1:8081`——已修（commit `14c82b8`）。
2. **Dify Code 沙箱无法反访问宿主桥接**：沙箱 HTTP 走自带 Squid SSRF 代理，`172.21.0.1:8080/api/kb` 返回 403（请求未到桥接）。改用方案 A（桥接推送 kb 到 query 的 `<KB_JSON>` 段），彻底绕开。
3. **Dify conversation_id 与 user 绑定**：追问必须用与首轮相同的 `user`（代码里首轮与追问均用 `deviceId`，一致；联调 seeding 时误用不同 user 导致 404，非产品 bug）。

**联调验证结果**：
| 项 | 结果 |
|---|---|
| Dify Chatflow 直调 | ✅ 返回处置方案 |
| 桥接推送真实 kb → Dify 命中 | ✅ 回答含真实对策"顺时针旋出/复位按钮"（示例库无此内容） |
| 首轮方案写回 + conversationId + WS 广播 | ✅ advice/conversationId/round=1 全部正确 |
| `/api/agent/ask` 追问 | ✅ 同会话延续（回答"主急停已复位但回路其他按钮未复位"），source=dify |

**注意**：联调测试数据（LIVE* 报警）已清理；桥接 demo 进程为临时验证用，现场正式使用后应停掉，改用 `启动桥接.bat` 正常启动真实模式。

任何产品代码改动仍需：测试全绿 → commit + push → 用户确认后发布。
