# VRM 服装分析与批量导出

更新依赖后重启 MCP 服务。已有环境可执行 `python -m pip install -r requirements.txt` 或 `uv pip install -r requirements.txt`。分析依赖 NumPy 与 Pillow，无需安装 Godot 或 Blender。所有文件名限定在当前实验室的 `saves/` 下，输出必须使用新文件名。不要把私有模型、贴图或包含授权信息的报告提交到仓库。

## 离线分析与拆件

以下操作无需启动 Studio。输入应为 VRoid 导出的自包含 VRM 1.0，保持独立材质，比较时采用同一角色、体型和导出精度。单文件限制为 256 MiB，单个 accessor 最多 200 万项，皮肤图最多 4096² 像素。当前按三角面、非稀疏属性和 VRoid 命名解析。遇到已合并皮肤、任意第三方骨架、材质同名或未知语义时请检查报告。

| 工具 | 示例参数 | 读结果 |
| --- | --- | --- |
| `inspect_vrm_garments` | `{"filename":"hoodie.vrm"}` | 查看 grouped_items、mesh_nodes 与 diagnostics。同一槽的多个表面归组，可能含多层衣服 |
| `compare_vrm_skeletons` | `{"base":"base.vrm","variant":"hoodie.vrm","slot":"tops"}` | 比较非零权重骨、辅助骨父链、静止姿态和逆绑定矩阵。查看 conflicts、item_springs 和 referenced_collider_groups |
| `analyze_vrm_mask` | `{"base":"base.vrm","variant":"hoodie.vrm"}` | 分开检查删面与贴图透明。blocked 为真时不返回可用遮罩 |
| `compose_vrm_masks` | `{"base":"base.vrm","masks":[]}` | 传入当前穿戴各件的 mask 对象，重新计算隐藏并集。空列表恢复全部三角面 |
| `extract_vrm_garment` | `{"filename":"hoodie.vrm","slot":"tops","output":"hoodie.glb"}` | 生成仅含该槽几何、骨架、蒙皮和关联材质的独立 GLB |

可选槽位为 `tops`、`bottoms`、`shoes`、`inner`、`onepiece`、`accessory`。检查、骨架对比和拆件接受 `mapping`，例如 `{"by_material":{"MyJacket":"tops"},"by_node_surface":{"Body:2":"bottoms"}}`。先查真实节点和表面。人工映射只能明确归属，不能还原合并过的几何。

鞋跟抬高时可按需启用骨架对比的 `normalize_hips_y` 和遮罩分析的 `shoes`。后者以 UV 匹配、上身偏差和脚踝范围筛查重拓扑，并把明显移动的面列为候选遮罩。仅用于已知同一体型的鞋，仍需人工复核。三角面编号绑定底身面序，禁止传给需要原生顶点编号的 `set_wear_body_occlusion`。

GLB 用于外部制衣。它保留静止骨架及被引用的纹理，可能带有共享图集。没有表情库、动画和弹簧模拟，不支持拆带形态键的服装。它不能直接作为 XWear 或原生自定义物品使用。先核对源模型许可与纹理内容，外部建模与 MToon 避坑原则见 [Blender 工作流](../BLENDER_SETUP.zh-CN.md#外部制衣与-mtoon-避坑原则)。

如需把已按模板骨架绑定好的单表面几何（`pos_bind`、`nrm_bind`、`uv`、`joints`、`weights`、`faces`）与 MToon 贴图重新封回 VRM 1.0，可调用内部 Python 模块 `vroid_mcp.garments.vrm_packer` 的 `pack_single_prim_vrm`（以及 `compute_welded_smooth_normals`、`audit_packed_vrm`）。它直接复用模板 VRM 的节点树与逆绑定矩阵，自动切换 `uint16`/`uint32` 索引，支持 `disable_outline=True/False` 双版描边输出，并在写入后自动执行 `validate_vrm` 校验；该辅助模块不新增 MCP 工具。

`vroid_mcp.garments.extractor` 在保持主 `semantic` 不变的前提下，为表面与分组摘要附加可选的 `sub_semantic` / `sub_semantics` 提示（如 `hosiery`、`bag`、`scarf`、`earclip`、`headset`、`shoe_with_sock`）。`vroid_mcp.garments.pose_fit.analyze` 可在 Python 侧传入 `category`（`tops`/`skirt`/`shoes`/`accessory_torso`/`accessory_head`）、`extra_targets` 与 `check_self_intersection=True`（UV 共点焊接后的非邻接三角面自交检测）；MCP 工具参数合同维持不变。需要给长发避让耳饰时，可使用 [`pipeline/tools/tuck_vrm_hair.py`](../pipeline/tools/tuck_vrm_hair.py) 按连通发束将遮耳发丝平移至耳背并保持头顶、刘海与鬓角不变。

## 权重修补与纸样悬垂

`vroid_mcp.garments.weight_inpaint.inpaint_garment_weights` 接受三角面网格、原始四通道 `joints` / `weights` 和目标 skin 的关节总数。把目标骨架 `J_Bip_C_Hips` 到 `J_Bip_C_Neck` 的静止距离用作 `rig_scale`，几何、骨点和素体采样使用同一静止坐标系。距离阈值和焊接容差都是该长度的比例。

- 有素体时传入 `body_pos`、`body_normals`、`body_joints`、`body_weights`。只用距离和法线同时通过的点作为传权锚点。`inpaint_mask` 可强制排除腋下、袖褶等容易误匹配的区域。
- 仅修补已有权重时传 `inpaint_mask`。`preserve_mask` 锁定已有权重，`weld_groups` 可隔离位置重合但拓扑独立的衣片。区别于共享位置的 UV 缝，独立衣片应分配不同分组。
- 输出四通道归一权重和匹配、修补及无锚点顶点数。无锚点的独立区域保留输入权重。检查此计数后再导出，避免将漏传区域当作已修复。

`vroid_mcp.garments.cloth_drape` 提供带固定点的 `taubin_smooth`、`preserve_edge_lengths` 和 `depenetrate_from_body`。最后一项以附近同向的素体采样法线做有限距离精修。`barycentric_project_uv_to_3d` 把低面网格的 UV 投影到悬垂结果，调用方保留原低面拓扑。逐裁片传入对应的 UV 图块，重叠且映射到不同位置、落在裁片外的点会报错。

Blender 后台入口 [`pipeline/tools/blender_pattern_drape.py`](../pipeline/tools/blender_pattern_drape.py) 接受 JSON 文件，直接使用 Blender Cloth 的缝合弹簧与重力求解。

```powershell
blender --background --factory-startup --python-exit-code 1 --python pipeline/tools/blender_pattern_drape.py -- job.json solved.json
```

每个 `panels` 元素提供 `name`、glTF Y-up `positions`、三角或四边 `faces`、逐顶点 `uv`，以及可选 `pins` 权重和 `low_uv`。`seams` 形如 `[[["left",1],["right",0]]]`，每条连接两个裁片端点。可选 `collider` 包含同坐标系的 `positions` 和三角 `faces`。用 `settings.collision_distance` 提供按目标骨架估算的米制碰撞距离，并遵循 Blender 的 0.001 m 下限。输出逐裁片高面坐标、UV、三角面和可选 `low_positions`，另报 `simulated_max_seam_gap` 和最终 `max_seam_gap`。设置 `close_seams: true` 可在投影前合拢相连的缝合顶点，保留完全固定的端点。

## 多表面 VRM 封装

`pack_multi_prim_vrm(template_vrm, surfaces, out_vrm, ...)` 的每个表面提供 `mesh_data`、`base_png`，并可独立指定 `material_name`、`shift_png`、`nrm_png`、`shading_toony`、`double_sided`、`alpha_mode`（`OPAQUE`、`MASK`、`BLEND`）和 `MASK` 的 `alpha_cutoff`。多个表面共享同一 skin。为已有调用补单面形态键或透明材质时，也可以直接使用 `pack_single_prim_vrm` 的对应关键字。

- `extra_bones` 每项包含 `name`、`parent`、`global_origin`。父骨使用目标 skin 或同批新骨的唯一名称。以模板 glTF 世界坐标提供静止骨点，新增骨继承父骨方向和尺度。`JOINTS_0` 的新增索引按 `extra_bones` 的输入顺序接在模板 skin 的 joint slots 后面。
- 各表面的 `morph_targets` 将名称映射到与 `pos_bind` 同形状的逐顶点位移。缺少的目标在对应表面补零，各表面共享目标名和顺序。运行时权重驱动由下游使用方绑定。
- 可选 `spring_chains` 每项包含 `name` 和按父子顺序排列的 `joints`。关节条目提供 `bone`，可附标准 `hitRadius`、`stiffness`、`gravityPower`、`gravityDir`、`dragForce` 参数。链的 `collider_groups` 接受模板索引或唯一组名。封装器还可接受新增 `collider_groups`，每组含 `name` 和一组 `colliders`，分别提供 `bone` 及其局部 `shape`（`sphere` 或 `capsule`）。
- 使用 `audit_packed_vrm(output, base_vrm=template, slot="tops", mapping=...)` 检查槽位和骨架。自定义蕾丝等材质名可以用 `mapping["by_material"]` 指定槽位。封装检查涵盖文件和引用结构，穿模、透明排序和弹簧运动需要在目标引擎中验收。

## 服装弹簧骨和发链

[`spring_templates.py`](../pipeline/blender-addons/vroid_xwear_direct/spring_templates.py) 接受 glTF Y-up 静止服装顶点、四权重、模板 skin 的骨名列表，以及 `landmarks_from_armature` 提供的骨点。`bone_roles` 将 `Hips`、`UpperChest` 与左右 `UpperLeg` 等角色映射到实际骨名。每件衣物给一个唯一 `bone_prefix`。返回 `joints`、`weights`、`extra_bones` 和 `spring_chains`，可直接喂给多表面 VRM 封装器。

- `apply_skirt_ring_springs` 的 `hybrid_leg` 让前后中线由 Hips 带动，左右象限由对应大腿带动。`vertex_mask` 只选裙面，链节用布面的外侧样本定位。
- `apply_open_cardigan_hem_springs` 和 `apply_scarf_tail_springs` 接受裁片或 UV 分出的 `sections`。`0`、`1` 对应分开的两片，`-1` 保留已有权重。用 `per_chain_collider_group_ids` 给各链分配碰撞组；开衫还可用 `per_chain_hit_radius_scale` 独立调节命中半径。
- `layered_capsule_groups` 从显式的骨局部 `{bone, offset, tail, radius}` 生成同轴内外组。外组半径增量按骨段长度缩放。封装时把返回值作为 `collider_groups`，分别将内裙和外层链指向两组。围巾可按同一格式提供 UpperChest 上的胸前碰撞体。

[`normalize_hair_rig.py`](../pipeline/tools/normalize_hair_rig.py) 可处理同名发链和每束单独 skin 的 VRoid 导出。运行 `--spring Hair` 选择该名字的所有链，或重复 `--spring-index` 以零基索引指定个别链。默认每链保留原有关节并细分到最多 6 个关节。`--collar-clear` 将领口避让写成默认权重为零的形态键，需由下游绑定。输出 JSON 包含最长骨节、受影响网格、无权重关节、参考领口内的根关节和顶点离骨距离。结合动态姿势检查这些指标。

```powershell
python pipeline/tools/normalize_hair_rig.py source.vrm normalized.vrm --spring Hair --collar-clear
```

## JCM 与高跟鞋校核

[`bake_jcm_targets.py`](../pipeline/tools/bake_jcm_targets.py) 用带奇异值保护的逆 LBS，把已有姿态修形烘焙成静止空间的顶点位移。输入 NPZ 包含 `pos_bind`、`joints`、`weights`、`rig_scale`、Unicode 向量 `target_names`、行主序 `inverse_bind_matrices` (`J×4×4`)、`pose_world_matrices` (`K×J×4×4`) 和 `target_positions` (`K×N×3`)。`K` 为姿态数，绑定网格和目标网格必须逐顶点对应。可提供 `preserve_mask`，或同时提供 `inpaint_mask` 与 `faces` 修补权重。输出 `target_names`、`position_deltas`、实际 `joints` / `weights` 和前向重构误差 `checks`。将名称和位移配对传给封装器的 `morph_targets`。

```powershell
python pipeline/tools/bake_jcm_targets.py poses.npz correctives.npz
blender --background --factory-startup --python-exit-code 1 --python pipeline/tools/bake_jcm_targets.py -- poses.npz draped.npz --drape-frames 24
```

Blender 模式从前向蒙皮结果悬垂并精修，需要 `faces`，可用 `preserve_mask` 固定领口等部位。可选 `collider_posed_positions`、`collider_faces` 和按骨架测量的 `collision_distance` 提供姿态碰撞体。位移受 SVD 和幅度限制，超过 `--max-error-ratio` 时停止写出，以便检查目标网格或重新调整权重。

[`heel_geometry.py`](../vroid_mcp/garments/heel_geometry.py) 从 Foot / ToeBase 静止点计算跖屈和反翘变换。按这套姿态塑造空心鞋壳，再用 `inverse_heel_shell` 按局部槽 `0=Foot`、`1=ToeBase` 逆算并复验。对同一鞋面区的鞋壳与跖屈足模，以前掌方向和高度等相同的归一化二维坐标调用 `measure_shoe_envelope`，并检查采样覆盖。把实测差额交给 `protect_before_subsurf`，内外对应点共享坐标和位移方向。锁定 `rim_mask`，核对返回的 `unresolved_deficit`，再进行 Subsurf 和二次测量。`enclosed_foot_faces` 可对带临时封口的闭合鞋腔和显式 `eligible` 区提取保守遮罩，开放鞋口与后跟杯的保护区由调用方标出。

## 从同一源文件批量换装

将源模型的副本放入 `saves/`。先调用 `plan_outfit_exports`，例如下面这个角色原本穿着上衣、裤子、袜子和鞋。示例保留原有内层，第二项保留源模型上衣。按实际模型调整组名、标题和作者。

```json
{
  "source": "fixture.vroid",
  "report": "outfits.json",
  "jobs": [
    {
      "filename": "base.vrm",
      "title": "Base",
      "author": "Local test",
      "remove": ["Tops", "Bottoms", "Shoes", "Socks"],
      "options": {"delete_transparent": false}
    },
    {
      "filename": "shirt.vrm",
      "title": "Shirt",
      "author": "Local test",
      "remove": ["Bottoms", "Shoes", "Socks"],
      "require": ["Tops"],
      "forbid": ["Onepiece"],
      "baseline": "base.vrm",
      "slot": "tops"
    }
  ]
}
```

预检只检查文件名、覆盖风险、任务依赖与参数，不预判原生预设可用性。执行时在独立副本调用 `get_status`，将返回的 `model_token` 作为 `expected_model`，把这项和 `"discard_unsaved": true` 加入同一请求，再调用 `export_outfit_batch`。**执行会丢弃当前副本的未保存编辑**。每一项均重新打开源文件，最后停在最后操作的模型上。已连接用户窗口、嵌套 run_batch、过期令牌、同名输出均会被拒绝。

- 每批 1 至 32 项。每项按顺序应用 `presets`（clothing 预设 ID）、`part_ids`（衣物部件 ID）、`custom_keys`（已登记的当前衣物键），然后清理 `remove` 中的原生组。用 `require` 与 `forbid` 核对最终穿戴。获取 ID 可用 `list_clothing_presets`、`list_parts` 和 `search_preset_cache`。来源不同的衣物可能互斥。
- 可选 `height_cm` 和 `tolerance_cm` 在换装后校准实时身高。可传 `title`、`author`、`model_version`，缺省沿用模型元数据。未设置必要元数据时原生导出可能拒绝。沿用模型原有授权。
- 每项重置减面参数为 0、合并头发、开启透明面删除，材质、图集和纹理选项索引默认 0。可通过 `options` 指定 [export_vrm 支持的参数](../tools/TOOLS.md#export_vrm)。以 effective 回读为准，偏差会停止批次。
- 提供 `slot` 检查导出后该槽是否存在。可搭配 `baseline` 引用已有或本批先前导出的底身，附加骨架及遮罩检查。鞋类自动启用鞋跟对齐。建议先导出未裁剪底身。
- 检查 `ok`、`rows`、`diagnostics` 和文件摘要。失败时查看从零开始的 `stopped_at`、`stage`、`error` 和 `uncertain`。批次不会回滚、覆盖或自动重试。中断时先核对当前会话、报告、临时文件和已导出的 VRM。进程被强制终止时报告可能不完整。
- 报告核验原生穿戴和导出结构。材质观感、动作穿插与目标引擎效果另行验收。

## 多姿态适配诊断

使用 VRoid Studio 换装模式里的实际蒙皮网格。先在编辑态按身体骨点划分左右肩部、腋下、腕口、腰部和下摆，再在每个姿态测量同一批衣物顶点。可用于检查抬手后的袖口移动、腋下夹入、腰部勒入和坐下时的衣摆接触。只做诊断，不自动修改衣物、蒙皮或遮罩。

### 在独立副本中自动采样

1. 打开已装配衣物的换装项目，保持默认预览停止。用 `get_wear_status` 取得当前 `wear_token`，用 `get_wear_snapshot` 取得物品 ID 和准确的渲染器名称。选择组成上衣的所有相关网格，分离的泡袖、长袖、袖口也要选。排除鞋、头发与无关配饰。
2. 调用 `list_wear_preview_clips`。按当前会话返回的 ID 与时长选 1 至 7 个采样点，例如步行时长的 25%、75%，坐姿和抬臂动作各一帧。长度为 0 的姿势使用 0 秒。
3. 调用 `capture_wear_pose_fit`。以下 ID 和名称需替换成当前项目的实际值。

```json
{
  "expected_wear": "<wear_token>",
  "item_id": "<item_id>",
  "mesh_names": ["Jacket", "Sleeve.L", "Sleeve.R"],
  "lower_mesh": "Trousers",
  "poses": [
    {"clip_id": "<walk_id>", "seconds": 0.325},
    {"clip_id": "<walk_id>", "seconds": 0.975},
    {"clip_id": "<sit_id>", "seconds": 0}
  ],
  "sample_limit": 128,
  "clearance_mm": 3
}
```

`lower_mesh` 可省略。指定时须为同一物品中的独立渲染器，不放进 `mesh_names`。腰部和下摆将额外对比这个下层网格。连体裙的下摆按整件衣物的下沿识别，不能将其解释成隐藏在裙内的上衣下摆。

工具先记录水平展臂的编辑态，再启动并停止默认预览以建立时间轴。逐项选片、播放、暂停并确认原生时间，等待约 0.6 秒后采集。弹簧在停帧后仍可能运动。成功后核对预览已停止、选片已恢复默认。不会保存 XRoid。中断后先用 `get_wear_status` 检查状态和已有文件，不要盲目重试。此工具只接受独立副本，不能嵌入 `run_batch`。

### 离线复核

`analyze_wear_pose_fit` 不启动 Studio。将上例的 `expected_wear`、`item_id`、`poses` 替换为 `"references": ["edit.json", "walk.json", "sit.json"]`，传入实验室 saves 下 2 至 8 个实际文件名。可复用自动采集报告中 `captures[].filename`，也可从现有 `capture_wear_reference` 采集。每次设置 `include_base_meshes=true`、`base_mesh_names=["Body"]`，先采一份 `preview=false`，再采若干 `preview=true`。必须为同一装配、同一物品、同一组网格，保持身体遮罩、三角面序和 UV 一致。预览之间另核对源几何、绑定与权重。重新装配或修改绑定后重新采集。

### 读报告

两种工具都返回摘要和新建的 `report_path`、`report_sha256`。姿态索引从 0 开始，0 是编辑态。打开报告，用 `captures` 对照帧、片段与文件。仅自动采样能确认停帧时间。

| 字段 | 含义 |
| --- | --- |
| `regions` | `shoulder_L/R`、`armpit_L/R`、`cuff_L/R`、`waist`、`hem`。左右取自模型骨名。无样本标为 `not_sampled`，不能判为通过 |
| `poses` | 每帧相对可见 Body 或指定下层网格的最小与中位间距，单位毫米。负的 `median_delta_mm` 表示中位间距缩小 |
| `near_samples` | 小于 `clearance_mm` 的点数。默认 3 mm 可调整，贴身面料与刻意贴合的袖口应按设计复核 |
| `crossing_edges` | 抽样衣物边段与目标表面相交的数量。示例记录网格、边两端顶点号、目标三角面号和米制世界坐标。仅统计边段内部命中，不计共面重合 |
| `inward_candidates` | 最近面平均法线方向上的负投影超过 0.5 mm，且投影绝对值至少为距离的一半。开口、叠层及法线朝向都可能影响结果 |
| `profiles` | 左右肩腋沿肩到肘的轴，袖口沿前臂指向手，腰摆沿髋指向颈。记录轴向中位位置、半径第 95 百分位和相对编辑态的变化量。正轴向变化分别表示向肘、向手或向上移动 |
| `arm_weight_max` | 编辑态采样点的肩臂手骨权重最大合计值。腰摆超过 1% 时提示检查误绑 |
| `worst_pose` | 按穿越边数、疑似内侧点数、近距离点数和最小间距依次选出优先复核帧，可能是编辑态 |

每区均匀抽取至多 `sample_limit` 个顶点（16 至 512），最多检查其四倍的邻接边。区域使用 VRoid 标准 J_Bip 骨点与身体比例估算。腕口仅覆盖近手腕的长袖。选错网格、体型特殊、短袖或下摆不规则时，请先查看 `sampled_indices` 和实际画面。隐藏的身体表面无法检测。表面间距、局部法线和有限帧抽样不能证明整个动作无穿模。

## 回归

合成夹具执行 `python -m pytest tests/test_garments.py tests/test_pose_fit.py -q`。真实验收使用单独的签名副本，运行上述流程后再加入一项只保留下装的任务，确认没有上一件的上衣、源文件 SHA-256 不变、各 VRM 实际表面与报告一致。另用 Blender 导入 GLB，检查三角面、材质、UV、骨架和权重。样本与导出物不随源码分发。
