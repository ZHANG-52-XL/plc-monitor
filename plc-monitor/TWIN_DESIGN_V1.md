# 数字孪生工作站 V1 设计（扩展现有 plc-monitor）

- 日期：2026-12-09
- 状态：**S1 + S2b 已实施完成**（2026-12-10，全套 456 项测试通过）；待现场盘点数据回填后进入 S3
- 范围决策（用户 2026-12-09 确认）：用途=运维监控；手机/平板局域网查看；常开工控机且同网段；视觉仅接 OK/NG
- 架构决策（用户 2026-12-09 确认）：方案 A——扩展现有 plc-monitor，不另起仓库

---

## 0. 结论与红线

**V1 的定位是"状态镜像 + 卡步定位"，不是精确运动回放。** 在机器人关节角选件未确认前，3D 场景用示意几何 + 状态色 + 卡步高亮表达设备状态，不伪造姿态。

**红线（不可协商）**

1. 全程只读：不写 PLC、不写机器人寄存器、不改 CNC 参数、不下发程序。
2. 孪生服务故障不得影响真实设备运行；适配器超时按 fail-soft 处理，只显示"未连接"。
3. 拿不到的数据不画、不猜、不用默认值伪装成真实值。

**V1 明确不做**

| 不做项 | 原因 | 后续条件 |
|---|---|---|
| 关节角精确姿态回放 | 需机器人控制器选件，未确认 | 盘点确认选件后列为增强项 |
| CNC FOCAS2 直采 | 需 FOCAS2 选件 + DLL 授权 | 盘点确认后列为增强项 |
| 视觉坐标 / 9 点标定展示 | 用户明确只要 OK/NG | 范围外 |
| 历史工况回放 / 节拍评分 | 用途是运维监控，非考核 | 范围外 |
| 云端部署 | 已确认同网段工控机 | 范围外 |

---

## 1. 架构：复用现有四层，只加两个扩展点

现有链路（已核实，均不改动）：

```
设备 → snap7/S7Session → Monitor._monitor → WS {type:"data",deviceId,ts,values}
     → 前端 onData → state.snapshot → 总览/数据/报警/智能体
     → eval_alarms → alarms.json → TTS / Dify 智能体
```

**V1 只做两个扩展点：**

### 扩展点 1：设备模型增加 `kind` 字段（向后兼容）

`devices.json` 中每台设备增加一个可选字段：

```json
{
  "id": "cell-01",
  "name": "YL-569 上下料工作站",
  "kind": "cell",
  "ip": "【待填:PLC IP】",
  "rack": 0, "slot": 1, "port": 102,
  "pollInterval": 2,
  "variables": [ ... ],
  "scene": { "layout": "yl569-v1" }
}
```

兼容性约束：
- `kind` 缺省或 `"plc"` 的设备走原有路径，行为完全不变。
- 变量表 `variables[]` 结构不变，仍用 `name` 作为键；V1 用命名空间约定区分来源：`robot.*` / `cnc.*` / `vision.*` / `plc.*`。
- 现有 431 项测试中涉及设备配置的断言不受影响。

### 扩展点 2：`Monitor` 增加 `cell` 分派分支

在 `bridge.py` 的 `Monitor._monitor()` 内（当前第 1115 行附近），把读取来源改为按 `kind` 分派：

```
if DEMO:                → demo_values(cfg)                  # 现有，不变
elif kind == "cell":    → await self._poll_cell(dev_id, cfg) # 新增
else:                   → S7Session.read(...)                # 现有，不变
```

`_poll_cell()` 的职责（新增方法，约 30 行）：
1. 复用现有 `S7Session` + 单线程执行器读取 PLC 变量（不新建连接机制）。
2. 若配置了外部适配器（见第 3 节），并行读取并用 `data` 帧合并；适配器异常只记录日志，不中断 PLC 读取。
3. 合并后的 `values` 仍走现有 `broadcast({type:"data",...})` 和 `eval_alarms()`。

**关键收益**：报警判定、确认/静音、TTS 播报、Dify 智能体方案、历史落盘、跨端同步全部自动复用，零新增代码。

---

## 2. 数据契约：不新增 WS 帧类型

沿用现有帧：

```json
{ "type": "data", "deviceId": "cell-01", "ts": 1730000000000,
  "values": {
    "robot.step": 3,
    "robot.busy": 1,
    "robot.alarm": 0,
    "cnc.mode": "MEM",
    "cnc.running": 1,
    "cnc.program": "O0012",
    "vision.ok": 1,
    "vision.ng": 0,
    "plc.cycleDone": 1
  }}
```

约定：
- `values` 的键名由变量表 `name` 决定，前端 3D 按 `robot.*` / `cnc.*` / `vision.*` 取数。
- 变量缺失时前端显示"未接入"，不显示 0。
- 布尔量统一用 `0/1`（与现有 `isAlarm` 判定一致）。
- 卡步检测复用现有 `stallMinutes` 字段：给 `robot.step` 配置 `stallMinutes: 3`，步号 3 分钟不变即触发 `stall` 报警。

**待填卡点**：上述变量是否已在 S7-1200 中存在（机器人/CNC/视觉是否都已把状态送给 PLC）。若不存在，见第 3 节备选路径。

---

## 3. 采集层：主路径 + 备选路径

### 主路径（默认，优先实施）

PLC 作为汇聚点：机器人握手信号、CNC 运行状态、视觉 OK/NG 全部由 S7-1200 收集，bridge 通过现有 snap7 读取。

优点：零新协议、零新授权、零新依赖；现有测试与前端完全兼容。
前提：现场 PLC 变量表中能找到这些状态（或可低成本增加）。

### 备选路径（盘点后按需启用）

若某项状态 PLC 拿不到，增加一个独立适配器模块，放入 `bridge/adapters/`，不塞进 109 KB 的 `bridge.py`：

| 适配器 | 数据源 | 依赖 | 触发条件 |
|---|---|---|---|
| `cnc.py` | 0i-MF Plus | FOCAS2 选件 + fwlib32/64 DLL 授权 | PLC 无 CNC 状态 |
| `robot.py` | R-30iB Mate Plus | 已购选件决定路径（OPC UA / Socket+KAREL / Modbus TCP / PCDK） | PLC 无机器人状态 |
| `vision.py` | VisionMaster 结果 | 协议待确认 | 视觉结果未进 PLC |

统一适配器接口（新增 `bridge/adapters/base.py`）：

```python
class Adapter:
    name: str
    async def read(self) -> dict:   # 返回 {变量名: 值}；异常由调用方 fail-soft
        ...
    async def close(self) -> None:
        ...
```

约束：
- 适配器只读，不提供任何写方法。
- 单适配器超时上限 2 秒，超时返回空字典并记日志。
- 适配器通过配置文件 `bridge/cell-config.json` 启用，默认全部关闭。

---

## 4. 前端：新增"孪生"标签页

### 4.1 页面结构

在 `index.html` 左侧窄轨增加一个标签（建议放在"数据"之后）：

```html
<button class="tab-btn" data-tab="twin" type="button">
  <svg ...><!-- 立方体图标 --></svg>
  <span>孪生</span>
</button>
```

新增 `<section id="view-twin" class="view">`：
- 顶部：设备选择沿用现有 `quick-device-btn` 逻辑；只显示 `kind == "cell"` 的设备。
- 主体：3D 画布容器 `<canvas id="twin-canvas">`。
- 侧栏：当前步号、步号停留时长、各单元状态灯（机器人/CNC/视觉/PLC）、活跃报警。
- 底部：说明条——"示意模型，非精确姿态；数据来源：S7-1200 实时读取"。

### 4.2 3D 场景：Blender 建模 → glTF → Three.js

**这是标准流水线，可行且优于程序化几何体**：外观可精细复刻现场设备，且关节层级一次建好后，未来拿到关节角可直接驱动，无需重建模型。

- 流程：`Blender 建模 → 导出 GLB → Three.js GLTFLoader 加载 → 按节点名改状态色`。
- 引擎：Three.js **本地 vendor 化**（`js/vendor/three.module.js` + `js/vendor/GLTFLoader.js`），不走 CDN（PWA 离线要求）。

**模型来源（按可获得性排序）**

1. FANUC 官方 M-10iD/12 3D CAD（STEP/IGES）→ Blender 导入 → 简化 → 导出 GLB；机床/料架按现场照片建模。
2. 你已有 Blender 模型 → 按下方命名契约整理层级 → 导出 GLB。
3. 用随附脚本 `models/build_cell_model.py` 生成带关节层级的示意模型，先跑通链路，再替换精细模型。

**关节层级契约（关键，V1 就必须建对）**

即使 V1 不回放姿态，也必须按父子层级建模，未来拿到关节角可直接驱动：

```
Robot_Root (Empty, 底座中心)
  └─ Robot_J1 (Empty, J1 转轴, 绕 Z)
      └─ Robot_J2 (Empty, 绕 Y)
          └─ Robot_J3 → Robot_J4 → Robot_J5 → Robot_J6 → Robot_TCP (Empty, 法兰中心)
```

**节点命名契约**（Three.js 用 `getObjectByName` 取对象；缺失节点时显示"未接入"，不报错）：

| 节点名 | 用途 |
|---|---|
| `Robot_J1` … `Robot_J6` | 六关节枢轴（V1 不用，预留驱动） |
| `Robot_TCP` | 末端法兰/夹爪位置 |
| `CNC_Door` / `CNC_Spindle` | 门开关 / 主轴状态 |
| `Rack_C1`…`Rack_C4` / `Rack_B1`…`Rack_B4` | 8 工位占用 / OK-NG 色块 |
| `Fence_Left` / `Fence_Rear` | 静态围栏 |

**导出设置**：glTF 2.0 Binary（`.glb`）、Y-up、应用变换、不含相机/灯光、纯色材质无贴图、目标体积 < 2 MB（手机加载）。

- 状态表达：
  - 设备正常/待机/报警 → 状态色（绿/灰/红）
  - 当前步号 → 对应单元高亮描边
  - 卡步 → 该单元闪烁 + 报警条
  - 视觉 OK/NG → 料架对应工位色块
- 性能约束（手机）：像素比上限 2、不开阴影、面数 < 2 万、画布按需渲染（仅 twin tab 激活时）。
- 降级：GLB 加载失败 → 显示"模型未加载"提示，状态面板照常工作；不伪造模型位置。

### 4.3 数据接入

复用现有 `state.snapshot[devId].values`（`app.js` 第 297 行已写入），新增 `js/twin.js`：

```js
// 伪代码
Twin.render(state.snapshot[devId].values, sceneObjects);
```

不新增 WS 监听、不改 `onData()`（仅在 `scheduleRender()` 触发的重绘里调用 Twin.render）。

### 4.4 静态资源清单

`sw.js` 的 `SHELL` 数组需增加：`/js/twin.js`、`/js/vendor/three.module.js`、`/js/vendor/GLTFLoader.js`、`/models/cell.glb`、`/css/twin.css`。
SW 版本 v33 → **v34**（触发一次自动重载，避免旧 JS 导致按钮无响应，延续已知缓存坑的修复策略）。
`deploy/` 目录同步后再发布。GLB 是静态资源，纳入 SW 缓存以便断网后仍能显示模型。

---

## 5. 报警与智能体：全部复用，零新增

| 能力 | 复用方式 |
|---|---|
| Bool 报警 | 变量标 `isAlarm: true` |
| 卡步报警 | `robot.step` 标 `stallMinutes: 3` |
| 数值越限 | 现有 `isKey` + `limitHigh/limitLow` |
| 确认/静音 | 现有 `/api/alarms/*`，跨端同步 |
| 语音播报 | 现有 TTS，两段式播报 |
| 处置方案 | 现有 Dify 智能体 + 对策库 |
| 历史 | 现有 `alarms.json` |

这意味着：一个"机器人卡步 3 分钟"的报警，会自动播报、自动触发 Dify 生成处置建议、手机上可确认静音——无需写任何新代码，只需在变量表里配一个字段。

---

## 6. 存储与部署

- 不新增数据库。设备配置进 `devices.json`，状态进现有 `state.snapshot` / `state.trends`，报警进 `alarms.json`。
- 3D 场景布局用固定标识 `scene.layout = "yl569-v1"`，场景代码内置，V1 不做可视化布局编辑器。
- 部署：工控机运行 `启动桥接.bat`；手机同网段访问 `http://【待填:工控机IP】:8080`。
- 远程访问：Tailscale 已验证可用，V1 不需要额外配置（延续 `TAILSCALE_SETUP.md`）。

---

## 7. 测试计划（保持 431 项全绿）

| 套件 | 新增测试 | 数量 |
|---|---|---|
| `test_lib.test.cjs` | 状态映射纯函数：变量名约定、缺失值显示"未接入"、状态色映射 | ~8 |
| `audit_static.test.cjs` | SW 版本 ≥ v34、twin 静态资源在 SHELL 列表、deploy 与源码字节一致 | ~4 |
| `test_bridge.py` | `kind:"cell"` 分派、适配器 fail-soft、卡步 stall 报警、变量命名空间合并 | ~12 |
| `e2e/test_app.py` | twin 标签切换、3D 画布渲染、状态色更新、无设备时降级提示 | ~8 |

回归要求：四套全绿方可提交。新增测试使用独立端口与独立 Context，不触碰用户 `data/` 运行时数据（延续现有 E2E 约定）。

---

## 8. 实施切片（每切片可独立验收）

| 切片 | 内容 | 验收标准 |
|---|---|---|
| S1 | 设备模型 `kind` + `_poll_cell` 分派 + 变量命名空间 | 工作站作为设备注册，数据页能读到 `robot.step` 等变量；原设备行为不变；测试全绿 |
| S2a | Blender 建模 + 导出 GLB（按命名契约） | GLB 节点名与设计契约一致；体积 < 2 MB；手机浏览器加载无报错 |
| S2b | twin 标签页 + GLTFLoader 加载 + 状态色映射 | 手机浏览器打开孪生页，模型显示且随实时数据变色/高亮；断网仍能显示模型 |
| S3 | 卡步报警 + TTS + 智能体复用 | 人为让步号 3 分钟不变，触发报警并播报，手机端可确认静音 |
| S4（条件） | 适配器 `cnc.py` / `robot.py` / `vision.py` | 仅在 S1 盘点发现 PLC 缺状态且选件确认后启用 |

每个切片完成后：跑全套测试 → commit + push → 等待用户确认后再发布 Cloudflare（延续用户既定流程）。

---

## 9. 开工前必须回填的卡点

| # | 待填项 | 去哪查 | 卡住什么 |
|---|---|---|---|
| 1 | PLC 变量表：机器人步号/忙/报警、CNC 状态/程序号、视觉 OK/NG 是否已在 S7-1200 中 | TIA Portal 或现场电气柜 | 决定走主路径还是备选路径 |
| 2 | S7-1200 IP、rack/slot | TIA Portal 设备视图 | 设备注册必需 |
| 3 | PLC 与机器人/CNC 的握手信号定义 | 机器人程序 + PMC 梯形图 | 变量映射必需 |
| 4 | 工控机 IP | `ipconfig` | 手机访问地址 |
| 5 | 上下料实际步骤编号表 | 机器人程序 | 3D 高亮映射、卡步阈值 |
| 6 | 小车是否固定 | 现场判断 | 3D 基准是否需要偏移配置 |

其中第 1 项决定 S1 能否开工；第 3、5 项决定 S2 的状态映射是否准确。

---

## 10. 变更文件清单（实施时）

| 文件 | 变更 |
|---|---|
| `bridge/bridge.py` | `Monitor._monitor` 增加 cell 分派；新增 `_poll_cell` |
| `bridge/adapters/base.py` | 新增：适配器接口（S4 时才创建） |
| `bridge/cell-config.json` | 新增：适配器开关（S4 时才创建） |
| `index.html` | 增加 twin 标签与 view 容器 |
| `js/twin.js` | 新增：GLTFLoader 加载、3D 场景、节点名状态映射 |
| `js/vendor/three.module.js` | 新增：本地 Three.js |
| `js/vendor/GLTFLoader.js` | 新增：本地 glTF 加载器 |
| `models/cell.glb` | 新增：Blender 导出的工作站模型（按命名契约） |
| `models/build_cell_model.py` | 新增：Blender 建模脚本（生成示意模型，可重跑） |
| `css/twin.css` | 新增：孪生页样式 |
| `js/app.js` | 极小改动：twin 标签激活时触发 Twin.render |
| `sw.js` | SHELL 增加新资源；版本 v33 → v34 |
| `tests/*` | 新增约 32 项测试 |
| `deploy/` | 发布前同步 |

---

## 11. 已知风险

1. **机器人小车未固定**：推动后机器人与机床相对位置变化，3D 示意对位失准。缓解：`scene.layout` 增加 `offsetX/offsetY` 配置项；建议现场加定位销或地面标线。
2. **双气爪未装机**：末端 TCP 未标定，V1 不画夹爪姿态，只画占用状态。
3. **安全围栏不完整**：机器人与机床之间敞开。此项属设备安全，不在孪生项目内，但自动运行前必须补齐。
4. **PLC 变量不足**：若机器人/CNC 状态未进 PLC 且选件也未购，V1 只能显示 PLC 本体状态；需如实告知，不得用推测值填充。
5. **bridge.py 单文件已 2161 行**：新增逻辑控制在分派分支与独立模块，避免继续膨胀。
