# TAILSCALE_SETUP — 远程访问部署指引（Tailscale 组网）

> 目标：在外出（不同 WiFi / 手机流量）时也能看到 PLC 数据，且**不开放任何公网端口**、
> PLC 与桥接数据不出加密隧道。方案 = Tailscale（WireGuard）组网 + `tailscale serve` 反向代理。

---

## 原理（为什么这样走）

```
[手机/iPad Tailscale] ⇐ WireGuard 加密隧道 ⇒ [桥接电脑 Tailscale] ⇐ 本机回环 ⇒ [bridge.py :8080]
        │                                                                ↑
        └── 浏览器打开 https://电脑名.tailnet名.ts.net ── tailscale serve 反代 ──┘
```

- `tailscale serve` 在电脑上把本机 8080 服务包装成 **HTTPS**（自动签发并续期
  Let's Encrypt 证书，仅 tailnet 内部可访问，**不是公网**），且原生支持 WebSocket 反代，
  所以报警推送、设备同步与局域网行为完全一致。
- HTTPS 这一步同时解决了浏览器混合内容限制：从 Cloudflare 在线版（https 页面）连接
  桥接必须是 `wss://`，Tailscale 的合法证书让 `wss://电脑名.tailnet名.ts.net` 可直接使用。
- `--bg` 使 serve 配置**电脑重启后自动恢复**，一次配置长期有效。

## 前提

- 一台与 PLC 同局域网的电脑（已在跑 bridge.py，默认端口 8080）。
- 免费 Tailscale 个人版即可（3 用户 / 100 台设备）。

## 步骤

### ① 安装并登录（每台设备一次）

| 设备 | 操作 |
|---|---|
| 桥接电脑（Windows） | https://tailscale.com/download 下载 Windows 客户端安装，登录账号（Google/微软/GitHub 等） |
| 手机 / iPad | App Store / 应用商店安装 Tailscale，登录**同一个账号** |

登录后管理后台（https://login.tailscale.com）的 Machines 列表应能看到所有设备。

### ② 启用 MagicDNS + HTTPS 证书（tailnet 一次性设置）

1. 管理后台 → **DNS** 页 → 启用 **MagicDNS**（按提示接受默认设置）。
2. 同页 **HTTPS Certificates** → Enable。
   （若跳过，后面 serve 命令会打印一个链接引导你去开启，按提示操作即可。）

### ③ 桥接电脑开启 serve（一条命令）

PowerShell 执行（若提示权限不足，用管理员身份运行）：

```powershell
tailscale serve --bg 8080
```

输出示例：

```
https://pc-name.tailnet-name.ts.net/
|-- proxy http://127.0.0.1:8080
```

记下这行 **https://电脑名.tailnet名.ts.net** 地址。

常用管理命令：

```powershell
tailscale serve status          # 查看当前转发配置
tailscale serve --https=443 off # 关闭转发
```

### ④ 手机端使用（两种入口任选）

**入口 A（推荐，最省事）：浏览器直接打开 serve 地址**
- 外出时手机保持 Tailscale 开启（iOS 可在 App 内开 VPN 图标确认已连接）；
- Safari/Chrome 打开 `https://电脑名.tailnet名.ts.net` → 菜单「添加到主屏幕」。
- 页面、PWA、报警、设备管理全部与局域网版一致，且是同源连接，无需额外配置。

**入口 B：继续用 Cloudflare 在线版**
- 打开 https://plc-monitor.pages.dev；
- 「设置 → 桥接服务地址」填 `wss://电脑名.tailnet名.ts.net`
  （直接粘贴 serve 打印的 `https://…` 地址也可以，会自动转成 wss）；
- 「桥接访问口令」与电脑端保持一致（强烈建议远程场景启用口令，见下）。

### ⑤ 安全建议（远程场景强烈建议）

- 在电脑 `bridge/` 目录创建 `password.txt`（第一行写口令）或启动时加
  `--password 你的口令`，手机端填同一口令。Tailscale 网络内成员默认可达该电脑，
  口令是第二道门。
- PLC 侧 PUT/GET 已开启的前提下，保持 PLC 与办公网/访客网的网段隔离，不要把
  PLC 暴露在不可信网段。
- 不使用 `tailscale funnel`（那才是把服务暴露到公网的开关）。

## 故障排查

| 现象 | 排查 |
|---|---|
| 手机打不开 serve 地址 | 手机 Tailscale 是否已连接？电脑 Tailscale 是否在线（管理后台 Machines 看状态）？ |
| 电脑上 serve 命令报错 | 按输出里的链接启用 MagicDNS/HTTPS 后重试；`tailscale serve status` 确认配置存在 |
| 打开页面但状态卡「桥接未响应」 | 电脑上 bridge.py 没在运行（先启动桥接）；`tailscale serve status` 是否指向 8080 |
| 状态卡「口令错误」 | 手机端「桥接访问口令」与电脑 password.txt 不一致 |
| 想让家人也看 | 管理后台邀请家人进同一 tailnet（免费版共 3 用户）；或用分享功能单独分享该电脑 |

## 与现有架构的关系

- bridge.py **零改动**：它已监听 `0.0.0.0`，Tailscale 接口天然可达；serve 只是反向代理。
- 前端已支持多种地址写法（`wss://…` / `https://…` / 纯 `IP:端口`，按页面协议自动补全）。
- 报警历史、设备配置权威广播、软删除墓碑等桥接侧能力在远程下同样工作——
  这些能力当初即按"远程预留"设计。
