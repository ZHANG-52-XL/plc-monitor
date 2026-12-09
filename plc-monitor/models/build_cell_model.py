"""
Blender 脚本：生成 YL-569 上下料工作站示意模型，导出 GLB 供 Three.js 加载。

用法（在本机 Blender 中执行）：
  1. 打开 Blender
  2. Scripting 工作区 → Open → 选本文件 → Run Script
  或命令行：blender --background --python build_cell_model.py

输出：与本脚本同目录的 cell.glb

重要：
- 尺寸为示意值，现场实测后修改下方「尺寸常量」区，重跑即可。
- 节点名严格遵守 TWIN_DESIGN_V1.md §4.2 的命名契约，不要改动——
  Three.js 用 getObjectByName 取节点做状态映射，改名会导致映射失效。
- 关节层级已按 J1→J6 父子关系建好，未来拿到关节角可直接驱动，无需重建模型。
- 本脚本只生成几何与材质，不写任何设备数据，不涉及 PLC/机器人/CNC 控制。
"""

import bpy
import math
from pathlib import Path

# ---------------------------------------------------------------- 尺寸常量（米）
# 现场实测后改这里，重跑脚本即可。原点 = 机器人底座中心。
ROBOT_BASE = (0.0, 0.0, 0.0)
ROBOT_J1_Z = 0.42       # J1 转轴高度
ROBOT_J2_Z = 0.18       # J2 相对 J1
ROBOT_ARM_LEN = 0.55    # 大臂长度（示意）
ROBOT_FOREARM_LEN = 0.48
ROBOT_WRIST_LEN = 0.16
ROBOT_TOOL_LEN = 0.18

CNC_POS = (1.05, 0.0, 0.0)      # 机床中心相对机器人
CNC_SIZE = (0.75, 0.62, 1.35)   # 机床外形 宽×深×高

RACK_POS = (-0.85, 0.0, 0.0)    # 料架中心
RACK_COLS = 4                   # C1-C4 / B1-B4
RACK_ROWS = 2
RACK_SLOT = 0.16                # 工位间距
RACK_SLOT_SIZE = 0.10

FENCE_SIZE = (2.8, 2.2, 1.6)    # 围栏范围 宽×深×高

OUT_NAME = "cell.glb"

# ---------------------------------------------------------------- 材质
def material(name, rgba, metallic=0.0, roughness=0.75):
    m = bpy.data.materials.new(name=name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    return m

MAT_ROBOT = material("Robot_Yellow", (0.96, 0.72, 0.06, 1.0), 0.2, 0.5)
MAT_METAL = material("Metal_Grey", (0.62, 0.67, 0.72, 1.0), 0.6, 0.45)
MAT_CNC = material("CNC_White", (0.88, 0.90, 0.92, 1.0), 0.1, 0.7)
MAT_GLASS = material("CNC_Glass", (0.20, 0.32, 0.42, 1.0), 0.3, 0.25)
MAT_RACK = material("Rack_Blue", (0.16, 0.38, 0.62, 1.0), 0.2, 0.6)
MAT_SLOT = material("Slot_Orange", (0.94, 0.56, 0.20, 1.0), 0.1, 0.7)
MAT_FENCE = material("Fence_Yellow", (0.95, 0.78, 0.10, 1.0), 0.1, 0.7)

# ---------------------------------------------------------------- 几何工具
def add_empty(name, parent=None, loc=(0, 0, 0)):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.empty_display_type = "PLAIN_AXES"
    obj.empty_display_size = 0.08
    obj.location = loc
    if parent:
        obj.parent = parent
    return obj

def add_box(name, size, loc, mat, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    if parent:
        obj.parent = parent
    return obj

def add_cylinder(name, radius, depth, loc, mat, parent=None, rot=None):
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=radius, depth=depth, location=loc)
    obj = bpy.context.object
    obj.name = name
    if rot:
        obj.rotation_euler = rot
    obj.data.materials.append(mat)
    if parent:
        obj.parent = parent
    return obj

# ---------------------------------------------------------------- 清空场景
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
for block in (bpy.data.meshes, bpy.data.materials, bpy.data.curves):
    for item in list(block):
        if item.users == 0:
            block.remove(item)

# 重新建材质（清空会删掉上面创建的）
MAT_ROBOT = material("Robot_Yellow", (0.96, 0.72, 0.06, 1.0), 0.2, 0.5)
MAT_METAL = material("Metal_Grey", (0.62, 0.67, 0.72, 1.0), 0.6, 0.45)
MAT_CNC = material("CNC_White", (0.88, 0.90, 0.92, 1.0), 0.1, 0.7)
MAT_GLASS = material("CNC_Glass", (0.20, 0.32, 0.42, 1.0), 0.3, 0.25)
MAT_RACK = material("Rack_Blue", (0.16, 0.38, 0.62, 1.0), 0.2, 0.6)
MAT_SLOT = material("Slot_Orange", (0.94, 0.56, 0.20, 1.0), 0.1, 0.7)
MAT_FENCE = material("Fence_Yellow", (0.95, 0.78, 0.10, 1.0), 0.1, 0.7)

# ---------------------------------------------------------------- 机器人（关节层级）
# 层级：Robot_Root → J1 → J2 → J3 → J4 → J5 → J6 → TCP
# 每个关节是 Empty 枢轴，几何体作为子节点挂在其下。
root = add_empty("Robot_Root", loc=ROBOT_BASE)
add_box("Robot_BaseBody", (0.34, 0.34, ROBOT_J1_Z * 0.6),
        (0, 0, ROBOT_J1_Z * 0.3), MAT_ROBOT, root)

j1 = add_empty("Robot_J1", root, (0, 0, ROBOT_J1_Z))
add_cylinder("Robot_J1_Body", 0.14, 0.16, (0, 0, 0), MAT_METAL, j1)

j2 = add_empty("Robot_J2", j1, (0.06, 0, ROBOT_J2_Z))
add_box("Robot_UpperArm", (0.16, 0.14, ROBOT_ARM_LEN),
        (0, 0, ROBOT_ARM_LEN / 2), MAT_ROBOT, j2)

j3 = add_empty("Robot_J3", j2, (0, 0, ROBOT_ARM_LEN))
add_box("Robot_ForeArm", (0.12, 0.11, ROBOT_FOREARM_LEN),
        (0, 0, ROBOT_FOREARM_LEN / 2), MAT_ROBOT, j3)

j4 = add_empty("Robot_J4", j3, (0, 0, ROBOT_FOREARM_LEN))
add_cylinder("Robot_J4_Body", 0.07, 0.12, (0, 0, 0), MAT_METAL, j4)

j5 = add_empty("Robot_J5", j4, (0, 0, ROBOT_WRIST_LEN))
add_box("Robot_Wrist", (0.09, 0.09, ROBOT_WRIST_LEN),
        (0, 0, ROBOT_WRIST_LEN / 2), MAT_ROBOT, j5)

j6 = add_empty("Robot_J6", j5, (0, 0, ROBOT_WRIST_LEN))
add_cylinder("Robot_J6_Flange", 0.06, 0.05, (0, 0, 0.02), MAT_METAL, j6)

tcp = add_empty("Robot_TCP", j6, (0, 0, 0.05))
add_box("Robot_Tool", (0.10, 0.08, ROBOT_TOOL_LEN),
        (0, 0, ROBOT_TOOL_LEN / 2), MAT_METAL, tcp)

# ---------------------------------------------------------------- 数控机床
cnc = add_empty("CNC_Root", loc=CNC_POS)
add_box("CNC_Body", CNC_SIZE, (0, 0, CNC_SIZE[2] / 2), MAT_CNC, cnc)
add_box("CNC_Door", (CNC_SIZE[0] * 0.72, 0.03, CNC_SIZE[2] * 0.58),
        (0, -CNC_SIZE[1] / 2 - 0.01, CNC_SIZE[2] * 0.48), MAT_GLASS, cnc)
add_cylinder("CNC_Spindle", 0.05, 0.22,
             (0, 0, CNC_SIZE[2] * 0.72), MAT_METAL, cnc)

# ---------------------------------------------------------------- 料架（8 工位）
rack = add_empty("Rack_Root", loc=RACK_POS)
add_box("Rack_Frame", (RACK_COLS * RACK_SLOT + 0.1, RACK_SLOT * RACK_ROWS + 0.1, 0.05),
        (0, 0, 0.02), MAT_RACK, rack)
for row in range(RACK_ROWS):
    for col in range(RACK_COLS):
        prefix = "C" if row == 0 else "B"
        name = "Rack_%s%d" % (prefix, col + 1)
        x = (col - (RACK_COLS - 1) / 2) * RACK_SLOT
        y = (row - (RACK_ROWS - 1) / 2) * RACK_SLOT
        add_box(name, (RACK_SLOT_SIZE, RACK_SLOT_SIZE, 0.04),
                (x, y, 0.06), MAT_SLOT, rack)

# ---------------------------------------------------------------- 围栏（示意立柱 + 横杆）
fence = add_empty("Fence_Root", loc=(0, 0, 0))
fw, fd, fh = FENCE_SIZE
# 左侧围栏
left = add_empty("Fence_Left", fence, (-fw / 2, 0, 0))
for y in (-fd / 2, 0, fd / 2):
    add_box("Fence_Left_Post_%s" % y, (0.05, 0.05, fh), (0, y, fh / 2), MAT_FENCE, left)
add_box("Fence_Left_Rail", (0.04, fd, 0.04), (0, 0, fh * 0.7), MAT_FENCE, left)
# 后侧围栏
rear = add_empty("Fence_Rear", fence, (0, fd / 2, 0))
for x in (-fw / 2, 0, fw / 2):
    add_box("Fence_Rear_Post_%s" % x, (0.05, 0.05, fh), (x, 0, fh / 2), MAT_FENCE, rear)
add_box("Fence_Rear_Rail", (fw, 0.04, 0.04), (0, 0, fh * 0.7), MAT_FENCE, rear)

# ---------------------------------------------------------------- 导出 GLB
out = Path(__file__).resolve().parent / OUT_NAME
bpy.ops.export_scene.gltf(
    filepath=str(out),
    export_format="GLB",
    export_yup=True,           # glTF 约定 Y-up，Three.js 直接可用
    use_selection=False,
    export_cameras=False,
    export_lights=False,
    export_apply=True,
)
print("模型已导出：%s" % out)
print("节点契约：Robot_J1..J6 / Robot_TCP / CNC_Door / CNC_Spindle / Rack_C1..C4 / Rack_B1..B4 / Fence_Left / Fence_Rear")
