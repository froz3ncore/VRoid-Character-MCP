# Flow Hair · 在 Blender 中制作和试戴发片

独立的 Blender 插件，使用开放的四边形控制网格、沿发流铺开的 UV 和未应用的二级细分。输入可以是手工描绘的引导线或 JSON 配方。生成操作只增加新集合。插件不启动 VRoid，不向原生 MCP 注册工具。

## 安装与试做

在仓库根目录执行以下命令生成含源码的 ZIP。目标路径须为新文件。

```powershell
python tools/package_flow_hair.py flow_hair.zip
```

在 Blender 的插件偏好设置中用 **Install from Disk** 选择 ZIP，启用 Flow Hair。3D 视图按 N 打开 Flow Hair 侧栏。已用 Blender 5.2 LTS 后台注册和调用测试。打开已生成的网格不需要插件。

1. 使用 Z 向上、角色面朝 −Y 的场景。以当前场景的单位比例换算毫米。将 3D 游标放到预期发根，点击「从游标向下创建引导线」。默认引导线长 400 mm。
2. 可选参考图。选择一张已载入图片或从面板打开，设置参考高度，在游标处放置正视参考图。它是一个不参与渲染的图片空物体。正视图描出发流，侧视图校正深度。图片用于人工对照，不会自动推断遮挡区或从照片重建网格。
3. Tab 编辑引导线，首点为根，末点为梢。支持非闭合 Bezier 和 Poly 曲线。保持无重合点，首段避免平行 X 轴。回到物体模式，选一条或多条曲线。
4. 后发选「后背 +Y」，前发选「胸前 −Y」。指定身体网格，可附加一个只含承托衣物的集合。避免整个场景或无关道具。需要对照自由垂落时清空两项。
5. 点击「从选中曲线生成新集合」。单次最多 64 条路径。查看新建的 Flow Hair 集合，以及文本编辑器内的 Flow Hair.json 和 Flow Hair report.json。不同批次由 Blender 自动编号。多次生成后可隐藏之前的集合来比较。
6. 选中生成的网格，用「从发片取回生成时的引导线」恢复采样路径和参数。恢复的是生成当时的世界坐标，多段线不含原来的 Bezier 手柄，也不反推手工改过的发片。支撑物需按当前角色重新指定。选择 JSON 文本并按配方重放时，曲线形状与标量来自配方，材质和支撑来自面板。

### 让肩背决定弯折

先将波幅设为 0，在侧视图给一束垂直落下的头发做有支撑、无支撑的对照。程序在当前姿势读取包含修改器的网格，沿发长每约 4 mm、横排各顶点及相邻中点采样。分叉后跳过两支间的空隙。沿 Y 方向测量余量，取需要让位最多的一点带动整排，在接触前平滑过渡，之后保留已经获得的偏移，避免突然弹回。没有触发支撑则附加位移为零。沿路径的原有形状依然保留，若引导线自身已有折线，请先编辑它。

报告中的 first 是第一个需要让位的表面采样，bearing 是要求位移最大的位置，displacement_mm 是逐排让位量。单位都是毫米。位移上限 220 mm。根部已侵入支撑余量时，请外移根部或减小余量。对有多个相互分离的外壳、腋下和凹陷部位，沿单一轴取的外包络可能偏保守。前后方向需按束选择。支撑余量沿 Y 测量，不能保证表面法向的最小距离。

这是静态造型。移动衣物或换姿势后需重新生成。无动力学、蒙皮自动绑定、发束间自动避让或 VRoid 原生发束回写。默认检查单片的控制拓扑、UV、细分自交及其与支撑物的细分相交候选。遇到错误会撤销这次生成的集合。跨发片交叉需另跑下方检查并结合渲染判断。

### 配方和批处理

[最小示例](../pipeline/blender-addons/flow_hair/example.json) 可直接用文本编辑器打开后在插件面板重放。示例是独立造型，请勿直接当作任意角色的定位数据。每条路径的 points 是世界坐标毫米。参数见 [FIELDS](../pipeline/blender-addons/flow_hair/author.py)。

| 参数 | 用途 |
| --- | --- |
| width / ridge | 总宽与脊高，窄束和尖端自动收小 |
| roll / phase | 累计截面滚转角与波浪相位，度 |
| wave / cycles | X 向波幅与周期，前后让位由支撑决定 |
| fork / spread | 归一化分叉位置与展开量，fork 为 0 关闭 |
| rows | 纵向段数，横向固定 12 段 |
| side / gap / blend | BACK 或 FRONT、Y 向余量和过渡长度 |

在独立后台进程中运行。首条命令加载自己的场景，--support 可重复，--material 可选。第二条命令检查新集合。输出需使用新路径，原文件保持不变。

```powershell
$b = 'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
$t = 'pipeline/blender-addons/flow_hair/tressform'
& $b --background --factory-startup --disable-autoexec --python-exit-code 1 fitting.blend --python tools/build_flow_hair.py -- --recipe guides.json --support Body --out run01
& $b --background --factory-startup --disable-autoexec --python-exit-code 1 run01/hair.blend --python "$t/inspect_hair.py" -- --collection 'Flow Hair' --guide Body --pairs --materials --modes cage viewport render-levels --report run01/check.json
& $b --background --factory-startup --disable-autoexec --python-exit-code 1 --python tools/check_flow_hair.py
```

查看 run01/report.json 确认实际集合名。若已有同名集合，请在检查命令中用新名称。cage 使用未求值的基础网格，绑定姿势不同的角色需另查 viewport 和 render-levels。关节运动和所有姿势的贴合需另验。

## 复用边界

[插件源码](../pipeline/blender-addons/flow_hair/) 单独采用 GPL-3.0-or-later。上游固定于 [Lynays/tressform 31421e7](https://github.com/Lynays/tressform/tree/31421e7b1c7e21cdced8cb05cce61815ac4a9842/scripts)，打包时按 Git blob 身份核对。来源见 [NOTICE](../pipeline/blender-addons/flow_hair/NOTICE) 和 [COPYING](../pipeline/blender-addons/flow_hair/COPYING)。

- surface 与 deform_surface 负责截面、连续共享分叉、脊线迁移与变形检查。
- measure_flow 和 inspect_hair 用于路径测量、网格和静态接触检查。
- render_views、study_layers 和 inspect_repetition 可独立用于灰模多视图、分层观察与重复走势分析。原版诊断脚本保留命令行入口。
- 新增的曲线输入、静态肩背支撑、UV 与报告、配方回放和面板在插件本地运行。安装包不包含上游 Skill 材料、模型或私有图片。
