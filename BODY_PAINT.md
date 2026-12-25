# Body paint, freckles, moles and toenails

These tools extend the existing mask and new-layer path. They do not replace
`export_makeup_region_mask` / `paint_makeup_marks` (cheek, mouth line, eyelid,
eyebrow, under-eye) or `export_nail_uv_map` (ten fingernails on the Hand mesh).

Offline tests cover clipping, alpha, seeds, placement and stale rejection.
Local native acceptance records cover body marks and decals on disposable
F00/M00 copies. Freckle/mole previews and toenail refusal are separate checks;
they do not establish native toenail painting or final visual acceptance.

## What already existed

- `list_texture_regions` / `inspect_texture_renderers` can see `BodySkin` and the
  Foot renderer, but they do not paint.
- `pick_texture_uv` can sample Face, Body, Hand or Foot. The hit is a coordinate,
  not a paint.
- Face makeup masks refuse `BodySkin`, `Mouth` (oral cavity) and whole `FaceSkin`
  except `area='under_eye'`.
- `export_nail_uv_map` requires `J_Bip_[LR]_(Thumb|Index|Middle|Ring|Little)3`
  on the Hand mesh. It is not a toenail tool.

## New flow

1. Open the BodySkin canvas with `open_texture_editor`.
2. `export_body_paint_mask`. The mask is that image's UV triangles. `shared_uv_pixels`
   counts pixels used by surfaces more than 2 cm apart. Those sides are not
   independent; `mirror_x` only mirrors the canvas.
3. Preview, then paint, with the same arguments:
   - `preview_body_marks` / `paint_body_marks` for strokes and stamps.
   - `preview_body_decal` / `paint_body_decal` for one PNG already in lab `saves/`.
     `scale` is the source width divided by the shorter canvas side. `rotation_deg`
     is clockwise about `center` in top-left canvas space. Source alpha is copied.
     An opaque pixel outside the mask is rejected. The source file is not rewritten.
   - `preview_freckles` / `paint_freckles` on a Cheek or BodySkin mask. `seed`
     repeats the placement. Eye, lip and lash masks are refused.
   - `preview_moles` / `paint_moles` on Cheek, under-eye FaceSkin, or BodySkin.
4. Each paint imports one new native layer. Undo `history_command_count`. The
   model is not saved.

## Toenails

`inspect_toenail_targets` reads the Foot renderer. It accepts only connected
components weighted exclusively to `J_Bip_[LR]_Toe0`..`Toe4` or, failing that,
one opposed cap pair on `J_Bip_[LR]_ToeBase`. The ToeBase result is one target
per foot (`L_toes` / `R_toes`) and `individual_toes_separable` is false.

If no such cap exists, the tool returns `separable: false` and a reason. It does
not invent UV boxes or call `export_nail_uv_map`.

When `separable` is true, open the corresponding native canvas and call
`preview_toenail_color` / `paint_toenail_color` with the map id. A matching
texture size is insufficient: the tools require a unique editable image whose
cap triangle positions, UVs and named skin weights match the measured Foot,
and reject target pixels shared with any other canvas surface. This direct
mapping is conservative; changed poses, atlas remapping or unknown bone
identities are refused. Geometry, image ownership and dimensions are checked
again immediately before import. Color is written only on the verified caps.

## Neck seam color matching helper

For matching a prepared body-skin PNG to a character's `Face_00_SKIN` neck
seam before importing onto the native `BodySkin` canvas via
`import_texture_layer`, run `pipeline/tools/match_skin_neck_seam.py --vrm
<avatar.vrm> --out <matched-body.png>` (or pass `--face-png` and `--body-png`).
It computes a bounded RGB ratio from the opaque seam bands, blends smoothly
down the neck, and refuses to overwrite existing files.

When opening the `BodySkin` canvas for that import, pass `bake_colors=true` to
`open_texture_editor`. With `bake_colors=false`, Studio continues to interpret
the native `BodySkin` layer stack through its skin color ramp (the default
layer is a greyscale shading mask), which washes out imported final RGB
textures and discards hue adjustments on export.

## Local acceptance

Use a new output directory and a disposable lab.

```powershell
python tools/check_native_domains.py --lab <prepared-lab> --json <new>/domains.json
```

Then, on F00 and again on M00:

1. `export_body_paint_mask` on BodySkin. Record `shared_uv_pixels`.
2. Preview and paint a small mark and a decal. Undo the reported native
   `history_command_count`, then redo and check the pixels. `save_as`,
   reopen, and confirm the new layer is still the only added pixels.
3. `preview_freckles` twice with the same seed and compare `png_sha256`.
4. `inspect_toenail_targets`. If `separable` is false, stop and keep the reason.
   Do not paint the foot from the hand nail map. If it is true, paint one target,
   undo, save, and cold-reopen.

Version allowlists and attached-session guards are unchanged.
