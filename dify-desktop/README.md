# Dify 桌面端（PWA 包装方案 A）

让本地 Dify 智能体「现场处置助手-完整闭环」像桌面应用一样使用。

## 原理

Dify 官方无桌面聊天客户端，且其 Web App 没有 manifest（不可直接 PWA 安装）。本项目做一个**本地包装页**：
- 全屏 iframe 嵌入 Dify Web App 真实对话页
- 自带 manifest + Service Worker → 可 PWA 安装为独立窗口
- Dify 服务未启动时不编造内容，显示明确离线提示

**Dify 服务地址**：`http://127.0.0.1:8081/chat/tc9nVOC28DPmDP3U`（该 token 是应用公开 Web App code，非 API 密钥）

## 使用

### 日常启动

双击 `启动智能体桌面端.bat` —— 自动检查/启动本地服务并打开应用。

前提：Docker Desktop 已启动且 Dify 容器在运行（`docker ps` 可见 `docker-web-1` 等）。

### 安装为桌面应用（一次性）

1. 双击 bat 打开应用
2. Edge 地址栏右侧点「**安装此站点为应用**」图标（或 菜单 → 应用 → 安装此站点）
3. 勾选「固定在任务栏」「开始菜单快捷方式」
4. 之后从开始菜单/任务栏启动，**独立窗口、无地址栏**，体验接近原生 App

iPad 也支持：Safari 打开 `http://<电脑IP>:8082/` → 分享 → 添加到主屏幕。

## 文件

| 文件 | 用途 |
|---|---|
| `index.html` | 包装页：iframe + 离线兜底 |
| `manifest.webmanifest` | PWA 安装元数据 |
| `sw.js` | 缓存壳页面（v1）；Dify 动态内容不缓存 |
| `icons/` | 复用 plc-monitor 的 192/512 图标 |
| `启动智能体桌面端.bat` | 一键启动 |

## 边界与注意

- **依赖 Docker**：Dify 是本地服务，Docker 未启动时桌面端打不开（显示离线提示，不造假数据）
- **iframe 嵌入可行**：已验证 Dify 响应无 `X-Frame-Options` / `frame-ancestors` 限制
- 端口 8082 仅本机监听（`--bind 127.0.0.1`），不在局域网暴露
- 应用内的对话历史由 Dify 管理，与 plc-monitor 的智能体面板是两套入口（同一工作流）
