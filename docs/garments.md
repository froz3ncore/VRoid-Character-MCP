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

GLB 用于外部制衣。它保留静止骨架及被引用的纹理，可能带有共享图集。没有表情库、动画和弹簧模拟，不支持拆带形态键的服装。它不能直接作为 XWear 或原生自定义物品使用。先核对源模型许可与纹理内容，按需参考 [Blender 工作流](../BLENDER_SETUP.zh-CN.md)。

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

## 回归

合成夹具执行 `python -m pytest tests/test_garments.py -q`。真实验收使用单独的签名副本，运行上述流程后再加入一项只保留下装的任务，确认没有上一件的上衣、源文件 SHA-256 不变、各 VRM 实际表面与报告一致。另用 Blender 导入 GLB，检查三角面、材质、UV、骨架和权重。样本与导出物不随源码分发。
