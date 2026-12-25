"""Pack a single skinned surface onto an existing VRM 1.0 template skeleton.

Reuses the template's node hierarchy and skin inverseBindMatrices so the packed
garment stays aligned with the reference rig without rest-pose drift. Writes a
self-contained MToon 1.0 + KHR_materials_unlit VRM 1.0 file and verifies it via
``validate_vrm``.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import struct
from typing import Any
import uuid

import numpy as np

from ..vrm_export import validate_vrm
from .analyzer import analyze_skeleton_diff
from .extractor import extract_vrm_report
from .glb_reader import read_glb

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MTOON_EXT = "VRMC_materials_mtoon"
_UNLIT_EXT = "KHR_materials_unlit"


def compute_welded_smooth_normals(
    pos: np.ndarray,
    faces: np.ndarray,
    *,
    weld_tolerance: float = 1e-4,
) -> np.ndarray:
    """Compute area-weighted smooth normals welded across split UV seams."""
    pts = np.asarray(pos, dtype=np.float64)
    tris = np.asarray(faces, dtype=np.int64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
        raise ValueError("pos must be a non-empty (N, 3) array")
    if not np.isfinite(pts).all():
        raise ValueError("pos contains non-finite values")
    if tris.ndim != 2 or tris.shape[1] != 3 or len(tris) == 0:
        raise ValueError("faces must be a non-empty (M, 3) array")
    if int(tris.min()) < 0 or int(tris.max()) >= len(pts):
        raise ValueError("faces index out of range for pos")
    if not math.isfinite(weld_tolerance) or weld_tolerance <= 0:
        raise ValueError("weld_tolerance must be a positive finite number")

    quantized = np.round(pts / float(weld_tolerance)).astype(np.int64)
    _, inverse = np.unique(quantized, axis=0, return_inverse=True)
    accum = np.zeros((int(inverse.max()) + 1, 3), dtype=np.float64)
    v0 = pts[tris[:, 0]]
    face_normals = np.cross(pts[tris[:, 1]] - v0, pts[tris[:, 2]] - v0)
    for corner in range(3):
        np.add.at(accum, inverse[tris[:, corner]], face_normals)

    lengths = np.linalg.norm(accum, axis=1, keepdims=True)
    valid = lengths[:, 0] > 1e-12
    accum[valid] /= lengths[valid]
    accum[~valid] = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    return accum[inverse].astype(np.float32)


def _read_png_bytes(path: str | Path, label: str) -> bytes:
    png_path = Path(path)
    if not png_path.is_file():
        raise FileNotFoundError(f"Missing {label} PNG: {png_path}")
    blob = png_path.read_bytes()
    if not blob.startswith(_PNG_SIGNATURE):
        raise ValueError(f"{label} file is not a valid PNG: {png_path}")
    return blob


def _validate_rgb(values: Any, name: str) -> list[float]:
    if not isinstance(values, (list, tuple, np.ndarray)) or len(values) != 3:
        raise ValueError(f"{name} must contain exactly 3 finite numbers in 0..1")
    out: list[float] = []
    for item in values:
        val = float(item)
        if not math.isfinite(val) or not 0.0 <= val <= 1.0:
            raise ValueError(f"{name} values must be finite floats in 0..1")
        out.append(val)
    return out


def _validate_scalar(value: float, name: str, *, min_value: float | None = None,
                     max_value: float | None = None) -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite")
    if min_value is not None and val < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and val > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return val


def _chunk(tag: bytes, payload: bytes, pad_byte: bytes) -> bytes:
    pad = (-len(payload)) % 4
    if pad:
        payload = payload + pad_byte * pad
    return struct.pack("<I4s", len(payload), tag) + payload


def _select_target_node(src: dict[str, Any], target_mesh_name: str | None) -> int:
    nodes = src.get("nodes", [])
    meshes = src.get("meshes", [])
    candidates = [
        idx for idx, node in enumerate(nodes)
        if "mesh" in node and "skin" in node
    ]
    if not candidates:
        raise ValueError("Template VRM has no skinned mesh node")
    if target_mesh_name is None:
        return candidates[0]
    for idx in candidates:
        node = nodes[idx]
        mesh_name = str(meshes[int(node["mesh"])].get("name", ""))
        if node.get("name") == target_mesh_name or mesh_name == target_mesh_name:
            return idx
    raise ValueError(f"Template skinned mesh node not found: {target_mesh_name}")


def _validate_mesh_arrays(
    mesh_data: Mapping[str, Any],
    bone_count: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    for key in ("pos_bind", "uv", "joints", "weights", "faces"):
        if key not in mesh_data:
            raise KeyError(f"mesh_data missing required key: {key}")

    pos = np.asarray(mesh_data["pos_bind"], dtype=np.float32)
    if pos.ndim != 2 or pos.shape[1] != 3 or len(pos) == 0 or not np.isfinite(pos).all():
        raise ValueError("pos_bind must be a non-empty finite (N, 3) array")
    vert_count = len(pos)

    faces_raw = np.asarray(mesh_data["faces"])
    if faces_raw.dtype.kind not in ("i", "u"):
        raise ValueError("faces must contain integer vertex indices")
    faces = faces_raw.astype(np.int64)
    if faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0:
        raise ValueError("faces must be a non-empty (M, 3) triangle index array")
    if int(faces.min()) < 0 or int(faces.max()) >= vert_count:
        raise ValueError("faces index out of range for pos_bind")

    if "nrm_bind" in mesh_data and mesh_data["nrm_bind"] is not None:
        nrm = np.asarray(mesh_data["nrm_bind"], dtype=np.float32)
        if nrm.shape != (vert_count, 3) or not np.isfinite(nrm).all():
            raise ValueError("nrm_bind must be a finite (N, 3) array matching pos_bind")
    else:
        nrm = compute_welded_smooth_normals(pos, faces)

    uv = np.asarray(mesh_data["uv"], dtype=np.float32)
    if uv.shape != (vert_count, 2) or not np.isfinite(uv).all():
        raise ValueError("uv must be a finite (N, 2) array matching pos_bind")

    joints_raw = np.asarray(mesh_data["joints"])
    if joints_raw.dtype.kind not in ("i", "u"):
        raise ValueError("joints must contain integer skin joint indices")
    joints = joints_raw.astype(np.int64)
    if joints.shape != (vert_count, 4):
        raise ValueError("joints must have shape (N, 4) matching pos_bind")
    if bone_count > 65536:
        raise ValueError("Skin bone count exceeds uint16 JOINTS_0 range")
    if int(joints.min()) < 0 or int(joints.max()) >= bone_count:
        raise ValueError(f"joints index out of range 0..{bone_count - 1}")

    weights = np.asarray(mesh_data["weights"], dtype=np.float64)
    if weights.shape != (vert_count, 4) or not np.isfinite(weights).all():
        raise ValueError("weights must be a finite (N, 4) array matching pos_bind")
    if float(weights.min()) < 0.0:
        raise ValueError("weights must be non-negative")
    row_sums = weights.sum(axis=1, keepdims=True)
    if float(row_sums.min()) <= 1e-8:
        raise ValueError("Every vertex must have positive bone weight sum")
    weights_norm = (weights / row_sums).astype("<f4")

    return (
        pos.astype("<f4"),
        nrm.astype("<f4"),
        uv.astype("<f4"),
        joints.astype("<u2"),
        weights_norm,
        faces,
    )


def pack_single_prim_vrm(
    template_vrm: str | Path,
    mesh_data: Mapping[str, Any],
    base_png: str | Path,
    out_vrm: str | Path,
    *,
    shift_png: str | Path | None = None,
    nrm_png: str | Path | None = None,
    material_name: str = "Tops_00_CLOTH",
    mesh_name: str = "Garment",
    target_mesh_name: str | None = None,
    shade_color: tuple[float, float, float] | list[float] = (0.60, 0.63, 0.72),
    shading_shift: float = -0.24,
    shading_shift_scale: float = 0.30,
    shading_toony: float = 0.78,
    gi_eq: float = 0.56,
    normal_scale: float = 0.75,
    outline_width: float = 0.00075,
    outline_color: tuple[float, float, float] | list[float] = (0.055, 0.052, 0.064),
    disable_outline: bool = False,
    double_sided: bool = True,
    meta_name: str = "PackedGarment",
    meta_version: str = "1.0",
    meta_authors: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Pack one MToon 1.0 surface onto a template VRM 1.0 skeleton."""
    out_path = Path(out_vrm)
    if out_path.suffix.lower() != ".vrm":
        raise ValueError("Expected a .vrm output path")
    if out_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing VRM: {out_path}")

    shade_rgb = _validate_rgb(shade_color, "shade_color")
    outline_rgb = _validate_rgb(outline_color, "outline_color")
    shift_factor = _validate_scalar(shading_shift, "shading_shift", min_value=-1.0, max_value=1.0)
    shift_scale = _validate_scalar(shading_shift_scale, "shading_shift_scale", min_value=0.0, max_value=2.0)
    toony_factor = _validate_scalar(shading_toony, "shading_toony", min_value=0.0, max_value=1.0)
    gi_factor = _validate_scalar(gi_eq, "gi_eq", min_value=0.0, max_value=1.0)
    nrm_scale = _validate_scalar(normal_scale, "normal_scale", min_value=0.0, max_value=4.0)
    outline_factor = _validate_scalar(outline_width, "outline_width", min_value=0.0, max_value=0.1)

    template = read_glb(template_vrm)
    src = template.gltf
    src_ext = src.get("extensions", {})
    if "VRMC_vrm" not in src_ext:
        raise ValueError("Template must be a VRM 1.0 file with VRMC_vrm")

    target_node_idx = _select_target_node(src, target_mesh_name)
    src_skin_idx = int(src["nodes"][target_node_idx]["skin"])
    skin = deepcopy(src["skins"][src_skin_idx])
    bone_count = len(skin.get("joints", []))
    if bone_count == 0:
        raise ValueError("Template skin has no joints")

    pos, nrm, uv, joints, weights, faces = _validate_mesh_arrays(mesh_data, bone_count)

    base_bytes = _read_png_bytes(base_png, "base")
    shift_bytes = _read_png_bytes(shift_png, "shift") if shift_png is not None else None
    nrm_bytes = _read_png_bytes(nrm_png, "normal") if nrm_png is not None else None

    data = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def add_view(blob: bytes, target: int | None = None) -> int:
        pad = (-len(data)) % 4
        if pad:
            data.extend(b"\x00" * pad)
        offset = len(data)
        data.extend(blob)
        entry: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(blob)}
        if target is not None:
            entry["target"] = target
        buffer_views.append(entry)
        return len(buffer_views) - 1

    if "inverseBindMatrices" in skin:
        ibm_idx = int(skin["inverseBindMatrices"])
        ibm = template.read_accessor(ibm_idx, location=f"skins[{src_skin_idx}].inverseBindMatrices")
        if ibm.shape != (bone_count, 16) or not np.isfinite(ibm).all():
            raise ValueError("Template inverseBindMatrices must be finite with shape (joints, 16)")
        ibm_bytes = ibm.astype("<f4").tobytes()
        ibm_view = add_view(ibm_bytes)
        skin["inverseBindMatrices"] = len(accessors)
        accessors.append({
            "bufferView": ibm_view,
            "componentType": 5126,
            "count": bone_count,
            "type": "MAT4",
        })

    indices_flat = faces.reshape(-1)
    use_u32 = len(pos) > 65534
    indices = indices_flat.astype("<u4" if use_u32 else "<u2")
    index_component_type = 5125 if use_u32 else 5123

    v_pos = add_view(pos.tobytes(), 34962)
    v_nrm = add_view(nrm.tobytes(), 34962)
    v_uv = add_view(uv.tobytes(), 34962)
    v_jnt = add_view(joints.tobytes(), 34962)
    v_wgt = add_view(weights.tobytes(), 34962)
    v_idx = add_view(indices.tobytes(), 34963)

    def add_accessor(spec: dict[str, Any]) -> int:
        accessors.append(spec)
        return len(accessors) - 1

    a_pos = add_accessor({
        "bufferView": v_pos,
        "componentType": 5126,
        "count": int(len(pos)),
        "type": "VEC3",
        "min": pos.min(axis=0).tolist(),
        "max": pos.max(axis=0).tolist(),
    })
    a_nrm = add_accessor({
        "bufferView": v_nrm,
        "componentType": 5126,
        "count": int(len(nrm)),
        "type": "VEC3",
        "min": nrm.min(axis=0).tolist(),
        "max": nrm.max(axis=0).tolist(),
    })
    a_uv = add_accessor({
        "bufferView": v_uv,
        "componentType": 5126,
        "count": int(len(uv)),
        "type": "VEC2",
    })
    a_jnt = add_accessor({
        "bufferView": v_jnt,
        "componentType": 5123,
        "count": int(len(joints)),
        "type": "VEC4",
    })
    a_wgt = add_accessor({
        "bufferView": v_wgt,
        "componentType": 5126,
        "count": int(len(weights)),
        "type": "VEC4",
    })
    a_idx = add_accessor({
        "bufferView": v_idx,
        "componentType": index_component_type,
        "count": int(len(indices)),
        "type": "SCALAR",
    })

    images: list[dict[str, Any]] = [{"mimeType": "image/png", "bufferView": add_view(base_bytes)}]
    textures: list[dict[str, Any]] = [{"sampler": 0, "source": 0}]

    mtoon: dict[str, Any] = {
        "specVersion": "1.0",
        "shadeColorFactor": shade_rgb,
        "shadeMultiplyTexture": {"index": 0},
        "shadingShiftFactor": shift_factor,
        "shadingToonyFactor": toony_factor,
        "giEqualizationFactor": gi_factor,
        "outlineWidthMode": "none" if disable_outline else "worldCoordinates",
        "outlineWidthFactor": 0.0 if disable_outline else outline_factor,
        "outlineColorFactor": outline_rgb,
    }
    if shift_bytes is not None:
        shift_img_idx = len(images)
        images.append({"mimeType": "image/png", "bufferView": add_view(shift_bytes)})
        shift_tex_idx = len(textures)
        textures.append({"sampler": 0, "source": shift_img_idx})
        mtoon["shadingShiftTexture"] = {"index": shift_tex_idx, "scale": shift_scale}

    material: dict[str, Any] = {
        "name": material_name,
        "doubleSided": bool(double_sided),
        "alphaMode": "OPAQUE",
        "pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
        },
        "extensions": {
            _UNLIT_EXT: {},
            _MTOON_EXT: mtoon,
        },
    }
    if nrm_bytes is not None:
        nrm_img_idx = len(images)
        images.append({"mimeType": "image/png", "bufferView": add_view(nrm_bytes)})
        nrm_tex_idx = len(textures)
        textures.append({"sampler": 0, "source": nrm_img_idx})
        material["normalTexture"] = {"index": nrm_tex_idx, "scale": nrm_scale}

    nodes = deepcopy(src["nodes"])
    for idx, node in enumerate(nodes):
        node.pop("mesh", None)
        node.pop("skin", None)
        node.pop("weights", None)
        if idx == target_node_idx:
            node["mesh"] = 0
            node["skin"] = 0

    vrm_ext = deepcopy(src_ext["VRMC_vrm"])
    meta = dict(vrm_ext.get("meta", {}))
    meta.pop("thumbnailImage", None)
    meta["name"] = str(meta_name)
    meta["version"] = str(meta_version)
    if meta_authors is not None:
        authors = [str(author) for author in meta_authors if str(author).strip()]
        if not authors:
            raise ValueError("meta_authors must contain at least one non-empty author name")
        meta["authors"] = authors
    elif not meta.get("authors"):
        meta["authors"] = ["VRoid Character MCP"]
    vrm_ext["meta"] = meta
    # Drop template expressions and mesh annotations that point to replaced geometry/materials.
    vrm_ext.pop("expressions", None)
    if "firstPerson" in vrm_ext and isinstance(vrm_ext["firstPerson"], dict):
        vrm_ext["firstPerson"] = {
            **vrm_ext["firstPerson"],
            "meshAnnotations": [{"node": target_node_idx, "type": "both"}],
        }

    extensions: dict[str, Any] = {"VRMC_vrm": vrm_ext}
    extensions_used = {"VRMC_vrm", _UNLIT_EXT, _MTOON_EXT}
    if "VRMC_springBone" in src_ext:
        extensions["VRMC_springBone"] = deepcopy(src_ext["VRMC_springBone"])
        extensions_used.add("VRMC_springBone")

    doc: dict[str, Any] = {
        "asset": {
            "version": "2.0",
            "generator": str(src.get("asset", {}).get("generator") or "VRoid Character MCP"),
        },
        "scene": int(src.get("scene", 0)),
        "scenes": deepcopy(src.get("scenes", [{"nodes": [0]}])),
        "nodes": nodes,
        "skins": [skin],
        "meshes": [{
            "name": mesh_name,
            "primitives": [{
                "mode": 4,
                "attributes": {
                    "POSITION": a_pos,
                    "NORMAL": a_nrm,
                    "TEXCOORD_0": a_uv,
                    "JOINTS_0": a_jnt,
                    "WEIGHTS_0": a_wgt,
                },
                "indices": a_idx,
                "material": 0,
            }],
        }],
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
        "images": images,
        "textures": textures,
        "materials": [material],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(data)}],
        "extensionsUsed": sorted(extensions_used),
        "extensions": extensions,
    }

    json_bytes = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    body = _chunk(b"JSON", json_bytes, b" ") + _chunk(b"BIN\x00", bytes(data), b"\x00")
    payload = struct.pack("<4sII", b"glTF", 2, len(body) + 12) + body

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(payload)
        if out_path.exists():
            raise FileExistsError(f"Refusing to overwrite existing VRM: {out_path}")
        os.rename(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    validation = validate_vrm(out_path, vrm_version=1)
    return {
        "path": str(out_path),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "vertex_count": int(len(pos)),
        "triangle_count": int(len(faces)),
        "bone_count": bone_count,
        "index_component_type": index_component_type,
        "material_name": material_name,
        "mesh_name": mesh_name,
        "outline_mode": mtoon["outlineWidthMode"],
        "has_shift_texture": shift_bytes is not None,
        "has_normal_texture": nrm_bytes is not None,
        "validation": validation,
    }


def audit_packed_vrm(
    vrm_path: str | Path,
    *,
    base_vrm: str | Path | None = None,
    slot: str | None = None,
    mapping: dict[str, Any] | None = None,
    normalize_hips_y_offset: bool = False,
) -> dict[str, Any]:
    """Validate a packed VRM 1.0 using container, semantic and optional skeleton checks."""
    target = Path(vrm_path)
    validation = validate_vrm(target, vrm_version=1)
    report = extract_vrm_report(target, manual_mapping=mapping)
    skeleton_diff = None
    has_conflicts = False
    if base_vrm is not None:
        if not slot:
            raise ValueError("slot is required when base_vrm is provided")
        skeleton_diff = analyze_skeleton_diff(
            base_vrm,
            target,
            slot,
            manual_mapping=mapping,
            normalize_hips_y_offset=normalize_hips_y_offset,
        )
        has_conflicts = bool(skeleton_diff.get("has_conflicts"))

    return {
        "path": str(target),
        "sha256": validation["sha256"],
        "bytes": validation["bytes"],
        "ok": (not report["has_errors"]) and (not has_conflicts),
        "has_errors": bool(report["has_errors"]),
        "has_skeleton_conflicts": has_conflicts,
        "groups": sorted(report["grouped_items"].keys()),
        "diagnostics": report["diagnostics"],
        "validation": validation,
        "skeleton_diff": skeleton_diff,
    }
