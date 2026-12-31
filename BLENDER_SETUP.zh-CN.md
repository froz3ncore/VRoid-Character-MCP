# Blender、VRM 与 XWear：外部服装接入指南

本指南补充从 Tripo／其他建模工具到 VRoid 换装之间的准备步骤。只使用 MCP 调整脸型、发型、妆容，或导入已经制作好的 `.xwear` 时，不需要安装下面全部工具。

独立制作发型可使用 [Flow Hair](docs/blender-flow-hair.md)。它从引导曲线创建可编辑的宽面发片，可将身体和服装作为肩背支撑，单独采用 GPL-3.0-or-later。

## 先区分三个插件

| 工具 | 安装在哪里 | 在流程中负责什么 |
|---|---|---|
| **VRM format / VRM Add-on for Blender**，第三方项目 | Blender | 导入／导出 VRM，编辑 Humanoid 骨骼映射、MToon 与 VRM SpringBone 数据，提供身体和骨架参考 |
| **VRoid MCP — Direct XWear (Experimental)**，本仓库提供 | Blender | 将已经绑定的服装网格与骨架导出为受限的 XWear v2 包；菜单为 `File → Export → Direct XWear — Experimental (.xwear)` |
| **XWear Packager**，pixiv 官方 | Unity，经 VCC 安装 | 官方的服装 XWear 转换路线；和本仓库的 Blender 直出器是两条可选路线 |

MCP 服务运行在 Python／VRoid 副本侧；这两个 Blender 插件需要安装到实际执行建模或后台脚本的 Blender 环境，`pip install -r requirements.txt` 不会安装它们。

## 1. 安装 Blender VRM 插件

第三方项目：[VRM Add-on for Blender](https://github.com/saturday06/VRM-Addon-for-Blender)，安装步骤以其[官方安装说明](https://vrm-addon-for-blender.info/en-us/installation/)为准。

对于 Blender 4.2 及以上版本，可在 `Edit → Preferences → Get Extensions` 搜索 **VRM format** 并安装；也可以从 [Blender Extensions](https://extensions.blender.org/add-ons/vrm/) 下载适配版本的 ZIP，再用 `Add-ons → Install from Disk` 安装。确认插件已启用；下载 ZIP 不要先解压。

安装后先检查：

1. `File → Import` 中能找到 VRM 导入入口。
2. 导入自己的底模 `.vrm`，确认身体和骨架完整，并检查 Humanoid 映射。
3. 如需导出弹簧骨，确认骨架上存在 VRM 1.0 SpringBone 配置，关节与碰撞体引用有效。

本仓库直出器的 `bl_info` 声明最低 Blender 4.2；这不是所有较新版本都经过完整验收的保证。请为你的 Blender 版本选择兼容的 VRM 扩展，并先用小样本验证。本机开发环境中可见 Blender 5.0／VRM 4.5.0 与 Blender 5.2／VRM 4.7.2 的安装记录，不要求安装最新版本，也不代表这两组都完成了同等测试。

**这个 VRM 插件不负责生成 `.xwear`。** 它提供底模、骨骼、材质和弹簧数据的编辑能力，不会自动让 Tripo 网格获得正确蒙皮或衣物碰撞。

## 2. 安装本仓库的 Direct XWear 插件

当前源码版本为 **0.2.0**，位置为 [`pipeline/blender-addons/vroid_xwear_direct/`](pipeline/blender-addons/vroid_xwear_direct/)。这是实验性的 Blender 直出器，不是 pixiv 官方 XWear Packager。

从当前克隆中的源码打包，避免使用过期 ZIP。在仓库根目录的 PowerShell 中执行：

```powershell
$xwearZip = Join-Path $env:TEMP "vroid_xwear_direct-0.2.0.zip"
Compress-Archive `
  -LiteralPath .\pipeline\blender-addons\vroid_xwear_direct `
  -DestinationPath $xwearZip
$xwearZip
```

如果目标 ZIP 已存在，请换一个新路径，不必覆盖旧包。ZIP 顶层应直接包含 `vroid_xwear_direct/`，其下有 `__init__.py`，不要再额外包一层仓库目录。

在 Blender 中打开 `Edit → Preferences → Add-ons → Install from Disk`，选择该 ZIP，启用 **VRoid MCP — Direct XWear (Experimental)**。随后在 `File → Export` 中确认出现 **Direct XWear — Experimental (.xwear)**。

目录中的 `fit.py`、`sleeve_gather.py`、`skirt_contact.py` 是针对显式配置的开发辅助模块，不代表安装后自动完成身体适配、袖口修复或裙摆碰撞；后裙碰撞任务仍暂停。

## 3. 从 Tripo／外部模型到 VRoid

```text
角色设计参考 → Tripo／其他工具生成素材 → Blender 导入网格
                                              ↓
VRoid 底模 → 导出参考 VRM → VRM 插件导入身体与骨架
                                              ↓
                       拆件、缩放对位、修网格、绑定与权重检查
                                              ↓
                           Direct XWear 导出衣物 .xwear
                                              ↓
                    VRoid 换装 → 保存 .xroid → 导出成品 .vrm
```

### 准备身体与服装

1. 在 VRoid 中准备角色底模；需要妆容时，先在普通编辑模式完成并另存 `.vroid`。
2. 从 VRoid 原生功能导出用于对位的参考 `.vrm`。Blender VRM 插件读取的是 `.vrm`，不能把 `.vroid` 当 VRM 直接导入。
3. 在 Blender 导入参考 VRM 与外部服装网格，保留原模型副本，核对正面方向、比例、身体位置与静止姿态。
4. 整理衣饰部件、UV 和材质，处理不需要的身体碎片，修正衣物贴合。
5. 将衣物绑定到目标骨架并检查权重；Tripo 自动绑定不能直接视为已经匹配 VRoid 骨架。

### 导出前检查

- 选择 **一个 Armature 和要导出的服装 Mesh**，不要把用于参考的裸身体网格一起选进去。
- 骨架回到静止姿态，不要把行走／坐姿或弹簧模拟结果当作绑定姿态导出。
- 保留有效、唯一的 Humanoid 映射。导入 VRM 的骨架可通过 VRM 插件提供映射；没有映射扩展时，直出器只会回退匹配少量标准英文骨名，不能靠随意改名代替正确映射。
- 每个导出 Mesh 要有 UV，且仅有一个可见的 Armature 修改器并指向所选骨架；其他修改器应先在工作副本中处理。
- 每个顶点要有 **1～4 个有效骨骼权重**。不能靠导出自动解决无权重或过多骨骼影响。
- 不支持实际 morph／Shape Key 导出；仅有 Basis 不等于存在可导出的表情形变。
- 材质使用支持的不透明纯色、简单 Principled BSDF，或 VRM 插件的 MToon 1.0／常见 MToon 节点组（提取底色因子或直连 sRGB 底色图片）。复杂节点需先在副本中整理或烘焙成支持的底色。
- 默认保持严格模式，遇到法线／发光等未支持贴图会中止；如需忽略未支持辅助贴图并仅保留底色继续导出，可勾选 **Strip unsupported maps**（或传入 `strip_unsupported_maps=True`），并在导出结果 `warnings` 中复核被跳过的贴图。
- 如导出 VRM 1.0 弹簧骨，使用单位骨架缩放，检查 joint、collider group 与球／胶囊碰撞体引用。导出配置不等于完成布料求解。

### 执行导出

打开 `File → Export → Direct XWear — Experimental (.xwear)`，填写物品名和作者，并选择一个不存在的新文件名。

`Character front` 要与实际模型朝向一致：普通 Blender 朝前约定可选 `-Y`；本项目从原生采集参考生成的部分场景朝 `+X`，应选 `+X (captured VRoid reference)`。不要为了消除画面偏位而盲目更改绑定姿态。

当前 0.2.0 支持静止绑定、UV0、不透明底色／直接底色图片、MToon 底色提取，以及受限 VRM 1 弹簧数据。它不导出动画、morph、完整 PBR／法线／发光贴图或透明材质，也不是任意 Blender 场景的通用转换器；勾选 `Strip unsupported maps` 仅跳过未支持辅助贴图并记录警告，不会把它们烘焙进底色。

### 在 VRoid 中验收

通过 MCP 调用 `get_wear_status`，取得新的 wear token，按工具参数打开装配并 `import_xwear`。保持预览停止，检查贴合与正／侧／背视图；再保存新的 `.xroid`，重新打开检查，最后导出新的 `.vrm`。

导出成功后仍要检查真实原生导入、材质、蒙皮与动作。`tools/vrm_inspect.py` 可以检查最终 VRM 的部分结构，但不能替代外观、碰撞和目标引擎验证。

普通编辑画板用于 VRoid 底模及其原生部位。装配里的外部 XWear 网格不会因此变成可随意重塑的原生衣服；外部衣物的网格和复杂材质仍需回 Blender 修改后重新导出／导入。

## 4. 可选的官方 Unity 路线

如果选择官方 XWear 转换方式，参照 pixiv 的 [XWear Packager 安装说明](https://vroid.pixiv.help/hc/en-us/articles/38903414455449-How-to-install-the-XWear-Packager)及[衣饰转换说明](https://vroid.pixiv.help/hc/en-us/articles/38730429718041)。它是 Unity 编辑器扩展，按照官方要求经 VRChat Creator Companion（VCC）添加和安装，并非 Blender 插件。

两条路线都以可用的 `.xwear` 交给 VRoid 换装。已经有可导入的 XWear 时，无需为了 MCP 再安装官方 Unity 插件；本仓库直出流程也不要求 Unity。VRoid 换装本身和本 MCP 的操作入口仍在 VRoid Studio 中。

## 文件格式速查

| 格式 | 用途 |
|---|---|
| `.vroid` | VRoid 普通编辑源文件；不能直接由 Blender VRM 插件导入 |
| `.blend` | Blender 可编辑网格、骨架、材质等源文件 |
| `.glb` / `.fbx` | 常见外部素材交换格式；本身不等于可直接穿戴的 XWear |
| `.xwear` | 可导入 VRoid 换装的衣饰包 |
| `.xroid` | VRoid 换装装配编辑文件，供保存和继续调整 |
| `.vrm` | 角色交换与下游使用；导入引擎时继续验证材质、骨架和物理 |

## 外部制衣与 MToon 避坑原则

在 Blender 中原创制作或精修二次元服装并准备导出为 VRM／XWear 时，可按版型、软硬面料和目标引擎选择以下工艺。

1. **带袖上装优先原生 90° T-Pose 建模，避免垂臂逆蒙皮**：从垂臂姿态逆蒙皮回算 T-Pose 时，肩腋权重混合处（`w ≈ 0.5`）的 LBS 混合矩阵行列式会明显收缩（典型可降至约 `0.79`），求逆会把腋下局部放大约 `1.27×`，容易在 T-Pose 鼓出双侧囊袋。应沿原生 T-Pose 水平臂骨塑形与赋权，前向蒙皮到站姿烘焙接触 AO，再回到纯净 T-Pose 导出。
2. **优先纯净 Sub-D 精雕与刻意大褶，慎用原始布料模拟**：原始 Cloth Sim 产生的细碎褶纹和棱脊在 MToon 赛璐璐色阶和描边下容易被放大成锯齿暗斑与杂乱线条；更适合用规整四边面、轻量细分，仅在受力与堆积位置塑造宽大连贯的褶皱。
3. **仅纯躯干配饰适合站姿逆蒙皮**：肩包、腰包等配饰在**完全不含肩/臂/手骨权重**（仅绑定 `Spine` / `Chest` / `UpperChest`）时，其混合矩阵接近刚体（`det(M)` 接近 `1.0`），站姿塑形后逆变换回绑定姿态误差极小，建议加行列式下限断言（如 `det(M).min() > 0.995`），且抬手时不会甩飞。
4. **镜像共享 UV 部件只做单侧 AO 烘焙**：左右对称且共用同一 UV 区域的耳饰或鞋袜，双侧同时烘焙 Cycles AO 会互相覆盖污染；烘焙时仅渲染单侧网格（仍保留身体和外衣作遮挡体），另一侧复用同一贴图。
5. **MToon 1.0 净偏移控制与低频纹理防摩尔纹**：净偏移遵循 `effective_shift = shadingShiftFactor + shift_tex * scale`；可将亮面净偏移控在接近 `0.0`、折谷压至约 `-0.22` 以防发白或死黑。高分辨率底图与法线避免叠加 1 px 高频噪点，改用低频织物纹理以防远景摩尔纹。
6. **按目标管线选择描边模式（可导出双版）**：若目标引擎已启用全局后处理描边（如深度/法线边缘检测），正式版建议设为 `outlineWidthMode="none"` 以免重影；无全局描边的独立预览或展示版再启用 `worldCoordinates` 细描边（衣物常见约 `0.65–1.05 mm`，微距小件约 `0.38 mm`）。
7. **按面料调节 MToon `shadingToonyFactor`**：软针织、羊绒、薄纱可从 `0.42–0.56` 试起，让灰阶过渡更宽。硬挺呢料、皮革和金属可从 `0.62–0.81` 试起，再在目标光照下检查亮面和褶谷。
8. **双面薄布用同一个低频二维位移场**：在围巾的 `(theta, y)` 或同一裁片参数空间求平滑位移，再同步移动内外层对应顶点。让位区域用 C² 衰减过渡，肩顶以竖向抬升为主。逐面独立最近点推离容易挤掉厚度并在肩侧形成尖角。
9. **短裙使用混合腿随动，叠穿分离碰撞组**：前后中线随 Hips，左右象限随对应大腿，邻近链之间连续传权。内裙和外衫可用同轴、不同半径的碰撞组，单独调节各链 `hitRadius`。在大步、转身和落地帧检查碰撞。
10. **高跟鞋先摆真骨骼，再做空心鞋壳和回封**：用 Foot 跖屈与 ToeBase 反翘塑造鞋腔，按真实四权重逆 LBS 回到 bind pose，核对前向重构。Catmull–Clark 前对侧壁和封闭鞋头做 C² 包络校核，锁定开放鞋口。遮罩只在已核实位于封闭鞋腔内且允许隐藏的脚部或袜面上使用。

跨体型权重与弹簧模板分别见 [`weight_templates.py`](pipeline/blender-addons/vroid_xwear_direct/weight_templates.py) 和 [`spring_templates.py`](pipeline/blender-addons/vroid_xwear_direct/spring_templates.py)。VRM 1.0 回封、JCM 矫正形态键和鞋型包络的调用见 [VRM 服装工作流](docs/garments.md)。这些是可显式调用的制衣后端，安装 Direct XWear 后仍需配置骨架和服装区域。

## 常见问题

| 问题 | 先检查 |
|---|---|
| 找不到 Direct XWear 导出菜单 | 是否在正确的 Blender 环境启用插件，ZIP 是否包含正确顶层目录 |
| 找不到 VRM 导入菜单或映射面板 | 是否安装并启用第三方 **VRM format**；它与 Direct XWear 是不同插件 |
| `A Hips humanoid assignment is required` | VRM Humanoid 映射是否有效；骨架是否只是原始 Tripo 自动骨架 |
| `Apply non-armature modifiers first` | 导出 Mesh 是否还有其他可见修改器，Armature 是否指向所选骨架 |
| `Need 1..4 positive bone influences per vertex` | 是否存在无权重顶点或超过四个有效骨骼影响 |
| `Only direct Principled or MToon materials supported` | 是否在使用自定义着色器或程序化节点；需要整理为支持的材质，或对 MToon／Principled 的额外辅助贴图显式勾选 `Strip unsupported maps` |
| 衣服原生导入后偏位或动作异常 | 参考底模、朝向、比例、静止绑定与权重；不能只看静态包围盒 |

[返回简体中文 README](README.zh-CN.md)
