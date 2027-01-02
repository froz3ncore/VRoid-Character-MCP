# VRoid Character MCP

**English** · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

Edit a character in VRoid Studio from a local MCP client. Adjust the face and body, draw hair and makeup, compare the results from several angles, then save an editable character or export a VRM.

Windows x64 · Local stdio · Version `0.5.0.dev1` · [175 tools](tools/TOOLS.md) · [MIT](LICENSE)

[Release status and roadmap](docs/release.md) · [Report an issue](https://github.com/froz3ncore/VRoid-Character-MCP/issues/new/choose) · [Contribute](CONTRIBUTING.md)

[Flow Hair for Blender](docs/blender-flow-hair.md) builds editable forked sheets from guide curves and fits them over shoulders and clothing. This independent GPL-3.0-or-later add-on adds no MCP tools.

For a smaller tool list, append `--profile hair` (42 tools) or `--profile compact` (69 tools) to the server arguments. Both use a managed copy. The default `full` keeps all existing tools. Use [shape_brush_hair](tools/TOOLS.md#shape_brush_hair) to preview brush strand changes before applying them.

[![MCP Badge](https://lobehub.com/badge/mcp/froz3ncore-vroid-character-mcp)](https://lobehub.com/mcp/froz3ncore-vroid-character-mcp)

[Quick start](#quick-start) · [Existing windows](#use-an-open-window) · [Garments and poses](#garments-and-poses) · [Examples](#in-action) · [Recovery](RECOVERY.md)

![Six views of a short wolf cut with side-swept bangs, one exposed ear and flipped ends at the nape](assets/showcase/plum-hair-six-views.png)

**Plum · Short wolf cut.** The hairstyle uses 153 editable strands in 19 VRoid groups. These six views were rendered in Blender 5.2 with a custom MToon hair material. [Compare the native VRoid preview](assets/showcase/plum-hair-native.png) · [Hair workflow](docs/hair-flow.md)

| Your starting point | What you can do |
|---|---|
| A new character or a `.vroid` | Edit sliders, hair and texture layers. Keep a new editable copy with `save_as` or export VRM 0.x / 1.0 with `export_vrm`. |
| A `.vroidcustomitem` | Register it in a disposable closet, wear it now or later, and export saved items. |
| An `.xwear` garment or `.xroid` assembly | Adjust fit in Dress-up, check motion, save the assembly and export VRM 1.0. |
| An exported VRM 1.0 | Inspect garments, compare skeletons and masks, or extract a skinned GLB offline. |

## Quick start

You need a local stdio MCP client, Git, Python 3.10+, Node.js with npm and your own compatible installation of VRoid Studio. The server checks exact builds of **2.14.0** and **pixiv-signed standalone 2.16.0**. Steam 2.16.0 is unsupported. [Recognized builds](vroid_mcp/supported_builds.py)

### 1. Install the server

Open PowerShell. The examples use drive D and Python 3.10. Adjust the paths and Python launcher version for your machine.

```powershell
git clone --branch main https://github.com/froz3ncore/VRoid-Character-MCP.git D:\VRoid-Character-MCP
Set-Location D:\VRoid-Character-MCP

py -3.10 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci
```

When updating an existing checkout, refresh the Python and npm dependencies. Garment analysis uses NumPy and Pillow.

### 2. Prepare a private copy

Set `$studio` to the folder containing `VRoidStudio.exe` and `GameAssembly.dll`. Choose a **new** lab directory outside that installation. Allow enough disk space for a full copy.

~~~powershell
$studio = "C:\Program Files\VRoid Studio"
$lab = "D:\VRoid-Character-Lab"
& .\.venv\Scripts\python.exe .\prepare_lab.py --source $studio --lab $lab
& .\.venv\Scripts\python.exe .\tools\doctor.py --lab $lab
~~~

The first command copies and verifies the installation. The diagnostic checks the lab without starting Studio. Run one server per lab. Each copy has its own profile, settings and temporary files. The process-level safeguards do not provide OS isolation.

### 3. Connect your client

Add this server to your client's stdio configuration. Match all three absolute paths to the directories above, then reload the client.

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

### 4. Try a first request

Ask your client to run `get_help` with `{"topic":"overview","language":"en"}`. The guide should appear without launching Studio. Then try this in the default copy.

> List the face sliders and show me the current eye settings. Take a front and side preview. Leave the character unchanged.

The first model request launches the copy. By default it creates an F00 character. Add `--variant M00` to the launch arguments for M00, or use `--model` with the absolute path of a `.vroid` already inside the lab. If you want to work in an existing window, attach before requesting a model.

## Use an open window

Call `attach_open_vroid` with the target PID. Edits now affect that window's unsaved work and its own closet. Save any work in a running copy before switching. `detach_open_vroid` leaves the window open.

| Save action in an attached window | Result |
|---|---|
| `save_as` | Writes a new copy and keeps the current file association and unsaved flag. |
| `save_character_as` | Creates a new file and makes it the active document. |
| `save_character` | Backs up the associated file, then saves in place. |

If a write is interrupted, inspect the model and files before acknowledging the result. A native task can outlive a cancelled client request. If the host dies and ownership cannot be verified, inspect and save in Studio, then close the window normally. [Session guide](ATTACHED_SESSION.md) · [Recovery](RECOVERY.md)

## Edit and review

1. Read `list_face_params` and pass its `model_token` as `expected_model`. Get a fresh token after opening another model.
2. Take a baseline with `capture_review`. Change a small set of sliders, read back the values and compare the same views. Calibrate height after styling because hair affects the live measurement.
3. Use `save_as` with a new filename such as `portrait-01.vroid`. For an ordinary VRM export, supply a new `.vrm` filename and a title if the model lacks one. Look in the lab's `saves/` directory.

| Task | Where to start |
|---|---|
| Hair | Find a brush group with `list_hair_nodes` and draw a strand from local 3D points with [draw_hair_strand](tools/TOOLS.md#draw_hair_strand). Use global colour for visible hair tint. |
| Texture layers | Open the matching canvas, list layers and use fresh state and stack hashes for edits. Raster layers support 26 blend modes. Folder editing remains unavailable. [Layer guide](TEXTURE_LAYERS.md) |
| Makeup and body paint | Preview masked strokes, freckles or decals before adding a layer. Check shared UVs and inspect the actual render. [Body paint](BODY_PAINT.md) |
| Custom items | Place a file in `saves/` and pass its filename to `import_custom_item` in copy mode. Choose `wear="now"` or apply the returned `registered_item.path` later. `export_custom_item` also handles unworn registrations. |
| Presets | Run `sync_preset_cache` once in Studio before searching the local catalog with `search_preset_cache`. |

## Garments and poses

**Dress-up.** Save your character first. Use `get_wear_status` to obtain the current `wear_token` for `expected_wear`. Opening a project replaces the current contents of the copy and requires `discard_unsaved=true`. Use the new wear token returned after opening. Open a `.vroid` or `.xroid` with `open_wear_project`, import clothing with `import_xwear`, then adjust `set_wear_fit`. Save the editable assembly with `save_wear_project` and export with `export_wear_vrm`.

**Check fit.** In a disposable copy, use `capture_wear_pose_fit` to sample the edit pose and up to seven motion frames. Use `analyze_wear_pose_fit` to compare saved captures offline. The report highlights shoulder, armpit, cuff, waist and hem contacts for visual review. Sampling can miss intersections between frames. [Pose examples in Chinese](docs/garments.md#多姿态适配诊断)

**Export several outfits.** Preflight with `plan_outfit_exports`. In copy mode, `export_outfit_batch` reopens the source for each outfit and discards unsaved edits with explicit confirmation. Review the report before resuming a failed batch. [Garment workflow in Chinese](docs/garments.md)

**Prepare external clothing.** To build an XWear package, fit and skin the mesh in Blender first. The included [Direct XWear add-on](pipeline/blender-addons/vroid_xwear_direct/) supports a limited opaque-material subset. Existing XWear packages can go straight into Dress-up. [Blender setup in Chinese](BLENDER_SETUP.zh-CN.md)

## In action

These are native screenshots from development validation on **2026-10-19**,
not generated mockups. The outfit and makeup are separate work-in-progress
candidates, not a single final avatar. [Image sources and scope](assets/showcase/README.md).

| Dress-up assembly | Native walking preview frame |
|:---:|:---:|
| ![Native full-outfit front view](assets/showcase/outfit-front.png) | ![The same outfit during a native walk preview](assets/showcase/outfit-walk.png) |

The clothing comes from an external modeling and rigging workflow. MCP imports,
adjusts, reviews, saves and exports it; seated-skirt intersections remain unresolved.

| Before eyebrow and under-eye painting | After painting, saved and reopened |
|:---:|:---:|
| ![Before local makeup painting](assets/showcase/makeup-before.png) | ![Eyebrow tint and under-eye shading after a cold reopen](assets/showcase/makeup-after.png) |

The makeup example preserves the eyebrow shape and adds bounded 2D shading below
the eyes. Native layer pixels, Undo/Redo and save/reopen were checked.

| Left index fingernail | Right thumbnail |
|:---:|:---:|
| ![Blue fingernail localization test](assets/showcase/nail-index.png) | ![Orange thumbnail localization test](assets/showcase/nail-thumb.png) |

These diagnostic colours demonstrate hand-nail masks and RGB texture import;
they are not a finished nail-art design. More detail, including a closed-eye
check, is in the [Chinese walkthrough](README.zh-CN.md#效果展示).

### External garment & hair helpers (procedural Blender 5.2 verification)

These three sheets use original procedural test geometry rendered in Blender 5.2 LTS on **2026-12-25** (not native VRoid screenshots and containing no third-party avatar assets).

![Parameterized weight templates across T-Pose, Idle and Walk poses](assets/showcase/weight-templates-poses.png)

| Single-prim VRM 1.0 dual outline packer | Connected-component hair ear-tuck |
|:---:|:---:|
| ![Dual outline comparison from vrm_packer.py](assets/showcase/vrm-packer-outline-compare.png) | ![Before and after ear-tuck comparison from tuck_vrm_hair.py](assets/showcase/hair-tuck-compare.png) |

Helpers live in [`vroid_mcp/garments/vrm_packer.py`](vroid_mcp/garments/vrm_packer.py), [`pipeline/blender-addons/vroid_xwear_direct/weight_templates.py`](pipeline/blender-addons/vroid_xwear_direct/weight_templates.py), [`pipeline/tools/tuck_vrm_hair.py`](pipeline/tools/tuck_vrm_hair.py) and [`pipeline/tools/match_skin_neck_seam.py`](pipeline/tools/match_skin_neck_seam.py) without adding MCP tools. See [garment workflow (Chinese)](docs/garments.md) and [Blender setup (Chinese)](BLENDER_SETUP.zh-CN.md).

## Verification and licensing

Run the offline suite from the repository root. It checks version metadata, Python, JavaScript, tool schemas, the generated tool reference and the source manifest, then writes `checks.json`.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
```

- [Public sample](PUBLIC_SAMPLE.md) · [Native acceptance](docs/native-evidence/2026-11-14-pr1-completion.md) · [Regression results](REGRESSION.md) · [External testing](BETA_TESTING.md)
- [Scope](SCOPE.md) · [Changelog](CHANGELOG.md) · [Migration matrix](MIGRATION.md) · [Rewrite history](REWRITE.md)

This independent project uses Frida to call VRoid Studio's managed API on Unity's main thread. It has no affiliation with pixiv. The MIT license covers project code. Studio, character assets and showcase images have separate rights. [Licensing](LICENSING.md) · [Notices](NOTICE) · [Origins](UPSTREAM.json)
