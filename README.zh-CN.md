# VRoid Character MCP

**通过 MCP，让 AI 在 VRoid Studio 中调整角色、绘制局部妆容、编辑发束、装配服装并导出 VRM。**

[English](README.md) · **简体中文** · [繁體中文](README.zh-TW.md)

Windows · VRoid Studio 2.14.0 / 已签名独立版 2.16.0 · 0.5.0.dev0 开发版 · stdio · MIT

2026-11-13 已验证签名独立安装版 2.16.0：男女角色连接专项各 27 项通过，包含
有限 GC 压力；各 20 次连续编辑入口及换装／导出／冷重开通过。副本会隔离协议
注册表访问，保留已安装 VRoid 的系统关联。Steam 2.16.0 哈希不在准入名单。诊断失败与验收边界见 [兼容记录](REGRESSION.md)。当前工具数量以 [工具参考](tools/TOOLS.md) 为准。

本项目通过 Frida 调用 VRoid Studio 的原生方法，不依赖鼠标自动化或 OCR。默认使用独立配置的 VRoid 副本，也可以显式连接已打开的 VRoid。

连接已打开的 VRoid 后，编辑直接作用于真实会话和未保存角色；副本隔离守卫不会加载。`save_as` 可另存新副本并保留原文件关联和未保存标记；`save_character` 原位保存前会保留字节核对通过的备份；`save_character_as` 可另存并关联新文件。兼容窗口可打开指定人物、把当前人物先保存为副本再进入换装，并导入 XWear、保存新的 XRoid。替换当前人物须 `discard_unsaved=true`；`new_character` 按原生退出流程完成新建替换。当前人物转换装须 `switch_to_wear=true`。人物、XWear、XRoid 文件流程支持明确的绝对路径，普通文件名使用 lab 的 saves 目录。断开连接不会关闭窗口。弹窗会阻止写入，服务中断后先检查实际状态再恢复编辑。

连接与断开、部件 ID、导出参数和限制见 [现有会话与普通模型导出](ATTACHED_SESSION.md)。

当前为 **0.5.0.dev0 开发快照**（npm 对应 `0.5.0-dev.0`），未发布新的稳定版。此 fork 的 [mcjo79 迁移对照表](MIGRATION.md)逐项列出 53 个源工具的去向、已验证的行为和限制。下文的原生测试是上游基线的历史记录；迁移功能的实机操作、保存重开、导出和画面效果须在兼容的独立副本中按[实机验收清单](docs/superpowers/native-migration-acceptance.md)分别验证。

[多姿态适配诊断](docs/garments.md#多姿态适配诊断)支持原生停帧采集与离线复核，按左右肩腋、袖口、腰部和下摆定位间距变化与穿越位置。

当前提供 [169 个工具](tools/TOOLS.md)，保留迁移前的 103 个接口，并增加服装模板、[按 3D 路径绘制发束](tools/TOOLS.md#draw_hair_strand)、身体彩绘、雀斑、痣和足甲上色。身体彩绘的范围和本地验收见 [BODY_PAINT.md](BODY_PAINT.md)。`get_help` 接收 `{"topic":"migration","language":"zh"}`，可离线查阅对照表。`return_to_main_menu` 返回的 `menu_token` 可作为 `expected_menu` 传给 `create_from_menu` 或 `open_from_menu`，在同一进程继续操作。

[服装分析与批量导出](docs/garments.md)支持离线检查 VRM 1.0 单品、比较骨架和身体遮罩、拆出带蒙皮 GLB，以及在隔离副本中预检和批量导出穿搭。升级时请更新 NumPy 和 Pillow 依赖。

在隔离副本中，把 `.vroidcustomitem` 放进 `lab/saves`，用文件名调用 [`import_custom_item`](tools/TOOLS.md#import_custom_item) 登记。选择 `wear="now"` 立即穿戴，或选择 `wear="later"`，之后把返回的 `registered_item.path` 传给 `apply_custom_item`。[`export_custom_item`](tools/TOOLS.md#export_custom_item) 将衣柜中保存的物品复制为 `lab/saves` 下的新文件，支持导出未穿戴的物品。

连接 MCP 后，可以先用 `get_preset_framing` 传入 `{"category":"Clothing/Tops"}` 查看上衣的默认取景，无需启动 VRoid。`search_preset_cache` 查的是本地目录，第一次在兼容副本中执行 `sync_preset_cache` 前查不到条目是正常的。同槽服装可用 `list_clothing_templates` 和 `add_clothing_template` 从内向外叠层；`capture_review` 的 `include_images=false` 只返回本地路径。

## 效果展示

以下为 **2026-10-19 开发验证中的原生截图**，不是 AI 生成的示意图。妆容、美甲和整套服装来自不同验证场景，尚未合并为最终角色。原图来源见 [截图说明](assets/showcase/README.md)。

### 服装装配与动作预览

| 整套装配 | 原生行走预览中的一帧 |
|:---:|:---:|
| ![原生换装模式中的女仆装正面全身预览](assets/showcase/outfit-front.png) | ![相同服装在原生行走预览中的一帧](assets/showcase/outfit-walk.png) |

展示已导入的 `hem-align-v22` 服装候选及其动作预览。服装来自外部建模与绑定流程；本 MCP 负责导入、贴合参数、采集、保存和 VRM 导出。坐姿裙摆和部分穿插仍待处理。

### 眉毛与眼下妆容：绘制前后

| 绘制前 | 绘制后，保存并重新打开 |
|:---:|:---:|
| ![添加眉毛和眼下笔触前的原生脸部截图](assets/showcase/makeup-before.png) | ![添加眉毛改色和眼下阴影高光后保存重开的原生截图](assets/showcase/makeup-after.png) |

保留原眉形，局部调整眉色，并在真实眼眶下方的皮肤区域添加阴影与高光。这是二维贴图绘制，不是新增眼袋几何。该示范已验证图层像素、Undo/Redo 与保存重开。

<details>
<summary>查看闭眼检查</summary>

![同一妆容候选保存重开后的原生闭眼近景](assets/showcase/makeup-closed.png)

闭眼仅用于临时采集，采集后恢复原状态，不会因此保存新的表情或动画。

</details>

### 手指美甲：实际甲面着色

| 左手食指 | 右手拇指 |
|:---:|:---:|
| ![左手食指甲面的蓝色定位测试](assets/showcase/nail-index.png) | ![右手拇指甲面的橙色定位测试](assets/showcase/nail-thumb.png) |

这组颜色用于验证十根**手指**的甲面定位与 RGB 贴图导入，不是脚趾美甲，也不是最终美甲款式。原生验证中，贴图变化限制在甲面遮罩内，并完成了保存重开检查。

## 能做什么

| 方向 | 当前能力 |
|---|---|
| 脸与身体 | 读取和调整五官、脸型、体型、身高等原生参数；修改后读回核对 |
| 发型与发束 | 应用预设，创建手绘组，按 3D 路径绘制发束，读取和移动控制点，复制发束，调整形状与发骨参数，指派已有共享发材质 |
| 颜色 | 调整眼睛、皮肤、眉睫与全局发色；逐束可见发色仍有限制 |
| 贴图与图层 | 列出真实部位、渲染器和图层；打开对应画板；导出 PNG、UV 与表面数据；导入 PNG 为新图层；显隐、透明度、重命名、删除、排序及 26 种原生混合模式 |
| 局部妆容 | 在腮红、唇缘、眼皮、眉毛和眼下皮肤遮罩内预览并绘制软硬印章、连续笔触；保留原图层 |
| 身体彩绘 | 在 BodySkin 的 UV 三角形遮罩内画笔触或贴 PNG；报告共享 UV，不把共享像素当成可独立编辑的左右侧 |
| 雀斑与痣 | 在脸颊或身体遮罩内按种子散布雀斑，或放置可预览的点状痣；不用整张脸皮去画眼睛和嘴 |
| 美甲 | 十指手甲仍只用 `export_nail_uv_map`。足甲另查 Foot 上孤立的趾骨甲面；分不出来就拒绝，不用手甲工具冒充 |
| 换装 | 打开装配、导入 XWear、调整贴合参数、检查真实三维关系、保存 XRoid、导出 VRM 1.0 |
| 预览与检查 | 多角度截图、前后对照、表情与姿势预览、动作采样；提供受限的只读原生 API 内省 |

工具名称、参数、前置条件和错误处理见[工具参考](tools/TOOLS.md)。

## 环境要求

- Windows x64。
- VRoid Studio **2.14.0 或已签名独立版 2.16.0 / Unity 6000.0.62f1**。启动时校验 `supported_builds.py` 中的精确 `GameAssembly.dll` 哈希；已公布元数据指纹的构建还必须匹配该指纹。未经验证的构建（含 Steam 2.16.0 哈希）仍会被拒绝。[构建说明](docs/native-evidence/2026-11-07-vroid-216.md)
- Python **3.10 或更高版本**、Git、Node.js 与 npm。
- 一个支持本地 **stdio MCP** 的客户端，以及足够复制一份 VRoid 安装的磁盘空间。

仓库不包含 VRoid Studio 安装程序或角色模型。需要使用你自己的兼容安装。程序内的路径保护和副本隔离不等于操作系统沙箱。

## 快速开始

### 1. 获取项目并安装依赖

在 PowerShell 中执行。以下统一把仓库放在 `D:\VRoid-Character-MCP`，你可以换成其他目录。

```powershell
git clone --branch feat/mcjo79-capability-migration https://github.com/BunnyBlack/VRoid-Character-MCP.git D:\VRoid-Character-MCP
Set-Location D:\VRoid-Character-MCP

py -3.10 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
```

如果使用更高版本的 Python，请把 `py -3.10` 换成相应解释器。`npm ci` 安装 Frida agent 使用的 `frida-il2cpp-bridge`。

### 2. 创建独立的 VRoid 副本

把 `--source` 改成实际安装目录，目录内应有 `VRoidStudio.exe` 和 `GameAssembly.dll`；`--lab` 必须是尚不存在的新目录，并且不能与源安装互相包含。

```powershell
& .\.venv\Scripts\python.exe .\prepare_lab.py `
  --source "C:\Program Files\VRoid Studio" `
  --lab "D:\VRoid-Character-Lab"
```

程序只读取源安装，复制并逐文件验证到副本的 `app/` 下，不覆盖已存在的副本。同一个副本同时只能由一个 MCP 服务占用；并行工作请分别准备副本。

连接客户端前，先用同一个解释器运行安装诊断：

```powershell
& .\.venv\Scripts\python.exe .\tools\doctor.py --lab "D:\VRoid-Character-Lab"
```

它检查依赖、已知构建、异步运行环境、占用和崩溃键，不启动 VRoid 或修改模型。
预检范围、JSON 报告及恢复步骤见 [安装诊断与恢复](RECOVERY.md)。

首次尝试可以运行 [可复现最小样例](PUBLIC_SAMPLE.md)：它自行生成测试配件，保留 Blender
源文件，并在新副本中跑到保存、冷重开和 VRM 导出，不需要本项目的私人展示服装。

进一步验证见 [视觉回归与覆盖矩阵](REGRESSION.md)；第三方试用流程及稳定版条件见
[外部试用验收](BETA_TESTING.md)。公开样例在开发者本机通过不等于已获第三方验收。

### 3. 配置 MCP 客户端

以下是通用 stdio 配置；请按客户端要求填写，并确保三个路径与前面的实际目录一致。

```json
{
  "mcpServers": {
    "vroid": {
      "command": "D:\\VRoid-Character-MCP\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\VRoid-Character-MCP\\launch.py",
        "--lab",
        "D:\\VRoid-Character-Lab"
      ],
      "env": {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

连接后可通过 MCP `tools/list` 查看当前服务实际提供的工具和参数。VRoid 副本在首次需要模型的调用时启动；首次初始化可能比后续调用慢。

## Blender、VRM 与 XWear 插件

从 Tripo 或其他工具生成的衣饰，需要先整理和绑定，再交给 VRoid 换装。这里会用到不同插件：

| 插件 | 所在软件 | 作用 |
|---|---|---|
| [VRM format / VRM Add-on for Blender](https://github.com/saturday06/VRM-Addon-for-Blender) | Blender | 导入参考底模 VRM，保留／编辑 Humanoid 映射、MToon 与 VRM SpringBone 数据 |
| [本项目 Direct XWear 0.2.0](pipeline/blender-addons/vroid_xwear_direct/) | Blender | 将已绑定衣饰导出为实验性的 `.xwear`；不是自动生成权重或修穿模的工具 |
| [官方 XWear Packager](https://vroid.pixiv.help/hc/en-us/articles/38903414455449-How-to-install-the-XWear-Packager) | Unity／VCC | 另一条官方 XWear 转换路线，与 Blender 直出器按需选择 |

典型流程为：**参考底模 `.vrm` + 外部衣饰 → Blender 对位、绑定和材质整理 → Direct XWear 导出 `.xwear` → VRoid 换装 → 保存 `.xroid` / 导出 `.vrm`**。

Blender 4.2+ 可在 `Preferences → Get Extensions` 搜索 **VRM format**。本项目的 Direct XWear 需从仓库源码打包，再通过 `Preferences → Add-ons → Install from Disk` 安装，启用后出现在 `File → Export → Direct XWear — Experimental (.xwear)`。

完整的打包命令、安装步骤、导出条件、方向选择与排错见 **[Blender／XWear 接入指南](BLENDER_SETUP.zh-CN.md)**。当前直出器仅支持受限的不透明材质、静止绑定与弹簧数据，不导出完整 PBR、透明材质、morph 或动画。

只使用 MCP 捏脸、妆容或已有 XWear 时，不需要安装全部插件。它们不随 Python 依赖自动安装；后台运行 Blender 时也要确保那个 Blender 环境已启用所需插件。

## 推荐工作流

### 调整角色

1. 调用 `list_face_params`，取得当前 `model_token`，之后作为 `expected_model`。
2. 用 `list_parameters` 等读取当前可用参数，先采集基线图。
3. 分批调整，读回结果，并用 `capture_review` 检查正面、侧面和背面。
4. 用 `save_as` 在副本 `saves/` 下另存新的 `.vroid`。

重新打开模型或重启会话后，要重新取得 token。工具返回成功不能代替实际看图，也不会自动代表角色已经保存。

### 绘制妆容与美甲

1. 在普通编辑模式中列出部位与图层，确认要编辑的真实材质和画板。
2. 用 `open_texture_editor` 打开对应画板。需要保留导入 RGB 时，显式选择 `bake_colors=true`；它会把当前颜色烘焙进贴图，与之后的新笔触是不同操作。
3. 用 `export_makeup_region_mask` 或 `export_nail_uv_map` 获取当前模型的遮罩。
4. 面妆先 `preview_makeup_marks`，确认后再 `paint_makeup_marks`。美甲则依据导出的甲面遮罩准备透明 PNG，再用 `import_texture_layer` 导入为新图层；也可以用此方式导入已有妆容 PNG。
5. 检查实际渲染，再另存新文件，并重开核对。

`FaceSkin` 的眼下绘制必须明确指定 `area="under_eye"`；`MouthLine` 用于唇缘，`Mouth` 是口腔内部，不能当口红部位。遮罩与当前模型、参考层和几何绑定，更换模型、改脸型或重开后应重新获取。它不是原生三维自由画笔。

已有图层显隐与透明度通过 `set_texture_layer_state` 调整，需要新鲜的 `state_sha256`。妆容配方 CLI 见 `tools/replay_makeup_recipe.py --help`；它只接受匹配的底模与遮罩，不会自动适配不同脸型。

图层管理新增 `rename_texture_layer`、`delete_texture_layer`、`reorder_texture_layers`、`set_texture_layer_blend`。先重新列层，使用图层 `state_sha256`；删除／排序还需要同一图像的 `stack_sha256`。排序提交该图像从底到顶的完整 `layer_ids`，最后一层禁止删除。混合模式使用返回的原生 ID。四项操作支持原生撤销／重做，不自动保存；原生分组仍未实现，遇到组树会拒绝这四项修改。详见 [图层管理与验证](TEXTURE_LAYERS.md)。

### 装配服装并导出

`get_wear_status` → `open_wear_project` → `import_xwear` → `set_wear_fit` → `save_wear_project` → `export_wear_vrm`。

换装使用自己的 wear token。普通模型 token 不能替代它；妆容工具也不能在装配已经打开时直接使用。导出前按工具要求停止并恢复默认预览，提供明确的标题、作者与新文件路径。

外部服装需先具备可用的网格、骨架和绑定。XWear 导入与 VRM 导出不会自动修复穿插、错误权重或布料物理。

## 验证与开发

```powershell
# 离线检查与源码清单，不启动 VRoid
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest

# 额外执行原生分域检查，会启动指定副本；该副本必须空闲
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 `
  -Manifest -Native -Lab "D:\VRoid-Character-Lab"
```

检查输出 `checks.json` 与退出码，覆盖 Python 单元测试、工具 schema、JavaScript 语法和行为检查；`-Manifest` 增加源码清单检查。`-Provenance` 为继承实现替换的辅助检查，源码相似度数字本身不构成法律结论。

采纳社区分支前的代码验收在 Python 3.10／3.12 均为 **571 个测试通过、1 个跳过**；**12 组 JavaScript 行为检查、103 工具合同与 347 文件源码清单通过**。原有 99 工具输入 schema 保持，其后新增四个图层工具。F00／M00 图层专项各 11 项通过，含实际合成贴图变化及保存冷重开；分组未计为完成。当前工具数量以 [工具参考](tools/TOOLS.md) 为准。历史版本的验收数字见 [CHANGELOG.md](CHANGELOG.md)，当前范围见 [SCOPE.md](SCOPE.md)。

导出的文件可再用独立解析器检查：

```powershell
& .\.venv\Scripts\python.exe .\tools\vrm_inspect.py "D:\VRoid-Character-Lab\saves\avatar.vrm"
```

结构检查不代表完整 VRM 规范认证，也不代表外观、碰撞或游戏引擎物理验收。

2026-10-28 扩展后的真实窗口编辑与文件流程验收在 F00／M00 各通过 26 项，包含新建、绝对路径另存／打开、原位保存备份与冷重开、当前人物转换装、XWear 导入和 XRoid 保存重开。独立的 F00 连接生命周期验收为 18 项；此前五域检查与同进程体型→纹理→换装→导出保留各自原生证据。文档同步不视为重新运行这些原生流程，复现方式见 [连接说明](ATTACHED_SESSION.md)。

此前公开样例和 10 组 F00 身高／身体比例／上衣矩阵保留为历史证据，30 张保存前后原生视图逐像素一致。2026-10-20 已人工采用三视图作为技术回归基准；角色最终美术采用和独立外测仍待进行，见 [回归范围](REGRESSION.md)。

## 已知限制

- **身高须在造型完成后校准**：发型会改变原生测量值。此前约 1.4 cm 的“重开漂移”实际发生在保存前换发型时，旧验收比较了不同造型。现统一用实时 `live_centimeters` 校准，保存前后及冷重开按 0.05 cm 容差核对，并核对缩放参数；`centimeters` 是可能滞后的界面缓存值。
- **独立副本支持连续编辑**：已核构建通过主线程原生 PNG 解码与延后回调修复已复现的异步解码崩溃路径，可在同一进程改体型、编辑纹理并进入换装；切换前等待加载完成。状态见 `get_status.png_decoder` 和[恢复说明](RECOVERY.md)。
- **逐束可见发色尚未解决**：部分颜色元素虽能读回，但不驱动可见手绘发丝；目前可靠支持全局发色。
- **妆容与美甲定位有适用范围**：未知拓扑、共用 UV 或歧义部位会被拒绝，不能宣称任意模型都可自动识别。
- **M00 覆盖少于 F00**，不承诺同等效果。
- **真实窗口保护**：使用 VRoid 持有的纹理完成回调；弹窗、进度锁与活动画板会阻止不兼容操作。中断写入后通过 `get_attached_state` 检查，再以新凭据调用 `acknowledge_attached_state`。文件流程及尚未支持的操作详见[连接说明](ATTACHED_SESSION.md)。
- **后裙碰撞暂停且未解决**；截图里的服装仍是制作中候选。
- 原生批量编辑不是事务；发生部分成功或结果不确定时，先检查状态，不盲目重复写入。
- Godot 导入、MToon 最终外观、物理和游戏集成需要单独验证。

## 文档与许可

本项目非 pixiv／VRoid 官方产品。代码采用 [MIT](LICENSE)，重写说明与第三方来源见 [LICENSING.md](LICENSING.md)、[NOTICE](NOTICE)、[UPSTREAM.json](UPSTREAM.json) 和 [REWRITE.md](REWRITE.md)。示范截图不授予角色模型、服装素材或 VRoid Studio 的使用权，见 [截图说明](assets/showcase/README.md)。

- [工具参考](tools/TOOLS.md)：工具名称、参数和调用说明。
- [功能范围](SCOPE.md)：当前验收边界与未完成事项。
- [版本记录](CHANGELOG.md)：重构与验证情况。
- [重写记录](REWRITE.md)：替换过程与检查方法。
