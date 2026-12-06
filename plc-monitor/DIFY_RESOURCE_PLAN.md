# Dify 自建智能体 —— 资源与部署清单

> 状态：**评估文档，尚未实施**。本文只做容量测算与方案对比，不代表已安装任何软件。
> 日期：2026-12-06　适用对象：plc-monitor 现有智能体的可选替代/增强方案。
> 所有数字均来自公开资料与第三方实测，已在「数据来源」章节逐项标注；未标注者为基于这些数字的推算。

---

## 0. 一句话结论

- **纯编排 + 外部模型**（推荐档）：物理内存 **16 GB**，Dify 常驻 **约 2–3 GB**，镜像+数据 **约 10–15 GB** 落在 **D 盘**；**C 盘只需预留约 3–5 GB**（Docker Desktop 程序+WSL 系统盘）。
- **加本地模型**（7B，完全离线）：物理内存需 **24–32 GB**，模型文件另占 **4–9 GB**（D 盘），无 GPU 时首字延迟明显。
- **不需要单独买 Linux 电脑**：现有 Windows 电脑装 Docker Desktop + WSL2 即可；Docker 数据和源码全部放到 D 盘，C 盘压力可控。
- **关键前提已实测（2026-12-06）：通道可用，但有一个必须绕过的坑。** 见第 0.1 节。另有本机环境限制：Docker 未安装、`wsl.exe` 被安全策略列入黑名单，形态 A 目前无法在本机直接实施。

---

## 0.1 WorkBuddy 免密钥通道接入 Dify 实测结论（2026-12-06）

用真实端点、真实 `publishableKey`、最小请求直接探测，共 9 组：

| 测试 | 请求形状 | 结果 |
|---|---|---|
| 1 | 桥接现有形状：`x-wb-webapp-access-key` + Origin，无 Authorization | ✅ 200，标准 OpenAI SSE（`choices[0].delta.content`） |
| 2 | 加 `Authorization: Bearer dify-placeholder-key` | ❌ 401 `invalid_grant` |
| 3 | 加 `Authorization: Bearer `（空值） | ✅ 200，正常流式 |
| 4 | `Authorization` 与 x-wb 同值 | ❌ 401 `invalid_grant` |
| 5 | 无任何鉴权头 | ❌ 401 `invalid_client` |
| 6 | 仅用 publishableKey 作 Bearer，无 x-wb 头 | ❌ 401 `invalid_client` |
| 7 | Dify 拼接方式：Base URL `https://zxl-workbench-69134.app.workbuddy.host/.cloud/llm` + `/chat/completions` | ✅ 200，路径拼接正确 |
| 8 | `stream: false`（blocking） | ❌ 400 `request_invalid_parameter`，**必须流式** |
| 9 | 首条消息非 system | ✅ 200，但模型会先输出推理性文本，回答质量不稳定 |

**结论：**

1. **可以接入**，沿用免费额度在技术上成立。
2. **必须绕过一个坑**：Dify 的 OpenAI-API-compatible 插件会附带 `Authorization: Bearer <API Key>`，而任何非空 Bearer 值都会触发 401 `invalid_grant`（实测）。**解决方案已通过源码审查 + 真实 SDK 端到端验证（2026-12-06）**：用插件的 `extra_headers` 显式覆盖 Authorization，同时补上 `x-wb-webapp-access-key` 与 `Origin`。**最终可行配置**（见 `tools/verify_dify_channel.py`，实测 PASS，44 个流式 chunk，回答「通」）：
   - `API Key`: 任意非空占位值（如 `x`）。留空会被新版 SDK 拒绝（`Missing credentials`）。
   - `extra_headers`: `{"Authorization": "Bearer", "x-wb-webapp-access-key": "<key>", "Origin": "<workbench domain>"}`。
   - **重要修正**：`Authorization` 值必须是**不带尾随空格**的 `Bearer` 或空字符串 `""`。曾写的 `"Bearer "` 会被 httpx 拒绝（`LocalProtocolError: Illegal header value b'Bearer '`）。实测 `""` 和 `"Bearer"` 均通过。
   - 不覆盖 Authorization 则 SDK 自动发送 `Bearer x` → 401 AuthenticationError。
   - 源码依据（插件 0.0.87）：`_apply_extra_headers` 合并调用参数到凭据（同名优先）；`_create_openai_client` 中 `OpenAI(api_key=..., default_headers=extra_headers)`，default_headers 覆盖 SDK 生成的 Authorization；`extra_headers` 在 `get_customizable_model_schema` 中声明为模型参数，支持 Dify 变量。
3. **Base URL 填 `https://zxl-workbench-69134.app.workbuddy.host/.cloud/llm`**，模型名填 `auto`，并强制在 LLM 节点开启 streaming（`stream:false` 实测 400）。
4. 首条消息必须是 system（Dify LLM 节点 System Prompt 填现场处置提示词），否则回答质量下降。
5. 响应里有 `reasoning_content` 字段，Dify 插件默认应只取 `content`，与现有桥接 `parse_llm_sse` 的口径一致。

**本机环境进展（2026-12-06）**：
- `wsl.exe` 黑名单已由用户移除并验证可运行。
- 但 WSL2 未安装：wsl.exe 是旧版 10.0.19041.4522，`--version`/`-l -v` 不支持、`--status` 空、Lxss 注册表空。
- 用户在管理员 PowerShell 执行 `wsl --install`，立即返回「与服务器的连接被重置」——下载阶段被网络/代理阻断。官方手动安装步骤见第 6 节。
- WorkBuddy 进程为普通权限（`IsAdmin: False`），代理 `http://127.0.0.1:63753`；系统命令 `sc.exe`/`reg.exe` 也在黑名单，无法从 agent 侧诊断服务状态。后续系统级安装均需用户在管理员窗口执行。

---

## 1. 两种部署形态对比

| 形态 | 是否需要 Linux 电脑 | 物理内存需求 | 磁盘 | 适用 |
|---|---|---|---|---|
| **A. 现有 Windows 电脑 + Docker Desktop + WSL2** | 否，无需另购 | ≥16 GB（Docker 官方要求 WSL2 至少 8 GB 系统内存；16 GB 为实际舒适值） | 见第 3 节 | 推荐。与桥接同机，无需新增硬件 |
| **B. 独立 Linux 小主机 / NAS（4vCPU/8GB/50GB）** | 是（或复用现有 NAS） | 8 GB | 50 GB+ | 更干净，隔离工控电脑；但增加一台常开设备 |
| **C. A 或 B + 本地 Ollama 模型** | 同 A/B | 24–32 GB（7B）/ 32 GB+（14B） | 模型另占 4–9 GB | 完全离线，成本高，不建议为 5 条对策上 |

**推荐 A**，理由：现有桥接已在 Windows 上运行、Tailscale 已配通；新增一台设备会增加供电、维护、远程访问的复杂度，而 Dify 常驻内存仅 2–3 GB。

---

## 2. 内存明细（形态 A）

### 2.1 Dify 平台常驻（空载）

| 组件 | 内存 | 说明 |
|---|---|---|
| api + worker + api_websocket + worker_beat（4 个 Python 服务） | ~1.8 GB | 各 420–500 MB，最大头 |
| web（Next.js）+ nginx | ~150 MB | 前端与反代 |
| db（PostgreSQL）+ redis | ~100–150 MB | 空载很低 |
| sandbox + plugin_daemon + 代理 | ~250–350 MB | 1.1x 后新增插件守护进程 |
| weaviate（向量库） | ~70 MB 空闲，索引后 600 MB–1.5 GB | 本方案不建知识库时可关 |
| **合计（标准栈）** | **~2.2–2.3 GB 空闲** | 15 容器实测 2,257 MB |
| **合计（裁剪后）** | **~1.8–2.0 GB 空闲** | 关 api_websocket + 不建向量库 |
| 问答/索引峰值 | ~2.6–3.2 GB | 裁剪后约 2.3–2.6 GB |

### 2.2 整机内存预算（形态 A）

| 项目 | 占用 |
|---|---|
| Windows 11 系统 + 日常 | 3–4 GB |
| Docker Desktop + WSL2 虚拟机开销 | 1–2 GB |
| Dify 容器（裁剪后） | 1.8–2.6 GB |
| 现有桥接 + 浏览器/WorkBuddy | 2–3 GB |
| 余量 | ≥2 GB |
| **合计建议物理内存** | **16 GB**（8 GB 会导致频繁交换） |

---

## 3. 磁盘明细（形态 A）

### 3.1 C 盘占用

| 项目 | 大小 | 位置 |
|---|---|---|
| Docker Desktop 程序（per-user 安装） | ~1 GB | `%LOCALAPPDATA%\Programs\DockerDesktop` |
| WSL2 系统发行版（docker-desktop，引擎） | ~1–2 GB | `%LOCALAPPDATA%\Docker\wsl\`（可迁走，见 3.3） |
| Docker 镜像缓存（**默认在这里，是 C 盘爆满主因**） | **6–9 GB** | docker-desktop-data 的 ext4.vhdx |
| Git / 命令行工具 | ~0.5 GB | — |
| **C 盘合计（默认配置）** | **~9–12 GB** | 必须迁移镜像数据，否则不可接受 |
| **C 盘合计（迁移后）** | **~2–3 GB** | 仅剩程序本体 |

### 3.2 D 盘占用

| 项目 | 大小 | 建议路径 |
|---|---|---|
| Dify 源码 + `.env` 配置 | ~0.2 GB | `D:\dify\docker\` |
| Docker 镜像（含 Dify 全套） | **6–9 GB** | WSL2 虚拟盘迁至 D 盘 |
| 容器数据卷（PostgreSQL、日志、上传文件） | 2–5 GB | 随虚拟盘迁移 |
| 本机模型文件（可选，7B） | 4–9 GB | `D:\dify\models\` |
| **D 盘合计（不含本地模型）** | **~10–15 GB** | 建议预留 30 GB |
| **D 盘合计（含 7B 本地模型）** | **~15–25 GB** | 建议预留 50 GB |

镜像体积参考：Dify 1.14.2 实测 `dify-api` 4.12 GB、`dify-web` 759 MB、`plugin-daemon` 2.31 GB；1.8.0 全套约 5–6 GB；0.15.3 全套约 4–5 GB。**版本越新镜像越大，按 9 GB 上限规划。**

### 3.3 把 Docker 数据从 C 盘迁到 D 盘

**首选（新版 Docker Desktop）**：Settings → Resources → Advanced → Disk image location → 改为 `D:\DockerData` → Apply。

**备用（`wsl --export/import`）**：

```powershell
# 1. 退出 Docker Desktop，然后管理员 PowerShell
wsl --shutdown
wsl --list -v

# 2. 导出（务必先确认导出文件完整，下一步不可逆）
mkdir D:\Docker\wsl\data
wsl --export docker-desktop-data "D:\Docker\wsl\data\docker-desktop-data.tar"

# 3. 注销 C 盘分发（删除 C 盘 vhdx）
wsl --unregister docker-desktop-data

# 4. 导入到 D 盘
wsl --import docker-desktop-data "D:\Docker\wsl\data" "D:\Docker\wsl\data\docker-desktop-data.tar" --version 2

# 5. 确认无误后删除 tar，重启 Docker Desktop
```

> 注意：`--unregister` 不可逆。先 export 成功、确认 tar 文件大小合理再执行。导入后普通发行版默认用户可能变为 root，需在 `/etc/wsl.conf` 加 `[user] default=用户名`。

---

## 4. 还需要什么东西（清单）

| 类别 | 项目 | 说明 |
|---|---|---|
| 软件 | Docker Desktop（Windows，WSL2 后端） | 官网下载；社区/个人使用免费，大型企业商用需订阅。系统要求：Windows 10 22H2 或 11 23H2 以上、64 位 SLAT CPU、BIOS 开启虚拟化、WSL 2.1.5+ |
| 软件 | WSL2 + Ubuntu 发行版 | Docker Desktop 安装向导可自动启用 |
| 软件 | Git for Windows | 克隆 Dify 仓库 |
| 配置 | `D:\dify\docker\.env` | 改 `SECRET_KEY`、`INIT_PASSWORD`、`NGINX_HTTP_PORT`（建议 8080 避开 Windows 常见占用）、`TZ=Asia/Shanghai` |
| 网络 | Dify 与桥接互通 | 同机即可；若用形态 B，需保证 Dify 主机能访问桥接，或由桥接单向推送现场上下文给 Dify |
| 模型通道 | 二选一 | ① WorkBuddy 免密钥通道（**未验证可接入 Dify**）；② 自建/付费 OpenAI 兼容 API；③ 本地 Ollama（需额外内存） |
| 安全 | Dify App Key + 模型凭据 | 必须留在服务端；不得写入 `plc-monitor/` 前端代码或仓库 |
| 端口 | 8080 冲突检查 | 桥接当前也用 8080；同机部署须把 Dify 改到 8081 或其他端口，或桥接改端口 |

---

## 5. 不迁移的边界（红线）

以下内容即使采用 Dify 也**必须保留在桥接侧**，不得迁走：

- 报警监听（PLC Bool 位判定）
- 确认/静音 + WebSocket 广播
- Windows TTS 语音播报
- 对策库本地副本（断网时仍可用）
- PLC 只读访问与所有凭据

原因：这些是确定性状态/IO 逻辑，Dify 不具备 PLC 访问能力，且项目要求「保命功能零外网依赖」。

---

## 6. 实施状态总表（2026-12-06 23:15）

| 步骤 | 状态 | 证据 |
|---|---|---|
| 1. 通道协议探测 | ✅ 完成 | 9 组真实请求，见 §0.1 |
| 2. Dify 插件源码审查 | ✅ 完成 | default_headers 覆盖机制确认 |
| 3. 真实 SDK 端到端验证 | ✅ 完成 | `tools/verify_dify_channel.py` PASS，44 chunk，回答「通」 |
| 4. BIOS 虚拟化 | ✅ 用户完成 | 任务管理器「虚拟化: 已启用」 |
| 5. WSL2 内核 | ✅ 完成 | kernel 5.10.16 → 后升级至 6.18.58.1-1 |
| 6. WSL 客户端升级 | ✅ 用户完成 | winget 管理员安装 WSL 3.0.5.0 |
| 7. Docker Desktop 安装 | ✅ 完成 | v4.101.0 per-user，数据目录 `D:\Docker\wsl` |
| 8. Docker 引擎运行 | ✅ 用户完成 | `docker info` = 29.10.1 / overlayfs |
| 9. 国内镜像加速 | ✅ 完成 | `daemon.json` 配 `docker.1ms.run` + `docker.xuanyuan.me`，`pull hello-world` 成功 |
| 10. Dify 完整栈部署 | ⏸ 可选 | **核心验证已由第 3 步完成，无需再拉 5–9 GB 镜像** |
| 11. 容量实测 / 迁移范围决策 | 待用户 | 若决定真正采用 Dify 再做 |

**结论**：通道可行性已用真实 openai SDK（与 Dify 插件同源）端到端验证通过，不需要再部署完整 Dify。若日后决定正式采用，再执行完整栈部署与迁移，并遵循项目流程：测试全绿 → commit + push → 用户确认后发布。

**环境遗留**（可清理）：`D:\my-fitness-app\tools\` 下有 WSL msixbundle 残留（474 MB + 2.6 MB，下载失败产物）、Ubuntu AppxBundle 70 MB 残片、`pylibs`（验证用 SDK）。二进制安装包已验签可用：`wsl_update_x64.msi`、`DockerDesktopInstaller.exe`。

---

## 7. 数据来源

| 数字 | 来源 |
|---|---|
| 8 容器空闲 ~1.5 GB、各容器内存 | [Dify Hosting 配置指南](https://dify-hosting.com/zh/guides/dify-docker-setup/) |
| 15 容器 2,257 MB / 峰值 3,172 MB、4 Python 服务 1.8 GB、索引 42.5 分钟 | [rscomputers 4GB VPS 实测（Dify 1.17.1）](https://rscomputers-ks.com/dify-self-hosted-vps-cpu/) |
| 空载 3 GB、索引后 5 GB、各容器区间 | [CSDN NAS 私有化实测](https://blog.csdn.net/weixin_32715349/article/details/170036680) |
| CPU 2 核/4 核、内存 4/8 GB、磁盘 50/100 GB、Dify 不推理不需 GPU | [腾讯云部署指南](https://cloud.tencent.com/developer/article/2742632) |
| 最低 2c/4GB/20GB、推荐 4c/8–16GB/50GB、每 7B 模型约 8 GB | [OSSAlt 2026 自托管指南](https://ossalt.com/guides/how-to-self-host-dify-2026) |
| 镜像 1.14.2：api 4.12 GB / web 759 MB / plugin 2.31 GB；1.8.0 全套 5–6 GB | [CSDN Win11+Dify 1.14.2 指南](https://aicoding.csdn.net/6a5ded6d662f9a54cb914f62.html)、[控场AI 1.8.0 指南](https://kongchang.com/articles/dify-1-8-0-shi-zhan-ru-men-ling-dai-ma-da-jian-qi-ye-ji-aigong-zuo-liu) |
| Docker Desktop Windows 系统要求、安装路径、per-user 模式 | [Docker 官方文档](https://docs.docker.com/desktop/install/windows-install/) |
| WSL2 vhdx 迁移到 D 盘、`wsl --export/import` 步骤与风险 | [腾讯云 VHD 迁移实战](https://cloud.tencent.com.cn/developer/article/2756768)、[Nitin-Mane/change-docker-drive-location-wsl2](https://github.com/Nitin-Mane/change-docker-drive-location-wsl2) |
| OpenAI-API-compatible 插件支持自定义请求头（Extra Headers） | [Dify Marketplace 插件页](https://marketplace.dify.ai/plugin/langgenius/openai_api_compatible)、[dify-official-plugins PR #3869](https://github.com/langgenius/dify-official-plugins/pull/3869) |

> 注意：Dify 官方文档相关页面当前返回 404，本文未将其作为数据来源；以上均为第三方实测/指南，实际占用随版本与数据量浮动，建议以 `docker stats` 实测为准。
