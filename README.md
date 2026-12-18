# VRoid Character MCP

[![MCP Badge](https://lobehub.com/badge/mcp/froz3ncore-vroid-character-mcp)](https://lobehub.com/mcp/froz3ncore-vroid-character-mcp)

**English** · [简体中文](README.zh-CN.md) · [繁體中文](README.zh-TW.md)

A local MCP server that normally drives **one disposable copy of VRoid Studio** through
the application's own managed API, with optional attachment to an existing session. It exposes tools for character
parameters, textures and local makeup, hair authoring, Dress-up assembly and
VRM export — with no mouse automation, no OCR and no screen scraping.

Status: **0.5.0.dev0 development snapshot** (npm: `0.5.0-dev.0`), with no new stable release or tag.
Use `capture_wear_pose_fit` in a disposable copy or `analyze_wear_pose_fit` offline to compare shoulders, armpits, cuffs, waist and hem across poses. See the [pose fit guide](docs/garments.md#多姿态适配诊断).

This tree exposes [169 tools](tools/TOOLS.md), including all 103 baseline interfaces, the mcjo79 migration, clothing-template tools, body paint and [3D-path strand drawing](tools/TOOLS.md#draw_hair_strand). See [BODY_PAINT.md](BODY_PAINT.md). The [migration matrix](MIGRATION.md) maps each of the 53 source tools to its public entry points.

[Garment workflow](docs/garments.md) (Chinese) · Inspect VRM 1.0 garments, compare skeletons and masks, export a skinned GLB offline, or preflight and export independent outfits in a disposable copy. Refresh dependencies for NumPy and Pillow.

In an isolated copy, place a `.vroidcustomitem` in `lab/saves` and pass its filename to [`import_custom_item`](tools/TOOLS.md#import_custom_item). Use `wear="now"` to wear it immediately, or use `wear="later"` and pass the returned `registered_item.path` to `apply_custom_item` when ready. [`export_custom_item`](tools/TOOLS.md#export_custom_item) copies the stored item, worn or unworn, to a new file in `lab/saves`.
It distinguishes implemented operations, offline tests and remaining limits. Earlier native runs cover the upstream baseline;
the migrated operations still need [native, save/reopen, export and visual checks](docs/superpowers/native-migration-acceptance.md) on a physical lab copy under an eligible Windows test profile.
Character art and sitting-skirt fit remain separate work. See [SCOPE.md](SCOPE.md).

For offline help call `get_help` with `{"topic":"migration","language":"en"}`. A cold server can answer
`get_preset_framing({"category":"Clothing/Tops"})` without launching VRoid.
`search_preset_cache` searches the local catalog; an empty result before the
first live `sync_preset_cache` is expected.

Validated copies support body, texture and Dress-up editing in one process.
Native PNG decoding runs on Unity's main thread with deferred callbacks to avoid
the reproduced asynchronous buffer-lifetime crash. Transitions wait for pending
callbacks. Attached windows use Unity-owned completions that survive host exit;
dialogs and interrupted edits have explicit guards. See [recovery](RECOVERY.md).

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

## What it is not

- Not an official pixiv/VRoid product and not affiliated with it.
- Not a sandbox. The agent guards the disposable copy against writing outside
  its own directory, but that is a local safeguard, not an OS boundary.
- Not a licence for VRoid Studio, the VRM format or any character produced with
  it. See [LICENSING.md](LICENSING.md).

## How it works

Before connecting a prepared lab, run
`.venv\Scripts\python.exe tools\doctor.py --lab <lab-directory>` with your
client's interpreter. This checks dependencies, supported binaries, the local
async environment, ownership and the known crash key without launching VRoid.
See [diagnostics and recovery](RECOVERY.md) for reports, limits and recovery.
The [public sample](PUBLIC_SAMPLE.md) generates its own test accessory and
reproduces editing, cold reopening and VRM export without private outfit assets.
See [visual regression and coverage](REGRESSION.md) and
[external beta acceptance](BETA_TESTING.md) for the next validation layers.

`prepare_lab.py` copies a supported VRoid Studio installation into a lab
directory. By default the server launches that copy, with a private profile, a private
registry key and its own `TEMP`, attaches with Frida, and calls managed methods
on Unity's main thread. `attach_open_vroid` can explicitly connect an existing
user-opened process. Edits then affect the user's unsaved model and profile;
the copy's isolation guard is not loaded. `detach_open_vroid` leaves it running.
In an attached window, `save_as` saves a new copy while preserving the original
association and dirty state; `save_character` saves in place with a verified backup,
and `save_character_as` creates and associates a new file. Compatible
windows can open characters, save the current character copy before Dress-up,
import XWear and save a new XRoid, including explicit absolute file paths. New
characters use `new_character` with explicit discard and native exit sequencing.
Ordinary VRM export writes under lab/saves. Custom item saves use the current
window's native closet, verify new files and registration, and preserve its
character filename and prior dirty state. Interrupted edits require state review.
See [existing sessions and ordinary export](ATTACHED_SESSION.md).

- `agent/profile_guard.js` — remaps the machine profile into the lab and refuses
  writes, copies or child processes that point outside it.
- `agent/main_thread.js` — the main-thread queue, GC handle retention and editor
  singletons.
- `vroid_mcp/tools_*.py` — the published tool surface, one module per domain.
- `vroid_mcp/runtime.py` — process lifecycle, native calls and artifact checks.

## Requirements

- Windows.
- VRoid Studio **2.14.0 or signed standalone 2.16.0** (Unity 6000.0.62f1), matching an exact
  `GameAssembly.dll` hash in `supported_builds.py`. A published metadata pin must match.
  Unverified builds, including the Steam 2.16.0 hash, remain rejected.
  See [package notes](docs/native-evidence/2026-11-07-vroid-216.md).
- Python 3.10+, Git, Node.js and npm (for the Frida bridge dependency and JavaScript checks).

## Install

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm install                     # frida-il2cpp-bridge for the agent
.\.venv\Scripts\python.exe prepare_lab.py --source "C:\Program Files\VRoid Studio" --lab D:\vroidmcp\lab-test
~~~

`prepare_lab.py` copies and hash-verifies the installation. The source install is
only read; an existing lab is never replaced.

## Connect an MCP client

Register a stdio server that runs `launch.py` with the lab:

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

One lab can be owned by one server at a time. A second server is refused and the
message names the process that holds the lock.

## Blender, VRM and XWear add-ons

External clothing needs mesh preparation, fitting and skinning before it becomes
a wearable package. These components have different roles:

| Component | Runs in | Role |
|---|---|---|
| [VRM format / VRM Add-on for Blender](https://github.com/saturday06/VRM-Addon-for-Blender) | Blender | Import a reference VRM; edit humanoid mappings, MToon and VRM SpringBone data |
| [Direct XWear 0.2.0, included here](pipeline/blender-addons/vroid_xwear_direct/) | Blender | Export prepared, skinned garment meshes as a restricted experimental XWear package |
| [Official XWear Packager](https://vroid.pixiv.help/hc/en-us/articles/38903414455449-How-to-install-the-XWear-Packager) | Unity / VCC | An alternative official route to converting clothing to XWear |

For Blender 4.2+, find **VRM format** under `Preferences → Get Extensions`.
Package this repository's `vroid_xwear_direct` folder as a ZIP and install it
through `Preferences → Add-ons → Install from Disk`. After enabling it, use
`File → Export → Direct XWear — Experimental (.xwear)`.

The flow is: reference VRM + external clothing → Blender fitting/skinning →
XWear export → VRoid Dress-up → XRoid save / VRM export. The direct writer
supports a limited opaque-material/rest-skinning/spring subset, not animation,
morphs, full PBR or transparent materials. The official Unity packager is an
alternative, not a prerequisite of the direct Blender route.

See the [Blender/XWear setup guide (Simplified Chinese)](BLENDER_SETUP.zh-CN.md)
for exact packaging commands, export checks and troubleshooting. Add-ons are
not installed by pip. Ordinary MCP editing or importing an existing XWear does
not require the entire Blender preparation workflow.

## Workflow

1. `list_face_params` → keep the returned `model_token` as `expected_model`.
2. Read before writing: `list_parameters`, `list_hair_nodes`, `list_clothing_params`.
3. Write with `set_face_params` / `set_parameters` / `set_height` and re-read.
4. Inspect with `capture_review` before and after; look at the images.
5. `save_as` writes a new `.vroid` under the lab's `saves/`.

For an outfit: `get_wear_status` → `open_wear_project` → `import_xwear` →
`set_wear_fit` → `save_wear_project` → `export_wear_vrm`. Dress-up is independent
of ordinary editing and has its own token.

Textures and makeup are native too: list regions and layers, open the matching
canvas (including Tops, InnerTop, Bottoms, ArmAccessory and Shoes), and add PNG
layers, clothing templates or bounded stamps through native history. `inspect_texture_canvas(compact=true)`
returns import IDs. `capture_review(include_images=false)` returns paths without image bytes.
`client_repl.py --compare` can render a local preset comparison. Those tools
refuse to run while a Dress-up assembly is open.
Raster layers also support guarded rename/delete/order and all 26 native blend
modes, with native Undo/Redo. Order is bottom to top; folder editing is unfinished.
See [layer management](TEXTURE_LAYERS.md) for fresh tokens, stack hashes and checks.

## Verify a checkout

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\run_checks.ps1 -Manifest
~~~

This pins `TEMP`/`TMP` into `work\temp`, runs the unit tests, the tool-schema
smoke against `tools/expected-tools.json`, the JavaScript behaviour checks and
the source manifest, and writes `checks.json` with an exit code. Add `-Native`
to exercise one read-only call per domain against a free lab (it launches VRoid),
and `-Provenance` to enforce the rewrite threshold described below.

The full proof is a clean-lab run that ends in an exported VRM:

~~~powershell
& .\.venv\Scripts\python.exe .\tools\e2e_clean_lab.py `
    --source "C:\Program Files\VRoid Studio" --lab D:\vroidmcp\lab-e2e `
    --xwear <outfit.xwear> --json .\work\e2e.json
& .\.venv\Scripts\python.exe .\tools\vrm_inspect.py .\lab-e2e\saves\e2e-clean-lab.vrm
~~~

`vrm_inspect.py` parses the GLB and the VRM JSON chunk directly, so the exporter's
own report is not the evidence.

## Known limitations

Historical code checks before this adoption recorded **571 Python tests passed / 1 skipped** on Python 3.10 and 3.12,
**twelve JS suites**, **103 tools** and a 347-file source manifest. The earlier 99
input schemas are unchanged; four raster-layer tools were added. F00 and M00
each passed 11 dedicated layer checks, including cold persistence and actual
renderer composition changes. The grouping boundary is documented separately.
Native evidence dated 2026-10-28 includes the expanded 26 attached-editing and
file-workflow checks each for F00/M00, plus the separate 18-check F00 attachment
lifecycle run. Earlier five-domain and continuous body/texture/Dress-up checks
through export retain their own evidence. Version/documentation changes do not
constitute a new native run. See [acceptance scope](SCOPE.md).

Signed standalone 2.16.0 has additional native evidence dated 2026-11-13:
F00/M00 each passed 27 attachment checks with bounded GC pressure and 20
continuous body-to-texture entries through Dress-up/export/cold persistence.
Copy mode preserves the installed protocol association. The [compatibility
record](REGRESSION.md) includes failed diagnostics and remaining limits.

The earlier public sample and 10-case F00 matrix remain historical evidence;
their 30 saved/cold views matched exact RGBA. A three-view technical baseline
was explicitly approved on 2026-10-20; it is not final-art adoption. Independent
external-user acceptance remains pending. See [regression scope](REGRESSION.md).

- **Calibrate height after styling.** Hair changes the native measured height.
  The earlier ~1.4 cm "reopen drift" compared a pre-hair value with a post-hair
  model; the change had already happened before saving. The solver now uses
  `live_centimeters` (`GetBodyHeight`), since UI `centimeters` can be cached.
  E2E checks target/live-height within 0.05 cm and preserved scale across cold reopen.
- **Per-strand hair colour is not visible.** Writing the `Level1BaseHair_*` colour
  channels reads back but changes 0 of 640x640 rendered pixels; global hair
  colour (`colors/Hair/All`) changes 24.6%. Only global colour is supported.
- **M00** has not received the coverage F00 has.
- **Continuous editing requires the validated decoder.** Its state appears in
  `get_status.png_decoder`. Attached sessions use Unity-owned callbacks and block
  writes during dialogs or until interrupted edits have been reviewed.
- **Rear-skirt collision is paused and unresolved**; it is not assumed away.
- Godot import, materials and physics require separate engine-side validation.

## Licensing and provenance

This repository began as a fork of `Karylcode/VRoid-MCP`; the historical baseline
had no licence and its inherited implementation was replaced. A later upstream
revision is MIT licensed and portions have since been adapted with attribution.

- [LICENSE](LICENSE) covers the original code in this repository.
- [LICENSING.md](LICENSING.md) states the scope and what is still excluded.
- [UPSTREAM.json](UPSTREAM.json) records the 26 baseline paths this rewrite is
  measured against.
- [REWRITE.md](REWRITE.md) is the ledger: how "rewritten" is measured, which
  behaviour gates must hold, and how far the replacement has progressed.
- Bundled preset and label data keeps its own MIT notices under
  `vroid_mcp/data/*/LICENSE` and `NOTICE`.

`tools/check_provenance.py` measures the progress: it reports, per inherited
path, the share of baseline lines still present in order, plus a cross-file pass
that finds inherited lines moved into new modules.

## Source layout

| Path | Purpose |
|---|---|
| `launch.py` | stdio entry point |
| `prepare_lab.py` | verified installation copy |
| `vroid_mcp/server.py` | server factory, lifecycle gate, session tools |
| `vroid_mcp/tools_*.py` | tool surface by domain |
| `vroid_mcp/texture_tools.py` | texture, layer and makeup tools |
| `vroid_mcp/runtime.py` | process lifecycle, native calls, artifacts |
| `agent/registry_guard.js` | per-copy settings and protocol registry routing |
| `vroid_mcp/closet_guard.py` | legacy, explicitly requested registry cleanup only |
| `vroid_mcp/lab_lock.py` | one owning process per lab, with its PID |
| `vroid_mcp/runtime_handle.py` | indirection so a restarted session reaches every tool |
| `agent/profile_guard.js` | profile remapping and outside-write refusal |
| `agent/main_thread.js` | main-thread queue and retained objects |
| `agent/operations.js` | model, history, saving and capture dispatch |
| `agent/parameters.js` | typed parameter bindings |
| `tools/run_checks.ps1` | one-command acceptance with a JSON report |
| `tools/TOOLS.md` | generated tool reference; `tools/list` gives the schemas served by a running checkout |
| `SCOPE.md` | must-do, may-skip and out-of-scope for 0.4.x |
| `REWRITE.md` | rewrite ledger and provenance gates |
| `CHANGELOG.md` | release notes |
