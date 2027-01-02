# VRoid Character MCP

[English](README.md) · [简体中文](README.zh-CN.md) · **繁體中文**

透過本機 MCP 用戶端，讓 AI 在 VRoid Studio 裡調整五官和體型、繪製髮束與妝容、試穿服裝。先看多角度對照圖，再將角色另存成可編輯的專案，或匯出 VRM。

Windows x64 · 本機 stdio · 版本 `0.5.0.dev1` · [175 個工具](tools/TOOLS.md) · [MIT](LICENSE)

[發布狀態與路線](docs/release.md) · [提交 Issue](https://github.com/froz3ncore/VRoid-Character-MCP/issues/new/choose) · [參與貢獻](CONTRIBUTING.md)

[Flow Hair 獨立 Blender 外掛](docs/blender-flow-hair.md)可沿曲線建立分岔髮片，依肩背與衣物調整垂落方向。外掛採用 GPL-3.0-or-later，不增加 MCP 工具。

可在啟動參數中加入 `--profile hair`（髮型，42 個工具）或 `--profile compact`（常用編輯，69 個工具）。兩者使用獨立副本。預設 `full` 保留全部舊介面。[髮束局部塑形、預覽與工具選擇（簡體中文）](docs/hair-flow.md)

[快速開始](#快速開始) · [連接已開啟的視窗](#連接已開啟的視窗) · [服裝與動作](#服裝與動作) · [效果展示](#效果展示) · [故障排除](RECOVERY.md)

![偏分短狼尾六視圖，可見碎瀏海、單側露耳和後頸外翹髮尾](assets/showcase/plum-hair-six-views.png)

**Plum · 偏分短狼尾**　這款髮型在 VRoid 中保留了 19 個髮組、153 束可編輯髮束。六視圖由 Blender 5.2 使用自訂的 MToon 頭髮材質渲染。[對照 VRoid 原生預覽](assets/showcase/plum-hair-native.png) · [髮型製作流程（簡體中文）](docs/hair-flow.md)

| 手上的檔案 | 可以做什麼 |
|---|---|
| 新角色或 `.vroid` | 編輯參數、髮型與貼圖，用 `save_as` 另存角色，或用 `export_vrm` 直接匯出 VRM 0.x／1.0 |
| `.vroidcustomitem` | 匯入副本衣櫃，立即穿戴或稍後套用，也可匯出已登記的物品 |
| `.xwear` 服裝或 `.xroid` 換裝專案 | 調整貼合、檢查動作、儲存換裝專案或匯出 VRM 1.0 |
| 已匯出的 VRM 1.0 | 離線檢查衣物、比較骨架與身體遮罩，或拆出帶蒙皮的 GLB |

## 快速開始

請準備支援本機 stdio 的 MCP 用戶端、Git、Python 3.10 以上版本、Node.js 和 npm，並自行安裝 VRoid Studio。專案以檔案指紋辨識 **2.14.0 的指定組建**和 **pixiv 簽章獨立版 2.16.0**。目前不支援 Steam 2.16.0。[支援的組建](vroid_mcp/supported_builds.py)

### 1. 安裝伺服器

在 PowerShell 中執行。範例使用 D 槽與 Python 3.10，請依本機環境調整路徑和 Python 版本。

```powershell
git clone --branch main https://github.com/froz3ncore/VRoid-Character-MCP.git D:\VRoid-Character-MCP
Set-Location D:\VRoid-Character-MCP

py -3.10 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
```

更新現有專案後，請重新執行安裝 Python 相依套件及 `npm ci` 的命令。服裝分析需要 NumPy 和 Pillow。

### 2. 建立獨立副本

將 `$studio` 改為包含 `VRoidStudio.exe` 和 `GameAssembly.dll` 的安裝目錄。請在安裝目錄外為 `$lab` 指定一個**新目錄**，並預留一份完整安裝所需的空間。

~~~powershell
$studio = "C:\Program Files\VRoid Studio"
$lab = "D:\VRoid-Character-Lab"
& .\.venv\Scripts\python.exe .\prepare_lab.py --source $studio --lab $lab
& .\.venv\Scripts\python.exe .\tools\doctor.py --lab $lab
~~~

`prepare_lab.py` 複製並逐一核對檔案。`doctor.py` 檢查相依套件、組建和占用狀態，診斷時無須啟動 VRoid。每個副本都有獨立的設定、衣櫃及暫存目錄，同時只能供一個伺服器使用。路徑防護作用於程序內部。

### 3. 設定 MCP 用戶端

將以下伺服器加入用戶端的 stdio 設定。核對 Python、`launch.py` 和副本目錄這三個絕對路徑，再重新載入用戶端。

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

### 4. 試試唯讀操作

先請用戶端呼叫 `get_help`，傳入 `{"topic":"overview","language":"zh"}`。看到中文說明就表示已連線，這一步無須啟動 VRoid。接著可以直接說：

> 在獨立副本中列出臉部滑桿，告訴我目前眼睛相關的參數值，再讓我看正面和側面預覽。保留角色原樣。

第一次呼叫需要模型的工具時，伺服器會啟動副本並預設建立 F00 角色。需要 M00 時，在 `args` 中加入 `"--variant", "M00"`。若要開啟既有角色，加入 `"--model"` 和副本內 `.vroid` 的絕對路徑。若想操作已開啟的視窗，可在要求模型前直接連接該視窗。

## 連接已開啟的視窗

呼叫 `attach_open_vroid`，以 PID 指定目標視窗。此後編輯會直接影響該視窗尚未儲存的角色與衣櫃。若副本正在執行，請先儲存需要保留的工作。呼叫 `detach_open_vroid` 後，視窗會繼續執行。

| 連線後的儲存方式 | 結果 |
|---|---|
| `save_as` | 寫出新副本，保留原檔案關聯和未儲存標記 |
| `save_character_as` | 建立新檔，並將目前視窗切換至新檔 |
| `save_character` | 備份目前關聯的檔案，再覆寫原檔 |

取消請求後，VRoid 可能仍在執行操作。等原生工作結束，再用 `get_attached_state` 核對結果，取得新憑證後呼叫 `acknowledge_attached_state` 恢復編輯。若伺服器被強制終止並出現 `ATTACHED_NATIVE_WORK_OWNER_LOST`，請先在 VRoid 中檢查並另存，正常關閉視窗後再開啟已確認的檔案。[連線說明](ATTACHED_SESSION.md) · [復原步驟](RECOVERY.md)

## 編輯與複查

1. 用 `list_face_params` 讀取滑桿，將傳回的 `model_token` 作為 `expected_model`。重新開啟角色後再次取得。
2. 用 `capture_review` 拍一組基準圖。每次只改少量參數，讀回數值，再從相同角度比較。髮型會影響實測身高，建議完成造型後再校準。
3. 用 `save_as` 指定新檔名，例如 `portrait-01.vroid`。直接匯出一般角色時，向 `export_vrm` 提供新的 `.vrm` 檔名。模型缺少標題時補上 `title`。檔案位於副本的 `saves/` 目錄。

| 工作 | 操作入口 |
|---|---|
| 髮型 | 用 `list_hair_nodes` 找到筆刷群組，再依群組內的局部三維座標[繪製髮束](tools/TOOLS.md#draw_hair_strand)。可見髮色優先使用全域顏色。 |
| 圖層 | 開啟畫板並重新列出圖層，使用最新狀態與堆疊摘要重新命名、刪除、排序或混合。支援 26 種混合模式，暫不支援編輯原生資料夾。[圖層管理](TEXTURE_LAYERS.md) |
| 妝容、美甲與身體彩繪 | 先預覽遮罩內的筆觸、雀斑或貼花，再寫入新圖層。共用 UV 的左右部位可能一起變化。[身體彩繪](BODY_PAINT.md) |
| 自訂物品 | 把檔案放進副本 `saves/`，向 `import_custom_item` 傳入檔名。`wear="now"` 會立即穿戴，稍後穿戴則將傳回的 `registered_item.path` 交給 `apply_custom_item`。`export_custom_item` 也能匯出未穿戴的登記物品。 |
| 預設 | 首次在 VRoid 中執行 `sync_preset_cache`，之後可用 `search_preset_cache` 搜尋本機目錄。 |

## 服裝與動作

**換裝與匯出。** 先儲存角色。用 `get_wear_status` 取得 `wear_token`，作為換裝工具的 `expected_wear`。開啟專案會取代副本中的目前內容，須明確傳入 `discard_unsaved=true`。用 `open_wear_project` 開啟 `.vroid` 或 `.xroid`，改用傳回的新換裝權杖，再以 `import_xwear` 匯入衣物，再用 `set_wear_fit` 調整貼合。`save_wear_project` 儲存可編輯的專案，`export_wear_vrm` 匯出成品。

**檢查動作中的穿插。** 用 `capture_wear_pose_fit` 在獨立副本中擷取編輯姿勢及最多 7 個動作影格，或用 `analyze_wear_pose_fit` 離線複查既有檔案。報告會標出肩、腋下、袖口、腰部和下襬的可疑接觸位置。取樣可能漏掉影格之間的穿插，需要回看動作。[多姿勢診斷](docs/garments.md#多姿态适配诊断)

**批次匯出多套穿搭。** 先用 `plan_outfit_exports` 預檢。`export_outfit_batch` 僅在獨立副本中執行，每套穿搭都會重新開啟來源檔案，須明確允許捨棄未儲存的編輯。中斷時先查報告與已產生的檔案。[服裝分析與批次匯出](docs/garments.md)

**製作外部服裝。** 既有 XWear 可直接匯入。原始網格要先對位、綁定，再透過 [Direct XWear 外掛](pipeline/blender-addons/vroid_xwear_direct/) 或官方打包工具製作服裝套件。直出外掛支援有限的不透明材質和彈簧資料。[Blender 與 XWear 指南](BLENDER_SETUP.zh-CN.md)

## 效果展示

以下為 2026-10-19 開發驗證中的原生截圖。服裝與妝容是不同驗證場景的候選，尚未合併為最終角色；坐姿裙擺與穿插問題仍保留。

| 服裝裝配 | 局部妝容：保存重開 |
|:---:|:---:|
| ![原生換裝中的整套服裝正面預覽](assets/showcase/outfit-front.png) | ![眉色與眼下陰影高光繪製後的原生臉部近景](assets/showcase/makeup-after.png) |

完整的妝容前後對照、閉眼檢查與手指美甲近景見 [簡體中文圖文說明](README.zh-CN.md#效果展示)，來源與展示範圍見 [截圖說明](assets/showcase/README.md)。

### 外部製衣與髮型輔助工具：程序化 Blender 5.2 驗收

以下為 **2026-12-25** 於 Blender 5.2 LTS 產生的原創程序化測試幾何驗證拼圖（非 VRoid 原生截圖，不含私有模型或第三方貼圖）：

![跨體型參數化權重範本三姿態驗證](assets/showcase/weight-templates-poses.png)

| 單表面 VRM 1.0 回封雙版描邊 | 連通髮束掛耳變形前後 |
|:---:|:---:|
| ![vrm_packer.py 雙版描邊對比](assets/showcase/vrm-packer-outline-compare.png) | ![tuck_vrm_hair.py 掛耳變形前後對比](assets/showcase/hair-tuck-compare.png) |

對應輔助模組見 [VRM 服裝分析與批次匯出（簡體中文）](docs/garments.md) 與 [Blender 與 XWear 指南（簡體中文）](BLENDER_SETUP.zh-CN.md)，不新增 MCP 工具。

## 驗證與授權

從專案根目錄執行離線檢查，結果寫入 `checks.json`。檢查涵蓋版本資訊、Python、JavaScript、工具參數、產生的工具參考與原始碼清單。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
```

- [公開範例](PUBLIC_SAMPLE.md) · [實機驗收](docs/native-evidence/2026-11-14-pr1-completion.md) · [回歸記錄](REGRESSION.md) · [外部試用](BETA_TESTING.md)
- [功能範圍](SCOPE.md) · [更新記錄](CHANGELOG.md) · [遷移對照](MIGRATION.md) · [重寫記錄](REWRITE.md)

本專案由社群獨立維護，透過 Frida 在 Unity 主執行緒呼叫 VRoid Studio 原生方法。專案程式碼採 MIT 授權。VRoid Studio、角色資產與展示圖片的權利各自獨立。[授權說明](LICENSING.md) · [第三方署名](NOTICE) · [來源記錄](UPSTREAM.json)
