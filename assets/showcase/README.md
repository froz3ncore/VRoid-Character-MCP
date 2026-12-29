# 效果图来源 / Showcase sources

## Plum 偏分短狼尾 · 2026-12-29

[六视图](plum-hair-six-views.png)与 [VRoid 原生预览](plum-hair-native.png)来自同一款可编辑发型。后颈的外翘发束、内层和后层在原生工程中分别调整，导出时保留独立发束与弹簧骨骼。

- `plum-hair-six-views.png` 由 Blender 5.2 的六台相机实渲后等比排成两行。VRM 1.0 导出后单独调整了头发的 UV、MToon 材质和描边。
- `plum-hair-native.png` 为 VRoid Studio 2.16 重开可编辑工程后采集的原生预览，保留原生头发材质。

两张展示图均未修绘。参考图、模型、贴图和工程文件不随图发布。展示图不在代码的 MIT 授权范围内。

## 原生开发截图 · 2026-10-19

本节的七张图片是 VRoid Character MCP 开发过程中采集的原生渲染，采集于 **2026-10-19**。它们来自重构前的功能验证记录，不是本次文档更新重新运行的测试，也不是 AI 生成或修饰的效果图。发布文件与所列原图逐字节一致。

| 文件 | 场景与验证范围 |
|---|---|
| `outfit-front.png` | `hem-align-v22` 服装候选，原生换装正面静态预览 |
| `outfit-walk.png` | 同一服装候选，原生行走采集的第 8 帧；不是新导出的动画资产 |
| `makeup-before.png` | `cosmetics-texture-tools-v04` 的眉毛与眼下绘制前基线 |
| `makeup-after.png` | 同一候选绘制后，保存并在新进程重开后的正面近景 |
| `makeup-closed.png` | 同一妆容候选重开后的临时闭眼采集；采集后还原 |
| `nail-index.png` | `nail-visibility-v01` 左手食指，蓝色用于甲面定位测试 |
| `nail-thumb.png` | 同组右手拇指，橙色用于甲面定位测试 |

## 离线工具验证 · 2026-12-25

以下三张为 **2026-12-25** 使用 Blender 5.2 LTS 对 **原创程序化测试几何** 执行的离线视觉验证拼图（非 VRoid 原生截图，不含任何私有模型或第三方角色贴图）：

| 文件 | 场景与验证范围 |
|---|---|
| `weight-templates-poses.png` | `weight_templates.py` 跨 T-Pose / Idle（双臂下垂 −66°）/ Walk + 抬左臂三姿态：袖上装、百褶裙随腿摆动、肩包零臂骨不拉伸、头戴配饰刚性随头 |
| `vrm-packer-outline-compare.png` | `vrm_packer.py` 单表面回封 VRM 1.0 双版描边对比：`outlineWidthMode="none"`（左）与 `"worldCoordinates"`（右） |
| `hair-tuck-compare.png` | `tuck_vrm_hair.py` 连通发束挂耳变形前后对比：刘海与耳前鬓角保持不动，遮耳侧发整束收至耳后露出耳饰 |

妆容、美甲和服装来自不同场景，不应理解为已合并的最终角色。坐姿裙摆与部分穿插仍未解决。模型与可编辑素材没有随图发布。

精确来源路径（相对于开发工作区）、SHA-256、采集记录路径见 [SOURCES.json](SOURCES.json)。工作区路径用于追溯，不是仓库内的下载链接。

## 展示范围 / Media scope

本目录图片用于项目功能展示，不包含在仓库代码的 MIT 授权范围内，不授予角色、服装素材或 VRoid Studio 的使用权；相关素材仍适用各自的许可。

These are native development screenshots, reproduced without image edits.
They document separate test candidates rather than a final combined avatar.
The images are not covered by the code's MIT grant and do not grant rights to
the character models, clothing assets or VRoid Studio. Their respective terms
continue to apply. Editable models and source textures are not distributed.
