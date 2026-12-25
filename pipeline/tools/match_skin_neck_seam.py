"""Match a body-skin PNG's neck seam RGB to a reference face-skin texture.

Designed to prepare a clean, non-destructive RGBA PNG layer that can be imported
onto VRoid's native BodySkin canvas via ``import_texture_layer``. Samples the
lowest opaque band of the face texture (or explicit UV/pixel regions) and applies
a smooth vertical color-ratio ramp across the body skin neck band so the head
and body share zero seam mismatch without repainting artistic details.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vroid_mcp.garments.glb_reader import read_glb  # noqa: E402


def _load_rgba(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        return np.asarray(img.convert("RGBA"), dtype=np.float32)


def _extract_material_png(vrm_path: Path, token: str) -> np.ndarray:
    glb = read_glb(vrm_path)
    materials = glb.gltf.get("materials", [])
    textures = glb.gltf.get("textures", [])
    images = glb.gltf.get("images", [])
    for mat in materials:
        name = str(mat.get("name", ""))
        if token.lower() in name.lower() and "skin" in name.lower():
            tex_info = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture", {})
            t_idx = tex_info.get("index")
            if isinstance(t_idx, int) and 0 <= t_idx < len(textures):
                img_idx = textures[t_idx].get("source")
                if isinstance(img_idx, int) and 0 <= img_idx < len(images):
                    raw = glb.buffer_view_bytes(images[img_idx])
                    with Image.open(io.BytesIO(raw)) as img:
                        return np.asarray(img.convert("RGBA"), dtype=np.float32)
    raise ValueError(f"Could not locate embedded {token} skin texture in {vrm_path}")


def _sample_band_rgb(rgba: np.ndarray, y_start: float, y_end: float) -> np.ndarray:
    h = rgba.shape[0]
    r0 = max(0, min(h - 1, int(round(y_start * h))))
    r1 = max(r0 + 1, min(h, int(round(y_end * h))))
    band = rgba[r0:r1]
    opaque = band[band[:, :, 3] >= 200.0]
    if len(opaque) == 0:
        raise ValueError(f"No opaque pixels found in vertical band [{y_start}, {y_end}]")
    return np.median(opaque[:, :3], axis=0)


def match_body_neck_to_face(
    face_rgba: np.ndarray,
    body_rgba: np.ndarray,
    out_png: str | Path,
    *,
    face_band: tuple[float, float] = (0.88, 0.98),
    body_band: tuple[float, float] = (0.02, 0.10),
    blend_end: float = 0.28,
) -> dict[str, Any]:
    """Color-match the top neck band of ``body_rgba`` to ``face_rgba``'s lower seam."""
    out_path = Path(out_png)
    if out_path.suffix.lower() != ".png":
        raise ValueError("Expected a .png output path")
    if out_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing PNG: {out_path}")
    if not 0.0 < blend_end <= 1.0 or blend_end <= body_band[1]:
        raise ValueError("blend_end must satisfy body_band[1] < blend_end <= 1.0")

    face_rgb = _sample_band_rgb(face_rgba, face_band[0], face_band[1])
    body_rgb = _sample_band_rgb(body_rgba, body_band[0], body_band[1])
    gain = np.clip(face_rgb / np.maximum(body_rgb, 1.0), 0.70, 1.40)

    h = body_rgba.shape[0]
    ys = (np.arange(h, dtype=np.float32) + 0.5) / float(h)
    t = np.clip((blend_end - ys) / max(blend_end - body_band[1], 1e-6), 0.0, 1.0)
    ramp = t * t * (3.0 - 2.0 * t)
    ramp[ys <= body_band[1]] = 1.0

    adjusted = body_rgba.copy()
    alpha_mask = adjusted[:, :, 3] > 0.0
    factor = 1.0 + ramp[:, None, None] * (gain[None, None, :] - 1.0)
    rgb = np.clip(adjusted[:, :, :3] * factor, 0.0, 255.0)
    adjusted[:, :, :3] = np.where(alpha_mask[:, :, None], rgb, adjusted[:, :, :3])

    out_bytes = io.BytesIO()
    Image.fromarray(np.round(adjusted).astype(np.uint8), mode="RGBA").save(out_bytes, format="PNG")
    payload = out_bytes.getvalue()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("xb") as stream:
        stream.write(payload)

    post_rgb = _sample_band_rgb(adjusted, body_band[0], body_band[1])
    return {
        "output": str(out_path),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "face_anchor_rgb": [round(float(v), 2) for v in face_rgb],
        "body_before_rgb": [round(float(v), 2) for v in body_rgb],
        "body_after_rgb": [round(float(v), 2) for v in post_rgb],
        "gain": [round(float(v), 4) for v in gain],
        "seam_delta_after": round(float(np.linalg.norm(post_rgb - face_rgb)), 3),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--vrm", type=Path, help="Read Face/Body skin textures from VRM 1.0")
    src_group.add_argument("--face-png", type=Path, help="Face skin PNG")
    parser.add_argument("--body-png", type=Path, help="Body skin PNG (required with --face-png)")
    parser.add_argument("--out", type=Path, required=True, help="New output PNG path")
    parser.add_argument("--face-band", type=float, nargs=2, default=(0.88, 0.98))
    parser.add_argument("--body-band", type=float, nargs=2, default=(0.02, 0.10))
    parser.add_argument("--blend-end", type=float, default=0.28)
    args = parser.parse_args(argv)
    if args.vrm:
        face_rgba = _extract_material_png(args.vrm, "face")
        body_rgba = _load_rgba(args.body_png) if args.body_png else _extract_material_png(args.vrm, "body")
    else:
        if not args.body_png:
            parser.error("--body-png is required with --face-png")
        face_rgba = _load_rgba(args.face_png)
        body_rgba = _load_rgba(args.body_png)
    report = match_body_neck_to_face(
        face_rgba,
        body_rgba,
        args.out,
        face_band=tuple(args.face_band),
        body_band=tuple(args.body_band),
        blend_end=args.blend_end,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
