# 手绘发束分析与局部编辑

Blender 中的连续宽面、分叉、参考图描线和肩背支撑见 [Flow Hair](blender-flow-hair.md)。该插件独立运行，不增加 MCP 工具。

## 选择工具集

在 MCP 启动参数的 `--lab` 路径后追加 `"--profile", "hair"`，或将末项改成 `"compact"`。启动参数在重新连接服务后生效。更换服务前请保存工作，同一副本只允许一个服务占用。

| 模式 | 工具数 | 范围 |
|---|---:|---|
| `hair` | 42 | 副本会话、通用参数和预设、发束与发骨、批量精确点/法线与空间查询、离线发层分离、静态/动态穿模与透光检查、共享材质颜色、截图、另存和 VRM 导出 |
| `compact` | 69 | 包含 hair，另有身高、配饰、表情、常用服装与纹理操作 |
| `full` | 175 | 默认，含现有窗口连接、换装工程、离线衣物分析、原生内省和旧接口 |

`get_status` 给出当前 tool_profile、tool_count 和 toolset_hash。`get_help(topic="tools")` 按当前模式列名，批处理只调用已注册工具。精简模式用于控制客户端加载量，通用参数仍可访问其他领域，不能当作权限隔离。两个精简模式都保留了模型令牌、检查、历史、恢复和另存入口。

### 接口重叠审查

- `list_hair_presets`、`list_clothing_presets` 分别转调 `list_presets` 的 hair 和 clothing，使用默认的 owned_only=true 和空搜索。`apply_hair_preset`、`apply_clothing_preset` 对应 `apply_preset` 默认 preserve_material=false。精简模式使用通用接口。源码见 [tools_parameters.py](../vroid_mcp/tools_parameters.py)。
- face、body、clothing 的专用滑杆接口与通用参数接口有交集，但原生操作、输入校验、分页和返回结构存在差异。保留完整模式的旧入口。两个精简模式都保留 list_face_params，兼容取模型令牌的既有流程。
- `list_hair_nodes` 提供可编辑节点树，`list_hair_groups` 提供经归属核对的组、完整发束路径和折线统计。共享材质分配与共享颜色通道编辑也有各自的目标。不能只按名称相似度合并。
- `get_height` 读取实时身体高度，`vroid_measure` 还检查渲染器范围及骨骼标记。普通模型与换装工程有不同令牌、保存格式和编辑状态。纹理预览与真正落笔的副作用不同。
- 没有采集用户调用频率，未将低频猜测作为移除工具的依据。

## shape_brush_hair

仅用于服务拥有的独立副本。先取得模型令牌，调用 `list_hair_groups`，选择同一 brush 组的 scope 与 1 至 32 个 strands[].id。顺序由调用者指定，尤其要确认所选方向与预期左右顺序一致。不要混用其他组、旧模型或预设切换前的 ID。

1. 省略 shape 和 apply_preview，读取折线长度、逐点转角、最大转角所在弧长比例、离散曲率峰值，以及形状最接近的最多 8 对发束。每对沿弧长等距重采样 33 点，减去平均平移量后计算位置均方根差。方向和尺度保留。mid_gap_mm 是弧长中点间距，无法据此判断发片是否穿插。
2. 加入 shape 得到数值预览和 preview_sha256。无变化时摘要为空。示例值需按实际模型调整。

```json
{
  "expected_model": "<model_token>",
  "category": "HairBack",
  "scope": "<brush group scope>",
  "strand_ids": ["<first strand id>", "<second strand id>"],
  "shape": {
    "start": 0.09, "end": 0.9, "pin_tip": true,
    "axis": [1, 0, 0], "spread_mm": 14, "lift_mm": 10,
    "wave_mm": 10, "cycles": 1.1, "stagger_deg": 38, "twist_deg": 15
  }
}
```

3. 确认后原样重发，另加 `apply_preview`，值为刚返回的摘要。模型令牌、组快照、顺序或参数变化会令旧摘要失效。最多移动 512 个控制点。发生 partial、uncertain 或超时须停止，先检查状态，禁止自动重放。
4. 检查 ok、settled 和 affected_points，拍摄 upper_back、back 和斜视图。确认后使用 save_as 另存。原生命令数不保证等于撤销次数。保存后用新进程复核。

start/end 使用每根发束自身的弧长比例。默认锁住根梢，窗口中间作用最大。自由末端需 pin_tip=false 且 end=1。shift_mm 平移、spread_mm 首末束总展开量和 wave_mm 正弦波幅均沿归一化的组内 axis。cycles 是区间内周期数，phase_deg 是初相，stagger_deg 是每束递增的相位。lift_mm 沿原生法线，twist_deg 绕原控制折线的局部切向旋转法线。毫米值按引导局部米坐标换算，未乘引导变换。根、UV、材质、未选择点保持原值。稀疏控制点可能无法表达高频波形。

本工具独立实现控制折线变形。它不会拆分网格、生成共享顶点、检测实际三角面碰撞或修改贴图。造型研究参考 [Tressform](https://github.com/Lynays/tressform)，未打包其 Skill 材料和脚本。


## 分离互穿的发片

在副本 `saves/` 放入未合并发束的 VRM 1.0。先用 `inspect_vrm_hair_collisions` 确认导出的网格名，按造型选定同一局部的内外两层。下例用 `separate_vrm_hair_layers` 预览后脑一处调整。

```json
{
  "filename": "before.vrm",
  "outer": ["Hair010", "Hair011"],
  "inner": ["Hair020"],
  "direction": [0, 0, -1],
  "clearance_mm": 2,
  "inner_share": 0.25,
  "spread_mm": 16,
  "max_move_mm": 15
}
```

- `direction` 指向外层，正立静止坐标中 +Y 向上、+Z 朝脸。按区域分别处理，左右两侧通常需要不同方向。两组网格名不得重复，合计最多 64 束。需要移动的每束限单一图元、最多 4096 顶点，不能有形态键或共享网格实例。
- 工具沿指定方向投影三角形，用重叠多边形顶点的深度差计算位移，包括只有边相交的情况。间距沿投影方向测量。所有投影重合区都参与计算，包含发根和隐藏搭接。平行于视线的退化投影可能漏检。`inner_share` 是内层分摊比例，默认 0 固定内层。`spread_mm` 控制邻近顶点的平滑范围。
- 先比较 `before` 和 `after` 中的目标发层、皮肤、周边发束交段，再核对 `moves` 的位移。若 `blockers` 列出残留横穿、皮肤横穿或间距不足，工具不会写文件。检查选层、方向和位移上限。周边统计只作提示，可能出现局部新交线。
- 确认后在相同参数中添加 `"output": "after.vrm"`。只新建文件，保留权重、材质、弹簧参数与拓扑。不会改写原生工程，也不会在引擎里增加实时约束。多层可从内向外逐次处理，每次都要复查之前分开的发层。
- 分别用 `inspect_vrm_hair_dynamics` 检查 `regular` 和 `fast`，传入 `"filename": "after.vrm", "layer_pair": [["Hair010", "Hair011"], ["Hair020"]], "check_stride": 1`。返回的 `layer_crossings.hits` 按帧列出两组间严格横穿，顶层 `hit_frames` 仍只报告皮肤。另看多角度轮廓、缝隙与发根，实际效果取决于播放引擎及动作。

## 离线检查 VRM 发片

[inspect_hair_geometry.py](../tools/inspect_hair_geometry.py) 可单独运行，无需启动编辑器或 Blender，也不注册 MCP 工具。先在 VRoid 导出 VRM 1.0，建议关闭头发合并与减面，保留材质名称。通过普通模型的 `export_vrm` 导出时可传入 `options={"combine_hair":false,"hair":0}`，核对返回的 effective 和 warnings。多版对照需使用一致的导出设置、角色和服装。

在仓库根目录运行，第一份文件为基准，输出必须是新目录。可以只传一份，最多六份。

```powershell
.\.venv\Scripts\python.exe tools\inspect_hair_geometry.py original.vrm adjusted.vrm --out review --pitch 0.5 --focus -130 -35 45
```

- `--pitch` 是每个采样格的边长，单位毫米，允许 0.5 至 4，默认 1。格子越小，越能发现窄缝，也越耗时。
- `--focus` 指定相对头骨原点的最低 Y、最高 Y 和左右半宽，单位毫米。上例检查头骨以下 35 至 130 毫米、左右各 45 毫米的长发中段。短发可向上移动，例如 `--focus 0 100 70`。
- 打开 `review/index.html`，保留相邻数字子目录。可切换覆盖、局部放大、分色、投影层数、交线，拖动高度滑块查看 25 层水平截面，选择某个发片高亮。横截面内金色为高亮目标，图中下方靠近后脑。
- `report.json` 包含文件哈希、坐标、部件表、逐行开口、遮挡材料和交线统计。图元编号是 parts 数组下标，-1 表示背景。每个子目录的 `sections.json` 按高度保存 [图元编号, x1, z1, x2, z2]。`crossings.npz` 的 parts 和 endpoints_mm 逐行关联图元对与三角面交线端点。
- 对比只接受名称、图元序号及材质一致的导出，非头发几何按 0.01 毫米容差检查。变化图元可能包含拓扑或顶点排序变化。导出的 Hair 编号不能直接传给原生发束编辑工具。

### 如何判断开口和交叠

从 -Z 向 +Z 做背面正交投影，画面向右为 -X。每个采样格按深度选择最靠近观察者的表面。gap_mm2 只计算检查范围内同一行两侧都有可见发片的非头发格。no_hair_mm2 是其中连后层也没有头发的面积。backing_mm2 给出开口后方的最近非头发图元。previous_cover_mm2 指出基准版本中曾覆盖新增开口的发片。max_gap_mm 按区域内单行最长连续开口计算。狭于采样间距的缝可能漏检。

投影层数按覆盖该格的不同头发图元计数，含遮挡层。同一图元内部多次折返仍计一层。后脑覆盖以眼骨以上且位于头骨后方的皮肤投影作为近似，缺少皮肤样本时该比例为空。这里没有按纹理透明度或着色器裁剪，只适用于静态几何诊断。

交线统计只包含不同头发图元之间双向穿过对方平面、交段长度为正的三角面对。相切、贴边、共面、同一图元内部的自交均不计。总长度逐三角面对累加，重合交段可能重复，包含根部和隐藏层。头发合并后会丢失图元间关系。请结合可见开口、截面和原生截图评价，不要把交线数量作为美术合格线。

支持保留 VRoid 常规头发、皮肤材质命名、眼骨、颈骨和头骨的正立 VRM 1.0。按默认静止姿势计算蒙皮，最多四个权重，不处理非零默认表情、弹簧仿真或动态穿插。
