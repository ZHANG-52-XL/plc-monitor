# HMI 六页 · 画布边界与文字溢出基础校验

- 时间：2026-12-10 13:08（北京时间）
- 对象：`plc-monitor/hmi/hmi-6pages.html`
- 脚本：`plc-monitor/hmi/tools/text_fit_check.js`
- 运行环境：Playwright（本机现成模块 `~/.workbuddy/skills/teardown/node_modules`，**未安装新包**）+ Chromium（`ms-playwright` 缓存），headless，viewport 1200×760

## 方法

1. 以 `file://` 加载页面，等待 500 ms 完成初始化。
2. 依次激活 `.page` 六页，逐页取 `.canvas` 的实际边界。
3. 对页内所有可见元素（`display`、`visibility` 非隐藏且尺寸非零）：
   - **越界**：`getBoundingClientRect()` 的上下左右超出画布边界 0.5 px 以上；
   - **文字溢出**：`scrollWidth > clientWidth + 1`（横向裁切）。
4. 输出 JSON，脚本见上。

## 结果

画布实测 **800×480**，共 **6 页**。

| 页 | id | 元素数 | 越界元素 | 文字溢出元素 |
|---|---|---:|---:|---:|
| 1 | p1 | 79 | 0 | 0 |
| 2 | p2 | 25 | 0 | 0 |
| 3 | p3 | 37 | 0 | 0 |
| 4 | p4 | 38 | 0 | 0 |
| 5 | p5 | 105 | 0 | 0 |
| 6 | p6 | 31 | 0 | 0 |
| **合计** | — | **315** | **0** | **0** |

六页在 800×480 画布内均无元素越界，无横向文字裁切。元素最密的是第 5 页 IO监控（105 个）和第 1 页 运行总览（79 个）。

## 复现命令

```bash
export PATH="/c/Users/XZL/.workbuddy/binaries/node/versions/22.23.4-6:$PATH"
export NODE_PATH='C:\Users\XZL\.workbuddy\skills\teardown\node_modules'
node plc-monitor/hmi/tools/text_fit_check.js
```

## 边界说明（必读）

本次是**独立的基础校验**，不等于原 `browser-r4.json` 的完整 scope。

| 校验项 | 原 scope 是否包含 | 本次是否覆盖 |
|---|---|---|
| 画布内元素越界 | 是（actual text fit） | ✅ 覆盖 |
| 横向文字裁切 | 是（actual text fit） | ✅ 覆盖 |
| 页面数值是否正确（page values） | 是 | ❌ 未覆盖 |
| 按钮瞬动释放（momentary release） | 是 | ❌ 未覆盖 |
| 原生结构检查（native structure） | 可选 | ❌ 未覆盖 |

因此 `browser-r4.json` 的 `"status": "blocked"` **保持不变**——它记录的是原校验器未运行的客观事实，本次没有修改它。本文只补充一项可复现的实测结论：六页在当前浏览器渲染下不存在几何越界与横向文字裁切。

后续若要完整放行，仍需补上页面数值、瞬动释放与原生结构三项，最好由原校验器执行以便口径一致。
