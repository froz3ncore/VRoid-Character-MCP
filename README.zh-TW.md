# VRoid Character MCP

[English](README.md) · [简体中文](README.zh-CN.md) · **繁體中文**

2026-11-13 已驗證簽名獨立安裝版 2.16.0：男女角色連接專項各 27 項通過，包含
有限 GC 壓力；各 20 次連續編輯入口及換裝／匯出／冷重開通過。副本保留已安裝
VRoid 的系統協定關聯。失敗診斷與驗收邊界見 [相容記錄](REGRESSION.md)。

本地 MCP 伺服器：預設驅動**一份可丟棄的 VRoid Studio 副本**，也可明確連接已開啟的 VRoid；透過
managed API 操作角色參數、貼圖與局部妝造、髮束、換裝組裝與 VRM 匯出。連線後可透過 MCP `tools/list` 查看實際提供的工具與參數。
不使用滑鼠自動化、OCR 或螢幕抓取。

狀態：**0.5.0.dev0 開發快照**（npm 對應 `0.5.0-dev.0`），尚未發布新的穩定版。
此 fork 的 [mcjo79 遷移對照表](MIGRATION.md)逐項列出 53 個來源工具的對應功能、測試與限制。既有原生測試是上游基線的歷史紀錄；遷移功能的實機操作、儲存後重開、匯出及畫面效果，仍須在相容的獨立副本中按[實機驗收清單](docs/superpowers/native-migration-acceptance.md)分別驗證。
角色美術是另一條工作線。範圍見 [SCOPE.md](SCOPE.md)。

[多姿勢適配診斷](docs/garments.md#多姿态适配诊断)支援原生定格擷取與離線複核，按左右肩腋、袖口、腰部和下擺定位間距變化與相交位置。

目前提供 [169 個工具](tools/TOOLS.md)，保留遷移前的 103 個介面，並增加服裝模板、[按 3D 路徑繪製髮束](tools/TOOLS.md#draw_hair_strand)、身體彩繪、雀斑、痣和足甲上色。範圍見 [BODY_PAINT.md](BODY_PAINT.md)。`get_help` 接受 `{"topic":"migration","language":"zh"}`，可離線查閱對照表。從 `return_to_main_menu` 取得 `menu_token`，以 `expected_menu` 傳給 `create_from_menu` 或 `open_from_menu` 即可在同一程序繼續操作。

[服裝分析與批次匯出](docs/garments.md)支援離線檢查 VRM 1.0 單品、比較骨架與身體遮罩、拆出帶蒙皮 GLB，以及在隔離副本中預檢和批次匯出穿搭。升級時請更新 NumPy 和 Pillow 相依套件。

在隔離副本中，將 `.vroidcustomitem` 放進 `lab/saves`，用檔名呼叫 [`import_custom_item`](tools/TOOLS.md#import_custom_item) 登記。選擇 `wear="now"` 立即穿戴，或選擇 `wear="later"`，之後將回傳的 `registered_item.path` 傳給 `apply_custom_item`。[`export_custom_item`](tools/TOOLS.md#export_custom_item) 將衣櫃中儲存的物品複製到 `lab/saves` 的新檔案，也可匯出尚未穿戴的物品。

連線後可向 `get_preset_framing` 傳入 `{"category":"Clothing/Tops"}` 查看上衣的預設取景，不會啟動 VRoid。`search_preset_cache` 查詢本機目錄，首次在相容副本執行 `sync_preset_cache` 前，搜尋結果可能為空。同槽服裝可用 `list_clothing_templates` 與 `add_clothing_template` 由內向外疊層。

已核構建支援同一進程連續編輯體型、貼圖及換裝；真實連接模式使用 VRoid 持有的完成回呼。
彈窗會阻止寫入，中斷操作須先檢查實際狀態再恢復，見 [恢復步驟](RECOVERY.md)。

## 效果展示

以下為 2026-10-19 開發驗證中的原生截圖。服裝與妝容是不同驗證場景的候選，尚未合併為最終角色；坐姿裙擺與穿插問題仍保留。

| 服裝裝配 | 局部妝容：保存重開 |
|:---:|:---:|
| ![原生換裝中的整套服裝正面預覽](assets/showcase/outfit-front.png) | ![眉色與眼下陰影高光繪製後的原生臉部近景](assets/showcase/makeup-after.png) |

完整的妝容前後對照、閉眼檢查與手指美甲近景見 [簡體中文圖文說明](README.zh-CN.md#效果展示)，來源與展示範圍見 [截圖說明](assets/showcase/README.md)。

## 不是什麼

- 非 pixiv／VRoid 官方產品，也無隸屬關係。
- 不是沙箱。agent 只保護這份可丟棄副本不寫出自己目錄，那是本機防護，不是作業系統邊界。
- 不構成 VRoid Studio、VRM 格式或任何產出角色的授權。見 [LICENSING.md](LICENSING.md)。

## 運作方式

連接已準備的副本前，用客戶端相同的解譯器執行
`.venv\Scripts\python.exe tools\doctor.py --lab <副本目錄>`。
診斷不啟動 VRoid，會檢查依賴、支援構建、非同步環境、副本占用與已知崩潰鍵。
報告、檢查範圍與恢復步驟見 [安裝診斷與恢復](RECOVERY.md)。
另有 [可重現最小樣例](PUBLIC_SAMPLE.md)，自行產生測試配件並保留 Blender 原始檔，
在新副本中驗證保存、冷重開與 VRM 匯出，不依賴私人展示服裝。
另見 [視覺回歸與覆蓋矩陣](REGRESSION.md) 與 [外部試用驗收](BETA_TESTING.md)。

`prepare_lab.py` 把支援的 VRoid Studio 安裝複製成一個 lab。預設伺服器啟動那份副本，
使用獨立 profile、獨立登錄鍵與自己的 `TEMP`，以 Frida 附加，並在 Unity 主執行緒呼叫
managed 方法。`attach_open_vroid` 可明確連接已開啟的 VRoid，編輯直接作用於真實角色與 profile，
不載入副本隔離守衛；`save_as` 保存新副本並保留原檔案關聯與未保存標記，`save_character` 原位保存前會保留核驗過的備份，`save_character_as` 可另存並關聯新檔案。
斷開不會關閉視窗。相容視窗可打開指定人物、保存當前人物副本後進入換裝、匯入 XWear 並保存新 XRoid；取代當前人物須 `discard_unsaved=true`，`new_character` 依原生退出流程完成新建替換，當前人物轉換裝須 `switch_to_wear=true`。人物／XWear／XRoid 流程支援明確的絕對路徑，普通檔名使用 lab 的 saves 目錄。普通編輯可匯出 VRM 0.x/1.0；
自訂物件保存到該視窗的原生衣櫃，核驗檔案與登記並保留人物檔案關聯及原有未保存標記。
連接和部件操作詳見 [既有工作階段與普通匯出](ATTACHED_SESSION.md)。

- `agent/profile_guard.js`：把使用者 profile 重導進 lab，並拒絕指向 lab 外的寫入、複製與子程序。
- `agent/main_thread.js`：主執行緒佇列、GC handle 保留與編輯器單例。
- `vroid_mcp/tools_*.py`：對外工具面，依領域分模組。
- `vroid_mcp/runtime.py`：程序生命週期、原生呼叫與產物檢查。

## 需求

- Windows。
- VRoid Studio **2.14.0 或已簽名獨立版 2.16.0**（Unity 6000.0.62f1）；須符合 `supported_builds.py` 的精確程式雜湊，已公布中繼資料指紋的組建還必須相符。未驗證的構建（含 Steam 2.16.0 雜湊）仍會被拒絕。[組建說明](docs/native-evidence/2026-11-07-vroid-216.md)
- Python 3.10+、Git、Node.js 與 npm（用於 Frida bridge 依賴與 JavaScript 檢查）。

## 安裝

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm install
.\.venv\Scripts\python.exe prepare_lab.py --source "C:\Program Files\VRoid Studio" --lab D:\vroidmcp\lab-test
~~~

來源安裝只會被讀取；已存在的 lab 不會被覆蓋。一個 lab 同時只能有一個伺服器佔用，
第二個會被拒絕並指出持有鎖的程序。

## 連接 MCP 客戶端

~~~json
{
  "mcpServers": {
    "vroid": {
      "command": "D:\\vroidmcp\\VRoid-MCP\\.venv\\Scripts\\python.exe",
      "args": ["D:\\vroidmcp\\VRoid-MCP\\launch.py", "--lab", "D:\\vroidmcp\\lab-test"]
    }
  }
}
~~~

## Blender、VRM 與 XWear 插件

外部衣飾要先整理網格、對位和綁定，再交給 VRoid 換裝。這幾個工具各自負責不同步驟：

| 工具 | 安裝位置 | 用途 |
|---|---|---|
| [VRM format / VRM Add-on for Blender](https://github.com/saturday06/VRM-Addon-for-Blender) | Blender | 導入參考 VRM、編輯 Humanoid 映射、MToon 與 VRM SpringBone |
| [本專案 Direct XWear 0.2.0](pipeline/blender-addons/vroid_xwear_direct/) | Blender | 將已綁定的衣飾匯出成受限的實驗性 `.xwear` |
| [官方 XWear Packager](https://vroid.pixiv.help/hc/en-us/articles/38903414455449-How-to-install-the-XWear-Packager) | Unity／VCC | 官方 XWear 轉換路線，可按需求選擇 |

Blender 4.2+ 可在 `Preferences → Get Extensions` 安裝 **VRM format**。本專案 Direct XWear 從原始碼打包成 ZIP，再用 `Add-ons → Install from Disk` 安裝；匯出菜單為 `File → Export → Direct XWear — Experimental (.xwear)`。

完整流程：參考 VRM 與外部網格 → Blender 對位／綁定 → 匯出 XWear → VRoid 換裝 → 保存 XRoid／匯出 VRM。直出器不支援完整 PBR、透明材質、morph 或動畫，也不自動修復權重或穿插。

打包、安裝、匯出前檢查及排錯詳見 [Blender／XWear 接入指南（簡中）](BLENDER_SETUP.zh-CN.md)。只用 MCP 編輯角色或導入現成 XWear 時，不需要安裝全部插件。

## 工作流

1. `list_face_params` 取得 `model_token`，之後作為 `expected_model`。
2. 先讀再寫：`list_parameters`、`list_hair_nodes`、`list_clothing_params`。
3. 用 `set_face_params`／`set_parameters`／`set_height` 寫入並回讀。
4. 用 `capture_review` 前後對照，並且真的看圖。
5. `save_as` 在 lab 的 `saves/` 另存新 `.vroid`。

換裝：`get_wear_status` → `open_wear_project` → `import_xwear` → `set_wear_fit`
→ `save_wear_project` → `export_wear_vrm`。換裝與一般編輯互不相通，各有自己的 token。

貼圖與妝造同樣走原生：列 region／layer、開啟對應畫板，再用原生歷史新增 PNG 圖層或
受限筆刷；換裝開啟時這些工具會拒絕執行。

## 驗證

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
~~~

會把 `TEMP`/`TMP` 固定到 `work\temp`，跑單元測試、工具 schema smoke、JavaScript
行為檢查與原始碼清單，輸出 `checks.json` 與 exit code。加 `-Native` 會對空閒 lab
每域跑一個唯讀呼叫（會啟動 VRoid）；加 `-Provenance` 會強制重寫比例門檻。

完整證明是乾淨 lab 端到端跑到匯出 VRM，再用 `tools/vrm_inspect.py` 獨立解析
（直接讀 GLB 與 VRM JSON chunk，不採信匯出器自己的報告）。指令見英文版 README。

## 已知限制

圖層支援原生重命名、刪除、從底到頂完整排序及 26 種混合模式，保留原生 Undo/Redo。圖層／堆疊雜湊防止陳舊寫入；原生分組尚未完成，遇到組樹會拒絕這四項修改。使用方式與驗證見 [圖層管理](TEXTURE_LAYERS.md)。

採納社群分支前的程式碼回歸在 Python 3.10／3.12 均為 **571 通過、1 跳過**；12 組 JS、103 工具合同與 347 檔案原始碼清單通過。原有 99 工具輸入 schema 保持，其後新增四個圖層工具。F00／M00 圖層專項各通過 11 項，包括實際合成貼圖變化及保存冷重開；分組未計為完成。目前工具數量以 [工具參考](tools/TOOLS.md) 為準。
2026-10-28 擴展後的 F00／M00 真實視窗編輯與檔案流程各通過 26 項，包括新建、絕對路徑另存／打開、原位保存備份與冷重開、當前人物轉換裝、XWear 匯入和 XRoid 保存重開。
另有獨立的 18 項 F00 連接生命週期，以及此前五域與同進程體型→貼圖→換裝→匯出記錄。版本與文件調整本身不算新的原生驗收，復現方式見 [連接說明](ATTACHED_SESSION.md)。

此前公開樣例與 10 組 F00 身高／比例／上衣矩陣保留為歷史證據，30 張儲存前後視圖逐像素一致。
2026-10-20 已人工採用三視圖作為技術回歸基準；角色最終美術採用與獨立外測仍待進行。

- **身高須在造型完成後校準**：髮型會改變原生測量。此前約 1.4 cm 的「重開漂移」
  實際發生在儲存前換髮型時，舊驗收比較了不同造型。現用即時 `live_centimeters`
  校準，儲存與冷重開按 0.05 cm 容差及縮放參數核對；`centimeters` 可能是滯後的介面快取。
- **逐束發色不可見**：`Level1BaseHair_*` 色彩通道可讀回，但 640×640 渲染 0 像素變化；
  全域 `colors/Hair/All` 則有 24.6% 變化，因此只支援全域發色。
- **M00** 沒有 F00 的等價覆蓋。
- **連續編輯與真實視窗保護**：已核構建使用主執行緒原生 PNG 解碼；真實連接使用 VRoid 持有的完成回呼，彈窗與中斷寫入會阻止後續編輯。檔案流程與限制詳見[連接說明](ATTACHED_SESSION.md)。
- **後裙碰撞暫停且未解決**，不會當作不存在。
- Godot 匯入、材質與物理需要另做引擎端驗證。

## 授權與來源

本倉庫最初 fork 自 `Karylcode/VRoid-MCP`，當時的 baseline 沒有授權檔，繼承實作因此被替換。
上游後續版本採用 MIT 授權；本次部分功能依該版本適配並保留其授權與出處。

- [LICENSE](LICENSE)：本倉庫原創程式碼的授權。
- [LICENSING.md](LICENSING.md)：範圍與仍被排除的部分。
- [UPSTREAM.json](UPSTREAM.json)：重寫度量的 26 條基線路徑。
- [REWRITE.md](REWRITE.md)：重寫台賬、行為閘門與進度。
- 內建的 preset／label 資料保留各自的 MIT 授權與出處，見 `vroid_mcp/data/*/LICENSE` 與 `NOTICE`。

`tools/check_provenance.py` 量測進度：逐路徑回報仍按序存在的基線行比例，並額外檢查
繼承行是否被搬進新模組。

## 目錄

工具細節見 [tools/TOOLS.md](tools/TOOLS.md)（由 live schema 產生），版本說明見
[CHANGELOG.md](CHANGELOG.md)，範圍見 [SCOPE.md](SCOPE.md)，重寫進度見 [REWRITE.md](REWRITE.md)。
