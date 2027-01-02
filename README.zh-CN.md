# VRoid Character MCP

[English](README.md) · **简体中文** · [繁體中文](README.zh-TW.md)

用自然语言让 AI 在本机 VRoid Studio 里捏脸、调整体型、绘制发束和妆容、试穿服装。你可以先看多角度对比图，再把角色另存为可编辑的工程，或导出 VRM。

Windows x64 · 本地 stdio · 版本 `0.5.0.dev2` · [175 个工具](tools/TOOLS.md) · [MIT](LICENSE)

[发布状态与路线](docs/release.md) · [提交 Issue](https://github.com/froz3ncore/VRoid-Character-MCP/issues/new/choose) · [参与贡献](CONTRIBUTING.md)

[Flow Hair 独立 Blender 插件](docs/blender-flow-hair.md)可从曲线制作分叉宽面发片，依肩背和服装调整垂落方向。插件采用 GPL-3.0-or-later，不增加 MCP 工具。

可在启动参数中追加 `--profile hair`（发型，42 个工具）或 `--profile compact`（常用编辑，69 个工具）。两者使用独立副本。默认 `full` 保留全部旧接口。[发束局部塑形、预览与工具选择](docs/hair-flow.md)

[快速开始](#快速开始) · [连接已打开的窗口](#连接已打开的窗口) · [服装与动作](#服装与动作) · [效果展示](#效果展示) · [故障恢复](RECOVERY.md)

![偏分短狼尾六视图，可见碎刘海、单侧露耳和后颈外翘发尾](assets/showcase/plum-hair-six-views.png)

**Plum · 偏分短狼尾**　这款发型在 VRoid 中保留了 19 个发组、153 束可编辑发束。六视图由 Blender 5.2 使用定制的 MToon 头发材质渲染。[对照 VRoid 原生预览](assets/showcase/plum-hair-native.png) · [发型制作流程](docs/hair-flow.md)

| 手里的文件 | 可以做什么 |
|---|---|
| 新角色或 `.vroid` | 调整参数、发型和贴图，用 `save_as` 另存角色，或用 `export_vrm` 直接导出 VRM 0.x／1.0 |
| `.vroidcustomitem` | 导入副本衣柜，立即穿戴或稍后应用，也可以导出已登记的物品 |
| `.xwear` 服装或 `.xroid` 换装工程 | 调整贴合、检查动作，保存换装工程或导出 VRM 1.0 |
| 已导出的 VRM 1.0 | 离线检查衣物、比较骨架与身体遮罩，或拆出带蒙皮的 GLB |

## 快速开始

准备好支持本地 stdio 的 MCP 客户端、Git、Python 3.10 及以上版本、Node.js 和 npm。请自行安装 VRoid Studio。项目按文件指纹识别 **2.14.0 的指定构建**和 **pixiv 签名独立版 2.16.0**。目前不支持 Steam 2.16.0。[支持的构建](vroid_mcp/supported_builds.py)

### 1. 安装服务

在 PowerShell 中执行。示例使用 D 盘和 Python 3.10，请按本机环境调整目录和 Python 版本。

```powershell
git clone --branch main https://github.com/froz3ncore/VRoid-Character-MCP.git D:\VRoid-Character-MCP
Set-Location D:\VRoid-Character-MCP

py -3.10 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
```

已有仓库更新后，重新运行安装 Python 依赖和 `npm ci` 的命令。服装分析需要 NumPy 和 Pillow。

### 2. 创建独立副本

把 `$studio` 改成包含 `VRoidStudio.exe` 和 `GameAssembly.dll` 的安装目录。为 `$lab` 指定安装目录外的**新目录**，并预留一份完整安装所需的空间。

~~~powershell
$studio = "C:\Program Files\VRoid Studio"
$lab = "D:\VRoid-Character-Lab"
& .\.venv\Scripts\python.exe .\prepare_lab.py --source $studio --lab $lab
& .\.venv\Scripts\python.exe .\tools\doctor.py --lab $lab
~~~

`prepare_lab.py` 复制并逐文件校验安装内容。`doctor.py` 检查依赖、构建和占用情况，诊断时无需启动 VRoid。每个副本拥有独立的配置、衣柜和临时目录，同时只能由一个服务使用。副本的路径保护作用于进程内部。

### 3. 配置 MCP 客户端

将下面的服务加入客户端的 stdio 配置。核对 Python、`launch.py` 和副本目录这三个绝对路径，然后重载客户端。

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

### 4. 试一次只读操作

先让客户端调用 `get_help`，参数为 `{"topic":"overview","language":"zh"}`。看到中文说明就表示服务已连接，这一步无需启动 VRoid。接下来可以直接说：

> 在独立副本里列出脸部滑杆，告诉我当前眼睛相关的参数值，再给我看正面和侧面预览。保留角色原样。

首次调用需要模型的工具时，服务会启动副本并默认创建 F00 角色。需要 M00 时可在 `args` 中追加 `"--variant", "M00"`。要打开已有角色，可追加 `"--model"` 和副本内 `.vroid` 的绝对路径。想操作已经打开的窗口，可以在请求模型前直接连接该窗口。

## 连接已打开的窗口

调用 `attach_open_vroid`，用 PID 指定目标窗口。此后编辑会直接影响该窗口的未保存角色和衣柜。如果已有副本在运行，先保存需要保留的工作。调用 `detach_open_vroid` 后，窗口会继续运行。

| 连接窗口后的保存方式 | 结果 |
|---|---|
| `save_as` | 写出新副本，保留原文件关联和未保存标记 |
| `save_character_as` | 创建新文件，并让当前窗口切换到它 |
| `save_character` | 备份当前关联的文件，再原位保存 |

取消请求后，VRoid 可能仍在执行操作。等原生任务结束，再用 `get_attached_state` 核对实际结果，用新凭据调用 `acknowledge_attached_state` 恢复编辑。如果服务被强制终止并提示 `ATTACHED_NATIVE_WORK_OWNER_LOST`，请在 VRoid 中检查并另存，正常关闭窗口后再打开已确认的文件。[连接说明](ATTACHED_SESSION.md) · [恢复步骤](RECOVERY.md)

## 编辑和复查

1. 用 `list_face_params` 读取滑杆，把返回的 `model_token` 作为 `expected_model`。重新打开角色后再次获取。
2. 用 `capture_review` 拍一组基准图。每次只改少量参数，读回数值，再用相同角度对比。发型会影响实测身高，建议完成造型后再校准。
3. 用 `save_as` 指定新文件名，例如 `portrait-01.vroid`。直接导出普通角色时，向 `export_vrm` 提供新的 `.vrm` 文件名。模型缺少标题时补上 `title`。文件位于副本的 `saves/` 目录。

| 任务 | 操作入口 |
|---|---|
| 发型 | 用 `list_hair_nodes` 找到笔刷组，再按组内局部三维坐标[绘制发束](tools/TOOLS.md#draw_hair_strand)。可见发色优先使用全局颜色。 |
| 图层 | 打开画板并重新列层，使用最新状态和图层栈摘要进行重命名、删除、排序或混合。支持 26 种混合模式，暂不支持编辑原生文件夹。[图层管理](TEXTURE_LAYERS.md) |
| 妆容、美甲与身体彩绘 | 先预览遮罩内的笔触、雀斑或贴花，再写入新图层。共享 UV 的左右部位可能一起变化。[身体彩绘](BODY_PAINT.md) |
| 自定义物品 | 把文件放进副本 `saves/`，向 `import_custom_item` 传文件名。`wear="now"` 会立即穿戴，默认稍后穿戴时将返回的 `registered_item.path` 交给 `apply_custom_item`。`export_custom_item` 也能导出未穿戴的登记物品。 |
| 预设 | 首次在 VRoid 中运行 `sync_preset_cache`，之后可用 `search_preset_cache` 搜索本地目录。 |

### 绘制妆容与美甲

1. 在普通编辑模式中列出部位与图层，确认要编辑的真实材质和画板。
2. 用 `open_texture_editor` 打开对应画板。需要保留导入 RGB 时，显式选择 `bake_colors=true`；它会把当前颜色烘焙进贴图，与之后的新笔触是不同操作。
3. 用 `export_makeup_region_mask` 或 `export_nail_uv_map` 获取当前模型的遮罩。
4. 面妆先 `preview_makeup_marks`，确认后再 `paint_makeup_marks`。美甲则依据导出的甲面遮罩准备透明 PNG，再用 `import_texture_layer` 导入为新图层；也可以用此方式导入已有妆容 PNG。
5. 检查实际渲染，再另存新文件，并重开核对。

`FaceSkin` 的眼下绘制必须明确指定 `area="under_eye"`；`MouthLine` 用于唇缘，`Mouth` 是口腔内部，不能当口红部位。遮罩与当前模型、参考层和几何绑定，更换模型、改脸型或重开后应重新获取。它不是原生三维自由画笔。

已有图层显隐与透明度通过 `set_texture_layer_state` 调整，需要新鲜的 `state_sha256`。妆容配方 CLI 见 `tools/replay_makeup_recipe.py --help`；它只接受匹配的底模与遮罩，不会自动适配不同脸型。

图层管理新增 `rename_texture_layer`、`delete_texture_layer`、`reorder_texture_layers`、`set_texture_layer_blend`。先重新列层，使用图层 `state_sha256`；删除／排序还需要同一图像的 `stack_sha256`。排序提交该图像从底到顶的完整 `layer_ids`，最后一层禁止删除。混合模式使用返回的原生 ID。四项操作支持原生撤销／重做，不自动保存；原生分组仍未实现，遇到组树会拒绝这四项修改。详见 [图层管理与验证](TEXTURE_LAYERS.md)。

## 服装与动作

**换装与导出。** 先保存角色。用 `get_wear_status` 获取 `wear_token`，作为换装工具的 `expected_wear`。打开工程会替换副本中的当前内容，需要明确传入 `discard_unsaved=true`。通过 `open_wear_project` 打开 `.vroid` 或 `.xroid`，改用返回的新换装令牌，再用 `import_xwear` 导入衣物，再用 `set_wear_fit` 调整贴合。`save_wear_project` 保存可编辑的装配，`export_wear_vrm` 导出成品。

**检查动作中的穿插。** 在独立副本中，用 `capture_wear_pose_fit` 采集编辑姿态和最多 7 个动作帧。已有采集文件可用 `analyze_wear_pose_fit` 离线复核。报告标出肩、腋下、袖口、腰部和下摆的可疑接触位置。抽样可能漏掉帧间穿插，需要回看动作。[多姿态适配诊断](docs/garments.md#多姿态适配诊断)

**批量导出多套搭配。** 先用 `plan_outfit_exports` 预检。`export_outfit_batch` 只在独立副本内执行，每套搭配都会重新打开源文件，需明确允许丢弃未保存的编辑。中断时先查报告和已生成的文件。[服装分析与批量导出](docs/garments.md)

**制作外部服装。** 已有 XWear 可以直接导入。原始网格要先对位、绑定，再通过 [Direct XWear 插件](pipeline/blender-addons/vroid_xwear_direct/) 或官方打包工具生成服装包。直出插件支持有限的不透明材质和弹簧数据。[Blender 与 XWear 指南](BLENDER_SETUP.zh-CN.md)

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

### 外部制衣与发型辅助工具：程序化 Blender 5.2 验收

以下三张拼图使用 **2026-12-25** 在 Blender 5.2 LTS 中生成的原创程序化测试几何（非 VRoid 原生截图，不含私有模型或第三方角色贴图），对应新增的无 MCP 合同变更辅助模块：

![跨体型参数化权重模板三姿态验证](assets/showcase/weight-templates-poses.png)

| 单表面 VRM 1.0 回封双版描边 | 连通发束挂耳变形前后 |
|:---:|:---:|
| ![vrm_packer.py 双版描边对比](assets/showcase/vrm-packer-outline-compare.png) | ![tuck_vrm_hair.py 挂耳变形前后对比](assets/showcase/hair-tuck-compare.png) |

模块位置：[`vrm_packer.py`](vroid_mcp/garments/vrm_packer.py)、[`weight_templates.py`](pipeline/blender-addons/vroid_xwear_direct/weight_templates.py)、[`tuck_vrm_hair.py`](pipeline/tools/tuck_vrm_hair.py) 与 [`match_skin_neck_seam.py`](pipeline/tools/match_skin_neck_seam.py)（不新增 MCP 工具）。详见 [VRM 服装分析与批量导出](docs/garments.md) 与 [Blender 与 XWear 指南](BLENDER_SETUP.zh-CN.md)。

## 验证与许可

在仓库根目录运行离线检查，结果写入 `checks.json`。检查覆盖版本信息、Python、JavaScript、工具参数、生成的工具参考和源码清单。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
```

- [公开样例](PUBLIC_SAMPLE.md) · [实机验收](docs/native-evidence/2026-11-14-pr1-completion.md) · [回归记录](REGRESSION.md) · [外部试用](BETA_TESTING.md)
- [功能范围](SCOPE.md) · [更新记录](CHANGELOG.md) · [迁移对照](MIGRATION.md) · [重写记录](REWRITE.md)

本项目由社区独立维护，经由 Frida 在 Unity 主线程调用 VRoid Studio 原生方法。项目代码采用 MIT 许可。VRoid Studio、角色资产和展示图片的权利各自独立。[许可说明](LICENSING.md) · [第三方署名](NOTICE) · [来源记录](UPSTREAM.json)
