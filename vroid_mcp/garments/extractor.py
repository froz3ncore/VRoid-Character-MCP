"""VRM 1.0 表面提取与材质语义分组工具。

按节点、网格、材质语义与人工显式映射对表面分组，保留索引、位置、法线、UV、权重、
蒙皮骨与材质关联，并对缺失语义、材质合并与烘焙到皮肤等异常输出可定位诊断。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

from .glb_reader import GlbData, GlbFormatError, read_glb, sha256_prefix


# 按 VRoid 材质命名约定从高特异度到低特异度匹配语义槽位
_SEMANTIC_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("body_skin", re.compile(r"(?:^|_)Body_\d+_SKIN(?=_|\b)", re.IGNORECASE)),
    ("face_skin", re.compile(r"(?:^|_)Face_\d+_SKIN(?=_|\b)", re.IGNORECASE)),
    ("face_eye", re.compile(r"(?:^|_)(?:EyeIris|EyeHighlight|EyeWhite|EYE)(?=_|\b)")),
    ("face_detail", re.compile(r"(?:^|_)(?:FaceBrow|FaceEyelash|FaceEyeline|FaceMouth)(?=_|\b)|_FACE(?=_|\b)")),
    ("hair_back", re.compile(r"(?:^|_)HairBack_\d+_HAIR(?=_|\b)", re.IGNORECASE)),
    ("hair", re.compile(r"^(?!.*HairBack).*_HAIR(?=_|\b)", re.IGNORECASE)),
    ("tops", re.compile(r"(?:^|_)Tops_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
    ("bottoms", re.compile(r"(?:^|_)Bottoms_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
    ("onepiece", re.compile(r"(?:^|_)(?:Onepiece|Dress)_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
    ("shoes", re.compile(r"(?:^|_)Shoes_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
    ("inner", re.compile(r"(?:^|_)(?:InnerTop|InnerBottom|Socks|Underwear)_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
    ("accessory", re.compile(r"(?:^|_)(?:Accessory(?:_[A-Za-z0-9]+)?|Necktie|Ribbon|Glasses|Headwear)_\d+_(?:CLOTH|SKIN)(?=_|\b)", re.IGNORECASE)),
]

_CLOTH_SEMANTICS = {"tops", "bottoms", "onepiece", "shoes", "inner", "accessory"}

_SUB_SEMANTIC_RULES: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    "inner": [
        ("hosiery", re.compile(r"(?:^|[_ -])(?:socks?|tights|stockings?|pantyhose|hosiery|kneesocks?)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("inner_top", re.compile(r"(?:^|[_ -])innertop(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("inner_bottom", re.compile(r"(?:^|[_ -])innerbottom(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("underwear", re.compile(r"(?:^|[_ -])underwear(?=[_ -]|\d|\b)", re.IGNORECASE)),
    ],
    "accessory": [
        ("bag", re.compile(r"(?:^|[_ -])(?:bag|backpack|satchel|purse|pouch)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("scarf", re.compile(r"(?:^|[_ -])(?:scarf|muffler|shawl)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("earclip", re.compile(r"(?:^|[_ -])(?:earclip|earcuff|earring)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("headset", re.compile(r"(?:^|[_ -])(?:headset|headphone|headphones)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("necktie", re.compile(r"(?:^|[_ -])(?:necktie|bowtie|tie)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("ribbon", re.compile(r"(?:^|[_ -])(?:ribbon|bow)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("glasses", re.compile(r"(?:^|[_ -])(?:glasses|eyewear)(?=[_ -]|\d|\b)", re.IGNORECASE)),
        ("headwear", re.compile(r"(?:^|[_ -])(?:headwear|hat|cap|beret|hairband|headband)(?=[_ -]|\d|\b)", re.IGNORECASE)),
    ],
    "shoes": [
        ("shoe_with_sock", re.compile(r"(?:socks?|boot[_ -]?sock)", re.IGNORECASE)),
    ],
}


def classify_sub_semantic(material_name: str, semantic: str) -> str | None:
    """Return an optional non-breaking sub-category hint for a garment surface."""
    rules = _SUB_SEMANTIC_RULES.get(semantic)
    if not rules:
        return None
    for label, pattern in rules:
        if pattern.search(material_name):
            return label
    return "footwear" if semantic == "shoes" else None


def classify_material_semantic(
    material_name: str,
    node_name: str,
    surface_index: int,
    manual_mapping: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """返回 (semantic, resolution_source)。绝不靠表面序号猜测。"""
    if manual_mapping:
        by_node_surface = manual_mapping.get("by_node_surface", {})
        ns_key = f"{node_name}:{surface_index}"
        if ns_key in by_node_surface:
            return str(by_node_surface[ns_key]), "manual_node_surface"
        by_material = manual_mapping.get("by_material", {})
        clean_name = material_name.replace(" (Instance)", "").strip()
        if material_name in by_material:
            return str(by_material[material_name]), "manual_material"
        if clean_name in by_material:
            return str(by_material[clean_name]), "manual_material"

    for semantic, pattern in _SEMANTIC_RULES:
        if pattern.search(material_name):
            return semantic, "material_semantic"
    return "unknown", "unresolved"


def _matched_semantics_in_name(material_name: str) -> list[str]:
    return [sem for sem, pattern in _SEMANTIC_RULES if pattern.search(material_name)]


def _extract_material_summary(glb: GlbData, mat_idx: int | None) -> dict[str, Any]:
    materials = glb.gltf.get("materials", [])
    if mat_idx is None or not (0 <= mat_idx < len(materials)):
        return {
            "material_index": mat_idx,
            "material_name": "",
            "alpha_mode": "UNKNOWN",
            "double_sided": False,
            "base_color_texture_hash": "",
            "shade_texture_hash": "",
            "mtoon_present": False,
        }
    mat = materials[mat_idx]
    textures = glb.gltf.get("textures", [])

    def tex_hash(tex_info: dict[str, Any] | None) -> str:
        if not isinstance(tex_info, dict) or "index" not in tex_info:
            return ""
        t_idx = tex_info["index"]
        if not (0 <= t_idx < len(textures)):
            return ""
        src = textures[t_idx].get("source")
        if isinstance(src, int):
            return glb.image_sha256_prefix(src)
        return ""

    pbr = mat.get("pbrMetallicRoughness", {})
    ext = mat.get("extensions", {})
    mtoon = ext.get("VRMC_materials_mtoon", {})
    return {
        "material_index": mat_idx,
        "material_name": str(mat.get("name", "")),
        "alpha_mode": str(mat.get("alphaMode", "OPAQUE")),
        "double_sided": bool(mat.get("doubleSided", False)),
        "base_color_texture_hash": tex_hash(pbr.get("baseColorTexture")),
        "shade_texture_hash": tex_hash(mtoon.get("shadeMultiplyTexture")),
        "mtoon_present": bool(mtoon),
    }


def _surface_used_bones(
    glb: GlbData,
    skin_joint_names: list[str],
    prim: dict[str, Any],
    idx_arr: np.ndarray,
    location: str,
) -> tuple[list[str], int, list[int]]:
    attrs = prim.get("attributes", {})
    if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
        return [], 0, []
    joints_0 = glb.read_accessor(attrs["JOINTS_0"], location=location + ".JOINTS_0")[idx_arr]
    weights_0 = glb.read_accessor(attrs["WEIGHTS_0"], location=location + ".WEIGHTS_0")[idx_arr]

    used_indices: set[int] = set()
    nonzero_mask = weights_0 > 0.0
    if np.any(nonzero_mask):
        used_indices.update(int(x) for x in np.unique(joints_0[nonzero_mask]))

    if "JOINTS_1" in attrs and "WEIGHTS_1" in attrs:
        joints_1 = glb.read_accessor(attrs["JOINTS_1"], location=location + ".JOINTS_1")[idx_arr]
        weights_1 = glb.read_accessor(attrs["WEIGHTS_1"], location=location + ".WEIGHTS_1")[idx_arr]
        nz1 = weights_1 > 0.0
        if np.any(nz1):
            used_indices.update(int(x) for x in np.unique(joints_1[nz1]))

    sorted_indices = sorted(used_indices)
    out_of_range = [i for i in sorted_indices if not (0 <= i < len(skin_joint_names))]
    if out_of_range:
        raise GlbFormatError(
            f"顶点引用越界骨骼绑定序号: {out_of_range} (skin_count={len(skin_joint_names)})",
            source=str(glb.path),
            location=location,
        )
    names = [skin_joint_names[i] for i in sorted_indices]
    return names, len(sorted_indices), sorted_indices


def extract_vrm_report(
    vrm_path: str | Path,
    manual_mapping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """只读解析 VRM 1.0 并返回按语义分组的表面、权重关联与异常诊断报告。"""
    glb = read_glb(vrm_path)
    extensions = glb.gltf.get("extensions", {})
    if "VRMC_vrm" not in extensions:
        raise GlbFormatError(
            "缺少 VRMC_vrm 扩展（当前仅支持 VRM 1.0）",
            source=str(glb.path),
            location="extensions",
        )

    nodes = glb.gltf.get("nodes", [])
    meshes = glb.gltf.get("meshes", [])
    skins = glb.gltf.get("skins", [])
    vrm_ext = extensions["VRMC_vrm"]
    meta = vrm_ext.get("meta", {})
    spring_ext = extensions.get("VRMC_springBone", {})

    mesh_nodes_report: list[dict[str, Any]] = []
    semantic_groups: dict[str, list[dict[str, Any]]] = {}
    diagnostics: list[dict[str, Any]] = []

    for node_idx, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        mesh_idx = int(node["mesh"])
        if not (0 <= mesh_idx < len(meshes)):
            raise GlbFormatError(
                f"node[{node_idx}] 引用无效 mesh[{mesh_idx}]",
                source=str(glb.path),
                location=f"nodes[{node_idx}]",
            )
        node_name = str(node.get("name", f"MeshNode_{node_idx}"))
        mesh_obj = meshes[mesh_idx]
        skin_idx = node.get("skin")
        skin_joint_names: list[str] = []
        if skin_idx is not None:
            if not (0 <= int(skin_idx) < len(skins)):
                raise GlbFormatError(
                    f"node[{node_idx}] 引用无效 skin[{skin_idx}]",
                    source=str(glb.path),
                    location=f"nodes[{node_idx}].skin",
                )
            skin = skins[int(skin_idx)]
            for j_node in skin.get("joints", []):
                if not (0 <= int(j_node) < len(nodes)):
                    raise GlbFormatError(
                        f"skin[{skin_idx}] 引用无效关节节点 {j_node}",
                        source=str(glb.path),
                        location=f"skins[{skin_idx}].joints",
                    )
                skin_joint_names.append(str(nodes[int(j_node)].get("name", f"Node_{j_node}")))

        surfaces_out: list[dict[str, Any]] = []
        for surf_idx, prim in enumerate(mesh_obj.get("primitives", [])):
            loc = f"nodes[{node_idx}]({node_name}).surfaces[{surf_idx}]"
            attrs = prim.get("attributes", {})
            if "POSITION" not in attrs:
                raise GlbFormatError("表面缺少 POSITION 属性", source=str(glb.path), location=loc)

            pos_all = glb.read_accessor(attrs["POSITION"], location=loc + ".POSITION")
            if pos_all.shape[1] != 3 or not np.isfinite(pos_all).all():
                raise GlbFormatError("Invalid POSITION data")
            if "indices" in prim:
                idx_arr = glb.read_accessor(prim["indices"], location=loc + ".indices").reshape(-1)
            else:
                idx_arr = np.arange(len(pos_all), dtype=np.int32)

            if len(idx_arr) and idx_arr.max() >= len(pos_all):
                raise GlbFormatError("Triangle vertex outside POSITION accessor")
            if len(idx_arr) % 3 != 0:
                raise GlbFormatError(
                    f"三角索引数 {len(idx_arr)} 不是 3 的倍数",
                    source=str(glb.path),
                    location=loc,
                )

            pos_indexed = pos_all[idx_arr]
            has_normal = "NORMAL" in attrs
            has_uv0 = "TEXCOORD_0" in attrs
            uv_hash = ""
            if has_uv0:
                uv_arr = glb.read_accessor(attrs["TEXCOORD_0"], location=loc + ".TEXCOORD_0")[idx_arr]
                uv_hash = sha256_prefix(uv_arr.tobytes())

            mat_idx = prim.get("material")
            mat_info = _extract_material_summary(glb, int(mat_idx) if mat_idx is not None else None)
            semantic, resolution_source = classify_material_semantic(
                mat_info["material_name"],
                node_name,
                surf_idx,
                manual_mapping=manual_mapping,
            )
            sub_semantic = classify_sub_semantic(mat_info["material_name"], semantic)

            used_bones, used_bone_count, used_bind_indices = _surface_used_bones(
                glb, skin_joint_names, prim, idx_arr, loc
            )

            surf_record = {
                "node_index": node_idx,
                "node_name": node_name,
                "mesh_index": mesh_idx,
                "surface_index": surf_idx,
                "semantic": semantic,
                "sub_semantic": sub_semantic,
                "resolution_source": resolution_source,
                "material": mat_info,
                "vertex_count": int(len(pos_all)),
                "index_count": int(len(idx_arr)),
                "triangle_count": int(len(idx_arr) // 3),
                "has_normal": has_normal,
                "has_uv0": has_uv0,
                "has_weights": ("JOINTS_0" in attrs and "WEIGHTS_0" in attrs),
                "morph_target_count": int(len(prim.get("targets", []))),
                "geometry_hash": sha256_prefix(pos_indexed.tobytes()),
                "uv_hash": uv_hash,
                "used_bone_count": used_bone_count,
                "used_bind_indices": used_bind_indices,
                "used_bones": used_bones,
            }
            surfaces_out.append(surf_record)
            semantic_groups.setdefault(semantic, []).append(surf_record)

            if semantic == "unknown":
                diagnostics.append({
                    "code": "MISSING_SEMANTIC",
                    "severity": "error",
                    "location": loc,
                    "node_name": node_name,
                    "surface_index": surf_idx,
                    "material_name": mat_info["material_name"],
                    "message": (
                        f"表面 {loc} 材质 '{mat_info['material_name']}' 无法识别语义，"
                        "请提供显式人工映射 后再提取。"
                    ),
                })

        mesh_nodes_report.append({
            "node_index": node_idx,
            "node_name": node_name,
            "mesh_index": mesh_idx,
            "mesh_name": str(mesh_obj.get("name", "")),
            "skin_index": skin_idx,
            "skin_bind_count": len(skin_joint_names),
            "surface_count": len(surfaces_out),
            "surfaces": surfaces_out,
        })

    # 诊断材质合并或烘焙到皮肤风险
    body_surfaces = semantic_groups.get("body_skin", [])
    cloth_surface_count = sum(len(semantic_groups.get(s, [])) for s in _CLOTH_SEMANTICS)
    if body_surfaces and cloth_surface_count == 0:
        diagnostics.append({
            "code": "BAKED_TO_SKIN",
            "severity": "warning",
            "location": "Body",
            "message": "检测到 Body_00_SKIN 但未发现任何独立服饰表面；服饰可能直接烘焙在皮肤贴图上或已被全部脱除。",
        })

    # 检测不同语义表面共享同一材质索引或同一主贴图哈希，或单材质名同时包含多语义标签
    mat_idx_to_semantics: dict[int, set[str]] = {}
    tex_hash_to_cloth_semantics: dict[str, set[str]] = {}
    seen_multi_token_mats: set[int] = set()
    for node_rep in mesh_nodes_report:
        for s in node_rep["surfaces"]:
            m_idx = s["material"].get("material_index")
            m_name = s["material"].get("material_name", "")
            sem = s["semantic"]
            if m_idx is not None:
                mat_idx_to_semantics.setdefault(int(m_idx), set()).add(sem)
                tokens = _matched_semantics_in_name(m_name)
                if len(tokens) > 1 and int(m_idx) not in seen_multi_token_mats:
                    seen_multi_token_mats.add(int(m_idx))
                    diagnostics.append({
                        "code": "MATERIAL_MERGED",
                        "severity": "error",
                        "location": f"materials[{m_idx}]",
                        "semantics": tokens,
                        "message": f"材质 '{m_name}' 同时命中多个语义标签: {tokens}，可能已合并。",
                    })
            th = s["material"].get("base_color_texture_hash", "")
            if th and sem in _CLOTH_SEMANTICS:
                tex_hash_to_cloth_semantics.setdefault(th, set()).add(sem)

    for m_idx, sems in sorted(mat_idx_to_semantics.items()):
        if len(sems) > 1:
            diagnostics.append({
                "code": "MATERIAL_MERGED",
                "severity": "error",
                "location": f"materials[{m_idx}]",
                "semantics": sorted(sems),
                "message": f"材质[{m_idx}] 被多个不同语义表面共享: {sorted(sems)}，无法直接按材质拆分。",
            })
    for th, sems in sorted(tex_hash_to_cloth_semantics.items()):
        if len(sems) > 1:
            diagnostics.append({
                "code": "TEXTURE_ATLAS_SHARED",
                "severity": "warning",
                "location": f"texture:{th}",
                "semantics": sorted(sems),
                "message": f"主贴图 {th} 同时出现在多个服饰槽位: {sorted(sems)}（可能启用了贴图图集合并）。",
            })

    # 按语义生成逻辑单品分组摘要
    grouped_items: dict[str, dict[str, Any]] = {}
    for sem, surfs in sorted(semantic_groups.items()):
        union_bones = sorted({b for s in surfs for b in s["used_bones"]})
        sub_semantics = sorted({s["sub_semantic"] for s in surfs if s.get("sub_semantic")})
        grouped_items[sem] = {
            "semantic": sem,
            "sub_semantics": sub_semantics,
            "surface_count": len(surfs),
            "total_triangles": sum(s["triangle_count"] for s in surfs),
            "surface_refs": [
                {
                    "node_name": s["node_name"],
                    "surface_index": s["surface_index"],
                    "material_name": s["material"]["material_name"],
                    "triangle_count": s["triangle_count"],
                }
                for s in surfs
            ],
            "used_bones": union_bones,
            "used_bone_count": len(union_bones),
        }

    return {
        "schema_version": 1,
        "source_path": str(glb.path),
        "source_name": glb.path.name,
        "sha256": glb.sha256,
        "vrm_spec_version": str(vrm_ext.get("specVersion", "")),
        "meta_name": str(meta.get("name", "")),
        "spring_count": len(spring_ext.get("springs", [])),
        "collider_group_count": len(spring_ext.get("colliderGroups", [])),
        "collider_count": len(spring_ext.get("colliders", [])),
        "mesh_nodes": mesh_nodes_report,
        "grouped_items": grouped_items,
        "diagnostics": diagnostics,
        "has_errors": any(d["severity"] == "error" for d in diagnostics),
    }
