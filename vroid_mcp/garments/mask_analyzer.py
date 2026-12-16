"""皮肤表面差异分析与 三角面遮罩 生成工具。

先验证体型与 UV 拓扑一致，再逐三角面及贴图 alpha 复核差异；
遇到拓扑不匹配或几何/UV 多义匹配时标记待校对并阻断自动套用旧面号。
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from .extractor import classify_material_semantic
from .glb_reader import GlbData, GlbFormatError, read_glb


def _extract_image_bytes(glb: GlbData, mat_idx: int | None) -> tuple[bytes | None, dict[str, Any]]:
    materials = glb.gltf.get("materials", [])
    textures = glb.gltf.get("textures", [])
    images = glb.gltf.get("images", [])
    if mat_idx is None or not (0 <= mat_idx < len(materials)):
        return None, {}
    mat = materials[mat_idx]
    tex_info = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture", {})
    if "index" not in tex_info:
        return None, {"material_name": mat.get("name", "")}
    t_idx = int(tex_info["index"])
    if not (0 <= t_idx < len(textures)):
        return None, {"material_name": mat.get("name", "")}
    img_idx = textures[t_idx].get("source")
    if not isinstance(img_idx, int) or not (0 <= img_idx < len(images)):
        return None, {"material_name": mat.get("name", "")}
    img = images[img_idx]
    if "bufferView" not in img:
        return None, {"material_name": mat.get("name", "")}
    raw = glb.buffer_view_bytes(img, location=f"images[{img_idx}]")
    return raw, {"material_name": mat.get("name", ""), "image_index": img_idx}


def locate_body_skin_surface(glb: GlbData) -> dict[str, Any]:
    """按材质语义定位 Body_00_SKIN 表面并提取位置、UV 与贴图。"""
    nodes = glb.gltf.get("nodes", [])
    meshes = glb.gltf.get("meshes", [])
    materials = glb.gltf.get("materials", [])

    candidates: list[tuple[int, str, int, dict[str, Any], str]] = []
    for n_idx, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        m_idx = int(node["mesh"])
        node_name = str(node.get("name", f"Node_{n_idx}"))
        mesh_obj = meshes[m_idx]
        for s_idx, prim in enumerate(mesh_obj.get("primitives", [])):
            mat_idx = prim.get("material")
            mat_name = (
                str(materials[int(mat_idx)].get("name", ""))
                if mat_idx is not None and 0 <= int(mat_idx) < len(materials)
                else ""
            )
            sem, _ = classify_material_semantic(mat_name, node_name, s_idx)
            if sem == "body_skin":
                candidates.append((n_idx, node_name, s_idx, prim, mat_name))

    if len(candidates) != 1:
        raise GlbFormatError(
            f"期望恰好 1 个 body_skin 表面，实际找到 {len(candidates)} 个",
            source=str(glb.path),
            location="body_skin",
        )

    n_idx, node_name, s_idx, prim, mat_name = candidates[0]
    loc = f"nodes[{n_idx}]({node_name}).surfaces[{s_idx}]"
    attrs = prim.get("attributes", {})
    if "POSITION" not in attrs or "TEXCOORD_0" not in attrs:
        raise GlbFormatError(
            "body_skin 表面缺少 POSITION 或 TEXCOORD_0",
            source=str(glb.path),
            location=loc,
        )

    pos_all = glb.read_accessor(attrs["POSITION"], location=loc + ".POSITION")
    uv_all = glb.read_accessor(attrs["TEXCOORD_0"], location=loc + ".TEXCOORD_0")
    if "indices" in prim:
        idx_arr = glb.read_accessor(prim["indices"], location=loc + ".indices").reshape(-1)
    else:
        idx_arr = np.arange(len(pos_all), dtype=np.int32)
    if len(idx_arr) % 3 != 0:
        raise GlbFormatError("body_skin 索引数不是 3 的倍数", source=str(glb.path), location=loc)

    tri_pos = pos_all[idx_arr].reshape(-1, 3, 3)
    tri_uv = uv_all[idx_arr].reshape(-1, 3, 2)
    mat_idx = prim.get("material")
    img_bytes, img_meta = _extract_image_bytes(glb, int(mat_idx) if mat_idx is not None else None)
    rgba: np.ndarray | None = None
    if img_bytes is not None:
        from PIL import Image
        with Image.open(io.BytesIO(img_bytes)) as img:
            if img.width * img.height > 4096 * 4096:
                raise GlbFormatError("Skin texture exceeds 16 megapixels")
            rgba = np.array(img.convert("RGBA"))

    return {
        "node_name": node_name,
        "surface_index": s_idx,
        "material_name": mat_name,
        "triangle_count": int(len(tri_pos)),
        "tri_pos": tri_pos,
        "tri_uv": tri_uv,
        "rgba": rgba,
        "image_meta": img_meta,
    }


def _canonical_tri_keys(tri_pos: np.ndarray, tri_uv: np.ndarray, quant: int = 100000) -> list[tuple]:
    packed = np.concatenate(
        [
            np.round(tri_pos.astype(np.float64) * quant).astype(np.int64),
            np.round(tri_uv.astype(np.float64) * quant).astype(np.int64),
        ],
        axis=2,
    )
    keys: list[tuple] = []
    for tri in packed:
        verts = sorted(tuple(int(v) for v in row) for row in tri)
        keys.append(tuple(verts))
    return keys


def _canonical_uv_keys(tri_uv: np.ndarray, quant: int = 100000) -> list[tuple]:
    """按三角面三个顶点的 UV 坐标生成拓扑匹配键，容忍整身高度平移与鞋靴内收形变。"""
    keys: list[tuple] = []
    uv_q = np.round(tri_uv.astype(np.float64) * quant).astype(np.int64)
    for idx in range(len(tri_uv)):
        verts = [(int(uv_q[idx, k, 0]), int(uv_q[idx, k, 1])) for k in range(3)]
        verts.sort()
        keys.append(tuple(verts))
    return keys


def compute_topology_id(profile_id: str, tri_keys: list[tuple]) -> tuple[str, str]:
    # 面号必须绑定原始顺序。
    h = hashlib.sha256(json.dumps(tri_keys, separators=(",", ":")).encode("utf-8")).hexdigest()
    topo_sig = f"sha256:{h}"
    topo_id = f"{profile_id}_v{len(tri_keys)}_{h[:12]}"
    return topo_id, topo_sig


def analyze_skin_mask(
    base_vrm: str | Path,
    variant_vrm: str | Path,
    *,
    profile_id: str = "base_profile",
    quant: int = 100000,
    alpha_threshold: int = 127,
    match_by_uv_when_shifted: bool = False,
    include_shrunk_triangles: bool = False,
    shrunk_threshold: float = 0.002,
    allow_foot_cage_remesh: bool = False,
    foot_cage_max_y: float = 0.16,
) -> dict[str, Any]:
    """复核基线与变体的身体皮肤表面差异，生成严格校验后的 triangle mask 与诊断报告。"""
    base_glb = read_glb(base_vrm)
    var_glb = read_glb(variant_vrm)

    base_skin = locate_body_skin_surface(base_glb)
    var_skin = locate_body_skin_surface(var_glb)

    base_pos_keys = _canonical_tri_keys(base_skin["tri_pos"], base_skin["tri_uv"], quant=quant)
    topology_id, topology_sig = compute_topology_id(profile_id, base_pos_keys)

    hips_y_delta = float(var_skin["tri_pos"][:, :, 1].max() - base_skin["tri_pos"][:, :, 1].max())
    use_uv_match = bool(match_by_uv_when_shifted)

    if use_uv_match:
        base_keys = _canonical_uv_keys(base_skin["tri_uv"], quant=quant)
        var_keys = _canonical_uv_keys(var_skin["tri_uv"], quant=quant)
    else:
        base_keys = base_pos_keys
        var_keys = _canonical_tri_keys(var_skin["tri_pos"], var_skin["tri_uv"], quant=quant)

    base_counts = Counter(base_keys)
    var_counts = Counter(var_keys)

    ambiguous_base_keys = sum(1 for c in base_counts.values() if c > 1)
    extra_keys_map = var_counts - base_counts
    extra_in_variant_keys = sum(extra_keys_map.values())
    missing_counts = base_counts - var_counts

    # 定位被删除面在基础底身中的 0 基索引
    key_to_indices: dict[tuple, list[int]] = defaultdict(list)
    for idx, k in enumerate(base_keys):
        key_to_indices[k].append(idx)

    hidden_set: set[int] = set()
    ambiguous_missing_keys = 0
    for k, rem_cnt in missing_counts.items():
        idxs = key_to_indices[k]
        if len(idxs) != rem_cnt:
            # 同一几何+UV 出现多义重复且只删了部分，阻断自动套用旧面号
            ambiguous_missing_keys += 1
        else:
            hidden_set.update(idxs)

    shift_vec = np.array([0.0, hips_y_delta, 0.0], dtype=np.float64)
    base_centroids = base_skin["tri_pos"].astype(np.float64).mean(axis=1)
    var_centroids = var_skin["tri_pos"].astype(np.float64).mean(axis=1) - shift_vec

    upper_body_max_diff = 0.0
    upper_matches = 0
    if use_uv_match:
        for v_idx, k in enumerate(var_keys):
            idxs = key_to_indices.get(k, [])
            if len(idxs) == 1:
                b_idx = idxs[0]
                if base_centroids[b_idx, 1] > 0.22:
                    upper_matches += 1
                    d = float(np.linalg.norm(var_centroids[v_idx] - base_centroids[b_idx]))
                    if d > upper_body_max_diff:
                        upper_body_max_diff = d

    foot_cage_remesh_accepted = False
    if extra_in_variant_keys > 0 and allow_foot_cage_remesh and upper_body_max_diff <= 0.002:
        extra_max_y = -1.0
        for v_idx, k in enumerate(var_keys):
            if k not in base_counts:
                tri_y_max = float((var_skin["tri_pos"][v_idx, :, 1] - hips_y_delta).max())
                extra_max_y = max(extra_max_y, tri_y_max)
        if extra_max_y <= foot_cage_max_y:
            foot_cage_remesh_accepted = True

    shrunk_indices_count = 0
    if include_shrunk_triangles and upper_body_max_diff <= 0.002 and (extra_in_variant_keys == 0 or foot_cage_remesh_accepted):
        for v_idx, k in enumerate(var_keys):
            idxs = key_to_indices.get(k, [])
            if len(idxs) == 1:
                b_idx = idxs[0]
                if float(np.linalg.norm(var_centroids[v_idx] - base_centroids[b_idx])) > shrunk_threshold:
                    if b_idx not in hidden_set:
                        shrunk_indices_count += 1
                    hidden_set.add(b_idx)

    hidden_indices = sorted(hidden_set)

    # 贴图 alpha / RGB 比较
    base_rgba = base_skin["rgba"]
    var_rgba = var_skin["rgba"]
    tex_report: dict[str, Any] = {
        "has_both_textures": base_rgba is not None and var_rgba is not None,
        "shape_match": False,
        "alpha_changed_pixels": 0,
        "alpha_hidden_pixels": 0,
        "alpha_revealed_pixels": 0,
        "visible_rgb_diff_pixels": 0,
    }
    if base_rgba is not None and var_rgba is not None:
        tex_report["base_shape"] = list(base_rgba.shape)
        tex_report["variant_shape"] = list(var_rgba.shape)
        if base_rgba.shape == var_rgba.shape:
            tex_report["shape_match"] = True
            ba = base_rgba[:, :, 3]
            va = var_rgba[:, :, 3]
            tex_report["alpha_changed_pixels"] = int(np.count_nonzero(ba != va))
            tex_report["alpha_hidden_pixels"] = int(
                np.count_nonzero((ba > alpha_threshold) & (va <= alpha_threshold))
            )
            tex_report["alpha_revealed_pixels"] = int(
                np.count_nonzero((ba <= alpha_threshold) & (va > alpha_threshold))
            )
            both_vis = (ba > alpha_threshold) & (va > alpha_threshold)
            rgb_diff = (base_rgba[:, :, :3] != var_rgba[:, :, :3]).any(axis=2)
            tex_report["visible_rgb_diff_pixels"] = int(np.count_nonzero(both_vis & rgb_diff))

    # 空间范围诊断（若存在删除面）
    missing_bbox: dict[str, list[float]] | None = None
    if hidden_indices:
        pts = base_skin["tri_pos"][hidden_indices].reshape(-1, 3)
        missing_bbox = {
            "min": [round(float(v), 5) for v in pts.min(axis=0)],
            "max": [round(float(v), 5) for v in pts.max(axis=0)],
        }

    # 判定阻塞问题
    issues: list[dict[str, Any]] = []
    if use_uv_match and not upper_matches:
        issues.append(dict(code="NO_UPPER_BODY_MATCH", severity="error",
                           message="无法从上半身确认足部对齐基线。"))
    if use_uv_match and upper_body_max_diff > 0.002:
        issues.append({
            "code": "TOPOLOGY_MISMATCH",
            "severity": "error",
            "message": f"上半身骨架与底身顶点偏移过大 ({upper_body_max_diff:.4f}m > 0.002m)，不属于同一底身。",
        })
    if extra_in_variant_keys > 0 and not foot_cage_remesh_accepted:
        issues.append({
            "code": "TOPOLOGY_MISMATCH",
            "severity": "error",
            "message": f"变体皮肤存在 {extra_in_variant_keys} 个不属于基础底身的三角面，阻断自动遮罩映射。",
        })
    elif foot_cage_remesh_accepted:
        issues.append({
            "code": "FOOT_CAGE_REMESH_NORMALIZED",
            "severity": "info",
            "message": f"已识别鞋靴脚踝区 {extra_in_variant_keys} 个重网格三角面并映射为脚部遮罩。",
        })
    if ambiguous_missing_keys > 0 or ambiguous_base_keys > 0:
        issues.append({
            "code": "AMBIGUOUS_MATCH",
            "severity": "error" if ambiguous_missing_keys > 0 else "warning",
            "ambiguous_base_keys": ambiguous_base_keys,
            "ambiguous_missing_keys": ambiguous_missing_keys,
            "message": "存在重复几何+UV 三角面导致的多义匹配，需人工校对后方可使用。",
        })
    if tex_report["has_both_textures"] and not tex_report["shape_match"]:
        issues.append({
            "code": "TEXTURE_RESOLUTION_MISMATCH",
            "severity": "warning",
            "message": "基线与变体皮肤贴图尺寸不一致。",
        })

    blocked = any(i["severity"] == "error" for i in issues)
    tri_set_hash = hashlib.sha256(
        json.dumps(hidden_indices, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]

    mask_payload: dict[str, Any] | None = None
    if not blocked:
        mask_payload = {
            "schema_version": 1,
            "topology_id": topology_id,
            "base_triangle_count": base_skin["triangle_count"],
            "hidden_triangles": hidden_indices,
            "triangle_set_hash": f"sha256:{tri_set_hash}",
            "region_tags": [],
        }

    return {
        "schema_version": 1,
        "base_vrm": str(base_vrm),
        "variant_vrm": str(variant_vrm),
        "profile_id": profile_id,
        "topology_id": topology_id,
        "topology_signature": topology_sig,
        "base_triangle_count": base_skin["triangle_count"],
        "variant_triangle_count": var_skin["triangle_count"],
        "base_minus_variant_tris": int(sum(missing_counts.values())),
        "variant_minus_base_tris": int(extra_in_variant_keys),
        "shrunk_triangle_count": shrunk_indices_count,
        "hips_y_delta": round(hips_y_delta, 6),
        "hidden_triangle_count": len(hidden_indices),
        "missing_bbox": missing_bbox,
        "texture_diff": tex_report,
        "occlusion_mode_summary": {
            "uses_deleted_triangles": bool(missing_counts) and not blocked,
            "uses_alpha_transparency": (tex_report["alpha_hidden_pixels"] > 0 if tex_report["shape_match"] else None),
            "note": "删除的三角面不可靠修改贴图 alpha 恢复，必须保留完整标准底身并按面索引遮罩。",
        },
        "issues": issues,
        "blocked": blocked,
        "mask": mask_payload,
    }
