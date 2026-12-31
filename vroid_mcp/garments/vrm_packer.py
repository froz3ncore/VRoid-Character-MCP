"""Pack skinned MToon surfaces onto an existing VRM 1.0 template skeleton.

Reuses the template's node hierarchy and skin inverseBindMatrices so the packed
garment stays aligned with the reference rig without rest-pose drift. Writes a
self-contained MToon 1.0 + KHR_materials_unlit VRM 1.0 file and verifies it via
``validate_vrm``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from functools import cache
import json
import math
import os
from pathlib import Path
import struct
from typing import Any
import uuid

import numpy as np

from ..vrm_export import validate_vrm
from .analyzer import _node_local_matrix, analyze_skeleton_diff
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


def _write_vrm(doc: Mapping[str, Any], data: bytes | bytearray, out_path: Path) -> dict[str, Any]:
    if out_path.suffix.lower() != ".vrm":
        raise ValueError("Expected a .vrm output path")
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    body = _chunk(b"JSON", raw, b" ") + _chunk(b"BIN\x00", bytes(data), b"\x00")
    payload = struct.pack("<4sII", b"glTF", 2, len(body) + 12) + body
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(payload)
        validation = validate_vrm(tmp_path, vrm_version=1)
        if os.name == "nt":
            os.rename(tmp_path, out_path)
        else:
            os.link(tmp_path, out_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return validation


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
    if not np.isfinite(row_sums).all() or float(row_sums.min()) <= 1e-8:
        raise ValueError("Every vertex must have positive finite bone weight sum")
    weights_norm = (weights / row_sums).astype("<f4")

    return (
        pos.astype("<f4"),
        nrm.astype("<f4"),
        uv.astype("<f4"),
        joints.astype("<u2"),
        weights_norm,
        faces,
    )


def _append_bones(nodes, skin, ibm, extra_bones) -> np.ndarray:
    names = [node.get("name") for node in nodes]
    counts = Counter(names)
    joints = skin["joints"]
    if len(joints) + len(extra_bones) > 65536:
        raise ValueError("Skin bone count exceeds uint16 JOINTS_0 range")
    slot_by_name = {names[node]: slot for slot, node in enumerate(joints) if counts[names[node]] == 1}
    extras = {}
    for slot, bone in enumerate(extra_bones, start=len(joints)):
        name = bone["name"]
        if not isinstance(name, str) or not name.strip() or name in counts or name in extras:
            raise ValueError(f"Extra bone name is empty or already used: {name!r}")
        extras[name] = (slot, bone)

    parents = {child: parent for parent, node in enumerate(nodes) for child in node.get("children", [])}
    visiting_nodes: set[int] = set()

    @cache
    def world(node_index):
        if node_index in visiting_nodes:
            raise ValueError("Cycle in template node hierarchy")
        local = _node_local_matrix(nodes[node_index])
        if node_index not in parents:
            return local
        visiting_nodes.add(node_index)
        matrix = world(parents[node_index]) @ local
        visiting_nodes.remove(node_index)
        return matrix

    count = len(joints) + len(extras)
    bind = np.tile(np.eye(4), (count, 1, 1))
    if ibm is not None:
        bind[:len(joints)] = ibm.reshape(-1, 4, 4).transpose(0, 2, 1)
    base_node_count = len(nodes)
    extra_start = len(joints)
    nodes.extend({"name": name} for name in extras)

    def resolve(name, visiting):
        if name in slot_by_name:
            slot = slot_by_name[name]
            if slot < extra_start:
                node = joints[slot]
                return slot, node, world(node)
            node = base_node_count + slot - extra_start
            return slot, node, extra_world[name]
        if name in visiting:
            raise ValueError(f"Cycle in extra bone hierarchy at {name!r}")
        if name not in extras:
            raise ValueError(f"Unknown or ambiguous parent joint: {name!r}")
        slot, bone = extras[name]
        parent_slot, parent_node, parent_world = resolve(bone["parent"], visiting | {name})
        origin = np.asarray(bone["global_origin"], dtype=np.float64)
        if origin.shape != (3,) or not np.isfinite(origin).all():
            raise ValueError(f"Extra bone {name!r} requires a finite world-space origin")
        try:
            offset = np.linalg.solve(parent_world[:3, :3], origin - parent_world[:3, 3])
        except np.linalg.LinAlgError as exc:
            raise ValueError(f"Singular parent transform for extra bone {name!r}") from exc
        if not np.isfinite(offset).all():
            raise ValueError(f"Invalid parent transform for extra bone {name!r}")
        node = base_node_count + slot - extra_start
        nodes[node]["translation"] = offset.tolist()
        nodes[parent_node].setdefault("children", []).append(node)
        extra_world[name] = parent_world.copy()
        extra_world[name][:3, 3] = origin
        # Inherit the parent's bind basis. Inverse translation precedes its existing IBM.
        inverse_local = np.eye(4)
        inverse_local[:3, 3] = -offset
        bind[slot] = inverse_local @ bind[parent_slot]
        slot_by_name[name] = slot
        return slot, node, extra_world[name]

    extra_world: dict[str, np.ndarray] = {}
    for name in extras:
        resolve(name, frozenset())
    joints.extend(range(base_node_count, len(nodes)))
    packed = bind.transpose(0, 2, 1).reshape(count, 16).astype("<f4")
    if not np.isfinite(packed).all():
        raise ValueError("Extended skin has non-finite inverse bind matrices")
    return packed


def _morph_names(surfaces) -> list[str]:
    names: dict[str, None] = {}
    for surface in surfaces:
        targets = surface.get("morph_targets", {})
        if not isinstance(targets, Mapping):
            raise ValueError("morph_targets must map names to position deltas")
        for name in targets:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Morph target names must be non-empty strings")
            names[name] = None
    return list(names)


def _surface_material(surface, add_texture) -> dict[str, Any]:
    def factor(name, default, low, high):
        return _validate_scalar(surface.get(name, default), name, min_value=low, max_value=high)

    alpha = surface.get("alpha_mode", "OPAQUE")
    if alpha not in ("OPAQUE", "MASK", "BLEND"):
        raise ValueError("alpha_mode must be OPAQUE, MASK, or BLEND")
    base = add_texture(surface["base_png"], "base")
    no_outline = surface.get("disable_outline", False)
    outline_width = factor("outline_width", 0.00075, 0.0, 0.1)
    shift_scale = factor("shading_shift_scale", 0.30, 0.0, 2.0)
    normal_scale = factor("normal_scale", 0.75, 0.0, 4.0)
    mtoon = {
        "specVersion": "1.0",
        "shadeColorFactor": _validate_rgb(surface.get("shade_color", (0.60, 0.63, 0.72)), "shade_color"),
        "shadeMultiplyTexture": {"index": base},
        "shadingShiftFactor": factor("shading_shift", -0.24, -1.0, 1.0),
        "shadingToonyFactor": factor("shading_toony", 0.78, 0.0, 1.0),
        "giEqualizationFactor": factor("gi_eq", 0.56, 0.0, 1.0),
        "outlineWidthMode": "none" if no_outline else "worldCoordinates",
        "outlineWidthFactor": 0.0 if no_outline else outline_width,
        "outlineColorFactor": _validate_rgb(surface.get("outline_color", (0.055, 0.052, 0.064)), "outline_color"),
    }
    if surface.get("shift_png") is not None:
        mtoon["shadingShiftTexture"] = {"index": add_texture(surface["shift_png"], "shift"), "scale": shift_scale}
    material = {
        "name": surface.get("material_name", "Tops_00_CLOTH"),
        "doubleSided": bool(surface.get("double_sided", True)),
        "alphaMode": alpha,
        "pbrMetallicRoughness": {
            "baseColorTexture": {"index": base}, "metallicFactor": 0.0, "roughnessFactor": 1.0,
        },
        "extensions": {_UNLIT_EXT: {}, _MTOON_EXT: mtoon},
    }
    if alpha == "MASK":
        material["alphaCutoff"] = factor("alpha_cutoff", 0.5, 0.0, 1.0)
    if surface.get("nrm_png") is not None:
        material["normalTexture"] = {"index": add_texture(surface["nrm_png"], "normal"), "scale": normal_scale}
    return material


def _append_collider_groups(extension, nodes, specifications) -> None:
    colliders = extension.setdefault("colliders", [])
    groups = extension.setdefault("colliderGroups", [])
    names = {group.get("name") for group in groups}
    node_names = [node.get("name") for node in nodes]
    counts = Counter(node_names)
    lookup = {name: index for index, name in enumerate(node_names) if counts[name] == 1}
    for specification in specifications:
        name = specification["name"]
        if not isinstance(name, str) or not name.strip() or name in names or not specification["colliders"]:
            raise ValueError("Collider groups require a unique name and at least one collider")
        names.add(name)
        indices = []
        for collider in specification["colliders"]:
            node = lookup.get(collider["bone"])
            shape = collider["shape"]
            if node is None or set(shape) not in ({"sphere"}, {"capsule"}):
                raise ValueError("Colliders require a unique bone and one sphere or capsule shape")
            kind, dimensions = next(iter(shape.items()))
            radius = _validate_scalar(dimensions["radius"], "collider radius", min_value=0)
            clean_shape = {"radius": radius}
            for key in ("offset", "tail") if kind == "capsule" else ("offset",):
                vector = np.asarray(dimensions[key], dtype=float)
                if vector.shape != (3,) or not np.isfinite(vector).all():
                    raise ValueError(f"Collider {key} must be a finite 3D vector")
                clean_shape[key] = vector.tolist()
            indices.append(len(colliders))
            colliders.append({"node": node, "shape": {kind: clean_shape}})
        groups.append({"name": name, "colliders": indices})


def _append_spring_chains(extension, nodes, new_node_count, chains) -> None:
    extension.setdefault("specVersion", "1.0")
    springs = extension.setdefault("springs", [])
    extra_start = len(nodes) - new_node_count
    extra_nodes = {node["name"]: idx for idx, node in enumerate(nodes[extra_start:], start=extra_start)}
    used_nodes = set()
    spring_names = {spring.get("name") for spring in springs}
    groups_in_file = extension.get("colliderGroups", [])
    group_names = [group.get("name") for group in groups_in_file]
    group_counts = Counter(group_names)
    groups_by_name = {name: index for index, name in enumerate(group_names) if group_counts[name] == 1}
    for chain in chains:
        name = chain["name"]
        if not isinstance(name, str) or not name.strip() or name in spring_names:
            raise ValueError(f"Spring chain name is empty or already used: {name!r}")
        spring_names.add(name)
        joints = []
        for spec in chain["joints"]:
            node = extra_nodes.get(spec["bone"])
            if node is None or node in used_nodes:
                raise ValueError(f"Spring joint must be an unused extra bone: {spec['bone']!r}")
            if joints and node not in nodes[joints[-1]["node"]].get("children", []):
                raise ValueError(f"Spring {name!r} must follow contiguous parent-child joints")
            used_nodes.add(node)
            joint = {"node": node}
            for key in ("hitRadius", "stiffness", "gravityPower", "dragForce"):
                if key in spec:
                    joint[key] = _validate_scalar(spec[key], key, min_value=0.0,
                                                  max_value=1.0 if key == "dragForce" else None)
            if "gravityDir" in spec:
                vector = np.asarray(spec["gravityDir"], dtype=float)
                if vector.shape != (3,) or not np.isclose(np.linalg.norm(vector), 1.0):
                    raise ValueError("gravityDir must be a finite unit vector")
                joint["gravityDir"] = vector.tolist()
            joints.append(joint)
        if len(joints) < 2:
            raise ValueError(f"Spring {name!r} requires at least two joints")
        groups = [groups_by_name.get(group) if isinstance(group, str) else group
                  for group in chain.get("collider_groups", [])]
        if any(type(group) is not int or not 0 <= group < len(groups_in_file) for group in groups):
            raise ValueError(f"Spring {name!r} refers to a missing or ambiguous collider group")
        springs.append({"name": name, "joints": joints, **({"colliderGroups": groups} if groups else {})})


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
    extra_bones: Sequence[Mapping[str, Any]] = (),
    morph_targets: Mapping[str, np.ndarray] | None = None,
    alpha_mode: str = "OPAQUE",
    alpha_cutoff: float = 0.5,
) -> dict[str, Any]:
    """Pack one MToon 1.0 surface onto a template VRM 1.0 skeleton."""
    result = pack_multi_prim_vrm(
        template_vrm, [{
            "mesh_data": mesh_data, "base_png": base_png, "shift_png": shift_png,
            "nrm_png": nrm_png, "material_name": material_name, "shade_color": shade_color,
            "shading_shift": shading_shift, "shading_shift_scale": shading_shift_scale,
            "shading_toony": shading_toony, "gi_eq": gi_eq, "normal_scale": normal_scale,
            "outline_width": outline_width, "outline_color": outline_color,
            "disable_outline": disable_outline, "double_sided": double_sided,
            "morph_targets": {} if morph_targets is None else morph_targets,
            "alpha_mode": alpha_mode, "alpha_cutoff": alpha_cutoff,
        }], out_vrm, mesh_name=mesh_name, target_mesh_name=target_mesh_name, extra_bones=extra_bones,
        meta_name=meta_name, meta_version=meta_version, meta_authors=meta_authors,
    )
    surface = result.pop("surfaces")[0]
    return {**result, **surface}


def pack_multi_prim_vrm(
    template_vrm: str | Path,
    surfaces: Sequence[Mapping[str, Any]],
    out_vrm: str | Path,
    *,
    mesh_name: str = "Garment",
    target_mesh_name: str | None = None,
    extra_bones: Sequence[Mapping[str, Any]] = (),
    spring_chains: Sequence[Mapping[str, Any]] = (),
    collider_groups: Sequence[Mapping[str, Any]] = (),
    meta_name: str = "PackedGarment",
    meta_version: str = "1.0",
    meta_authors: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Pack surfaces sharing a skin and morph names. See docs/garments.md for the input format."""
    out_path = Path(out_vrm)
    if out_path.suffix.lower() != ".vrm":
        raise ValueError("Expected a .vrm output path")
    if out_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing VRM: {out_path}")

    if not surfaces:
        raise ValueError("At least one surface is required")

    template = read_glb(template_vrm)
    src = template.gltf
    src_ext = src.get("extensions", {})
    if "VRMC_vrm" not in src_ext:
        raise ValueError("Template must be a VRM 1.0 file with VRMC_vrm")

    target_node_idx = _select_target_node(src, target_mesh_name)
    src_skin_idx = int(src["nodes"][target_node_idx]["skin"])
    skin = deepcopy(src["skins"][src_skin_idx])
    nodes = deepcopy(src["nodes"])
    bone_count = len(skin.get("joints", []))
    if bone_count == 0:
        raise ValueError("Template skin has no joints")
    ibm = None
    if "inverseBindMatrices" in skin:
        ibm = template.read_accessor(
            int(skin["inverseBindMatrices"]), location=f"skins[{src_skin_idx}].inverseBindMatrices",
        )
        if ibm.shape != (bone_count, 16) or not np.isfinite(ibm).all():
            raise ValueError("Template inverseBindMatrices must be finite with shape (joints, 16)")
    if extra_bones:
        ibm = _append_bones(nodes, skin, ibm, extra_bones)

    data = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []

    def add_view(blob: bytes, target: int | None = None) -> int:
        data.extend(bytes(-len(data) % 4))
        view = {"buffer": 0, "byteOffset": len(data), "byteLength": len(blob)}
        if target is not None:
            view["target"] = target
        data.extend(blob)
        buffer_views.append(view)
        return len(buffer_views) - 1

    def add_accessor(array, component, kind, *, target=None, bounds=False) -> int:
        spec = {
            "bufferView": add_view(array.tobytes(), target), "componentType": component,
            "count": len(array), "type": kind,
        }
        if bounds:
            spec.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        accessors.append(spec)
        return len(accessors) - 1

    def add_texture(path, label) -> int:
        images.append({"mimeType": "image/png", "bufferView": add_view(_read_png_bytes(path, label))})
        textures.append({"sampler": 0, "source": len(images) - 1})
        return len(textures) - 1

    if ibm is not None:
        skin["inverseBindMatrices"] = add_accessor(ibm.astype("<f4"), 5126, "MAT4")

    target_names = _morph_names(surfaces)
    mesh: dict[str, Any] = {"name": mesh_name, "primitives": []}
    if target_names:
        mesh.update(weights=[0.0] * len(target_names), extras={"targetNames": target_names})

    materials = []
    surface_reports = []
    for index, surface in enumerate(surfaces):
        pos, nrm, uv, joints, weights, faces = _validate_mesh_arrays(surface["mesh_data"], len(skin["joints"]))
        use_u32 = len(pos) > 65534
        index_component = 5125 if use_u32 else 5123
        primitive = {
            "mode": 4,
            "attributes": {
                "POSITION": add_accessor(pos, 5126, "VEC3", target=34962, bounds=True),
                "NORMAL": add_accessor(nrm, 5126, "VEC3", target=34962, bounds=True),
                "TEXCOORD_0": add_accessor(uv, 5126, "VEC2", target=34962),
                "JOINTS_0": add_accessor(joints, 5123, "VEC4", target=34962),
                "WEIGHTS_0": add_accessor(weights, 5126, "VEC4", target=34962),
            },
            "indices": add_accessor(faces.ravel().astype("<u4" if use_u32 else "<u2"),
                                    index_component, "SCALAR", target=34963),
            "material": index,
        }
        if target_names:
            deltas = surface.get("morph_targets", {})
            targets = []
            zero_accessor = None
            for name in target_names:
                if name in deltas:
                    delta = np.asarray(deltas[name], dtype="<f4")
                    if delta.shape != pos.shape or not np.isfinite(delta).all():
                        raise ValueError(f"Morph {name!r} must have finite position deltas matching surface {index}")
                    accessor = add_accessor(delta, 5126, "VEC3", target=34962, bounds=True)
                else:
                    if zero_accessor is None:
                        zero_accessor = add_accessor(np.zeros_like(pos), 5126, "VEC3", target=34962, bounds=True)
                    accessor = zero_accessor
                targets.append({"POSITION": accessor})
            primitive["targets"] = targets
        mesh["primitives"].append(primitive)

        material = _surface_material(surface, add_texture)
        materials.append(material)
        surface_reports.append({
            "vertex_count": len(pos),
            "triangle_count": len(faces),
            "index_component_type": index_component,
            "material_name": material["name"],
            "outline_mode": material["extensions"][_MTOON_EXT]["outlineWidthMode"],
            "has_shift_texture": surface.get("shift_png") is not None,
            "has_normal_texture": surface.get("nrm_png") is not None,
        })

    for idx, node in enumerate(nodes):
        node.pop("mesh", None)
        node.pop("skin", None)
        node.pop("weights", None)
        if idx == target_node_idx:
            node.update(mesh=0, skin=0)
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
    if spring_chains or collider_groups:
        spring = extensions.setdefault("VRMC_springBone", {"specVersion": "1.0"})
        if collider_groups:
            _append_collider_groups(spring, nodes, collider_groups)
        _append_spring_chains(spring, nodes, len(extra_bones), spring_chains)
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
        "meshes": [mesh],
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
        "images": images,
        "textures": textures,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(data)}],
        "extensionsUsed": sorted(extensions_used),
        "extensions": extensions,
    }

    validation = _write_vrm(doc, data, out_path)

    return {
        "path": str(out_path),
        "sha256": validation["sha256"],
        "bytes": validation["bytes"],
        "vertex_count": sum(surface["vertex_count"] for surface in surface_reports),
        "triangle_count": sum(surface["triangle_count"] for surface in surface_reports),
        "bone_count": len(skin["joints"]),
        "mesh_name": mesh_name,
        "surfaces": surface_reports,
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
