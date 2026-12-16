"""从 VRM 1.0 追溯非零加权骨骼、父链、静止姿态、缺失辅助骨与物理碰撞引用。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .extractor import extract_vrm_report
from .glb_reader import GlbData, GlbFormatError, read_glb


# 与 addons/vrm/importer/common/vrm_bone_renamer_humanoid.gd 完全对齐
VRM_TO_GODOT_HUMANOID: dict[str, str] = {
    "hips": "Hips",
    "spine": "Spine",
    "chest": "Chest",
    "upperChest": "UpperChest",
    "neck": "Neck",
    "head": "Head",
    "leftEye": "LeftEye",
    "rightEye": "RightEye",
    "jaw": "Jaw",
    "leftShoulder": "LeftShoulder",
    "leftUpperArm": "LeftUpperArm",
    "leftLowerArm": "LeftLowerArm",
    "leftHand": "LeftHand",
    "leftThumbMetacarpal": "LeftThumbMetacarpal",
    "leftThumbProximal": "LeftThumbProximal",
    "leftThumbDistal": "LeftThumbDistal",
    "leftIndexProximal": "LeftIndexProximal",
    "leftIndexIntermediate": "LeftIndexIntermediate",
    "leftIndexDistal": "LeftIndexDistal",
    "leftMiddleProximal": "LeftMiddleProximal",
    "leftMiddleIntermediate": "LeftMiddleIntermediate",
    "leftMiddleDistal": "LeftMiddleDistal",
    "leftRingProximal": "LeftRingProximal",
    "leftRingIntermediate": "LeftRingIntermediate",
    "leftRingDistal": "LeftRingDistal",
    "leftLittleProximal": "LeftLittleProximal",
    "leftLittleIntermediate": "LeftLittleIntermediate",
    "leftLittleDistal": "LeftLittleDistal",
    "rightShoulder": "RightShoulder",
    "rightUpperArm": "RightUpperArm",
    "rightLowerArm": "RightLowerArm",
    "rightHand": "RightHand",
    "rightThumbMetacarpal": "RightThumbMetacarpal",
    "rightThumbProximal": "RightThumbProximal",
    "rightThumbDistal": "RightThumbDistal",
    "rightIndexProximal": "RightIndexProximal",
    "rightIndexIntermediate": "RightIndexIntermediate",
    "rightIndexDistal": "RightIndexDistal",
    "rightMiddleProximal": "RightMiddleProximal",
    "rightMiddleIntermediate": "RightMiddleIntermediate",
    "rightMiddleDistal": "RightMiddleDistal",
    "rightRingProximal": "RightRingProximal",
    "rightRingIntermediate": "RightRingIntermediate",
    "rightRingDistal": "RightRingDistal",
    "rightLittleProximal": "RightLittleProximal",
    "rightLittleIntermediate": "RightLittleIntermediate",
    "rightLittleDistal": "RightLittleDistal",
    "leftUpperLeg": "LeftUpperLeg",
    "leftLowerLeg": "LeftLowerLeg",
    "leftFoot": "LeftFoot",
    "leftToes": "LeftToes",
    "rightUpperLeg": "RightUpperLeg",
    "rightLowerLeg": "RightLowerLeg",
    "rightFoot": "RightFoot",
    "rightToes": "RightToes",
}


def _node_local_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node:
        # GLTF column-major 4x4 -> row-major numpy matrix
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(node.get("translation", [0.0, 0.0, 0.0]), dtype=np.float64)
    qx, qy, qz, qw = [float(x) for x in node.get("rotation", [0.0, 0.0, 0.0, 1.0])]
    sx, sy, sz = [float(x) for x in node.get("scale", [1.0, 1.0, 1.0])]

    # Quaternion -> 3x3 rotation matrix
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    rot = np.array(
        [
            [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
            [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
            [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
        ],
        dtype=np.float64,
    )
    mat = np.eye(4, dtype=np.float64)
    mat[:3, :3] = rot * np.array([sx, sy, sz], dtype=np.float64)
    mat[:3, 3] = t
    return mat


def _matrix_to_trs_dict(mat: np.ndarray) -> dict[str, list[float]]:
    origin = [round(float(v), 6) for v in mat[:3, 3]]
    # 按列主序存 3x3 基，匹配 WardrobeSchema._dict_to_transform3d
    basis = [
        round(float(mat[r, c]), 6)
        for c in range(3)
        for r in range(3)
    ]
    return {"origin": origin, "basis": basis}


def extract_skeleton_snapshot(glb: GlbData, target_mesh_node: str = "Body") -> dict[str, Any]:
    """提取 GLTF 骨骼节点树、全局/局部静止姿态、Humanoid 映射及 SpringBone 配置。"""
    nodes = glb.gltf.get("nodes", [])
    skins = glb.gltf.get("skins", [])
    vrm_ext = glb.gltf.get("extensions", {}).get("VRMC_vrm", {})
    human_bones_json = vrm_ext.get("humanoid", {}).get("humanBones", {})

    parent_idx: dict[int, int] = {}
    for p_idx, node in enumerate(nodes):
        for c_idx in node.get("children", []):
            parent_idx[int(c_idx)] = p_idx

    # 确定各节点全局变换
    local_mats = [_node_local_matrix(n) for n in nodes]
    global_mats: dict[int, np.ndarray] = {}

    def get_global(idx: int) -> np.ndarray:
        if idx in global_mats:
            return global_mats[idx]
        if idx in parent_idx:
            g = get_global(parent_idx[idx]) @ local_mats[idx]
        else:
            g = local_mats[idx]
        global_mats[idx] = g
        return g

    for i in range(len(nodes)):
        get_global(i)

    # Humanoid 映射表: node_idx -> (vrm_human_key, godot_human_name)
    node_to_human: dict[int, tuple[str, str]] = {}
    for vrm_key, entry in human_bones_json.items():
        if isinstance(entry, dict) and "node" in entry:
            n_idx = int(entry["node"])
            godot_name = VRM_TO_GODOT_HUMANOID.get(str(vrm_key), str(vrm_key))
            node_to_human[n_idx] = (str(vrm_key), godot_name)

    def godot_name_for(n_idx: int) -> str:
        if n_idx in node_to_human:
            return node_to_human[n_idx][1]
        return str(nodes[n_idx].get("name", f"Node_{n_idx}"))

    # 选择目标蒙皮节点（优先 Body，其次首个带 skin 的节点）
    chosen_node_idx: int | None = None
    for idx, n in enumerate(nodes):
        if "skin" in n and n.get("name") == target_mesh_node:
            chosen_node_idx = idx
            break
    if chosen_node_idx is None:
        for idx, n in enumerate(nodes):
            if "skin" in n:
                chosen_node_idx = idx
                break
    if chosen_node_idx is None:
        raise GlbFormatError("模型中未找到带 skin 的网格节点", source=str(glb.path), location="nodes")

    skin_idx = int(nodes[chosen_node_idx]["skin"])
    skin = skins[skin_idx]
    joint_indices = [int(j) for j in skin.get("joints", [])]
    inv_binds: np.ndarray | None = None
    if "inverseBindMatrices" in skin:
        inv_binds = glb.read_accessor(
            int(skin["inverseBindMatrices"]),
            location=f"skins[{skin_idx}].inverseBindMatrices",
        )

        if inv_binds.shape != (len(joint_indices), 16) or not np.isfinite(inv_binds).all():
            raise GlbFormatError("Invalid inverse bind matrices")

    # 收集从 hips / skeleton 根可达的所有骨骼节点（含 skin 关节及其祖先到 hips）
    hips_idx: int | None = None
    if "hips" in human_bones_json:
        hips_idx = int(human_bones_json["hips"]["node"])

    bones_by_raw: dict[str, dict[str, Any]] = {}
    bones_by_godot: dict[str, dict[str, Any]] = {}
    skin_joint_set = set(joint_indices)

    # 先包含所有 skin joints 以及从它们向上直到 hips（含）或根节点的前驱骨
    included_nodes: set[int] = set(joint_indices)
    for j in list(joint_indices):
        cur = j
        while cur in parent_idx:
            p = parent_idx[cur]
            # 停在 hips 之上（不包含场景根 Wrapper，若 hips 存在）
            if hips_idx is not None and cur == hips_idx:
                break
            included_nodes.add(p)
            cur = p
    # 也纳入 springBone 关节和 collider 引用的节点
    spring_ext = glb.gltf.get("extensions", {}).get("VRMC_springBone", {})
    for sp in spring_ext.get("springs", []):
        for jt in sp.get("joints", []):
            if "node" in jt:
                included_nodes.add(int(jt["node"]))
        if "center" in sp:
            included_nodes.add(int(sp["center"]))
    for col in spring_ext.get("colliders", []):
        if "node" in col:
            included_nodes.add(int(col["node"]))

    bind_lookup = {j: pos for pos, j in enumerate(joint_indices)}
    for n_idx in sorted(included_nodes):
        raw_name = str(nodes[n_idx].get("name", f"Node_{n_idx}"))
        g_name = godot_name_for(n_idx)
        p_idx = parent_idx.get(n_idx)
        raw_parent = ""
        godot_parent = ""
        if p_idx is not None and p_idx in included_nodes:
            raw_parent = str(nodes[p_idx].get("name", f"Node_{p_idx}"))
            godot_parent = godot_name_for(p_idx)
        bind_pos = bind_lookup.get(n_idx, -1)
        ibm = None
        if inv_binds is not None and 0 <= bind_pos < len(inv_binds):
            ibm = inv_binds[bind_pos].reshape(4, 4).T
        rec = {
            "node_index": n_idx,
            "raw_name": raw_name,
            "godot_name": g_name,
            "humanoid_key": node_to_human[n_idx][0] if n_idx in node_to_human else "",
            "raw_parent": raw_parent,
            "godot_parent": godot_parent,
            "in_skin": n_idx in skin_joint_set,
            "skin_bind_index": bind_pos,
            "local_rest": _matrix_to_trs_dict(local_mats[n_idx]),
            "global_rest": _matrix_to_trs_dict(global_mats[n_idx]),
            "local_matrix": local_mats[n_idx],
            "global_matrix": global_mats[n_idx],
            "inverse_bind_matrix": ibm,
        }
        if raw_name in bones_by_raw:
            raise GlbFormatError("Ambiguous source joint: " + raw_name)
        bones_by_raw[raw_name] = rec
        if g_name in bones_by_godot:
            raise GlbFormatError("Ambiguous joint name: " + g_name)
        bones_by_godot[g_name] = rec

    # 提取 SpringBone 与 Colliders（按节点名关联）
    colliders_out: list[dict[str, Any]] = []
    for col_idx, col in enumerate(spring_ext.get("colliders", [])):
        n_idx = int(col["node"])
        shape = col.get("shape", {})
        if "capsule" in shape:
            cap = shape["capsule"]
            colliders_out.append({
                "index": col_idx,
                "raw_bone": str(nodes[n_idx].get("name", "")),
                "godot_bone": godot_name_for(n_idx),
                "shape_type": "capsule",
                "offset": cap.get("offset", [0.0, 0.0, 0.0]),
                "tail": cap.get("tail", [0.0, 0.0, 0.0]),
                "radius": float(cap.get("radius", 0.05)),
            })
        elif "sphere" in shape:
            sph = shape["sphere"]
            colliders_out.append({
                "index": col_idx,
                "raw_bone": str(nodes[n_idx].get("name", "")),
                "godot_bone": godot_name_for(n_idx),
                "shape_type": "sphere",
                "offset": sph.get("offset", [0.0, 0.0, 0.0]),
                "tail": [0.0, 0.0, 0.0],
                "radius": float(sph.get("radius", 0.05)),
            })

    collider_groups_out: list[dict[str, Any]] = []
    for cg_idx, cg in enumerate(spring_ext.get("colliderGroups", [])):
        c_indices = [int(i) for i in cg.get("colliders", [])]
        collider_groups_out.append({
            "index": cg_idx,
            "name": str(cg.get("name", f"ColliderGroup_{cg_idx}")),
            "collider_indices": c_indices,
            "colliders": [colliders_out[i] for i in c_indices if 0 <= i < len(colliders_out)],
        })

    springs_out: list[dict[str, Any]] = []
    for sp_idx, sp in enumerate(spring_ext.get("springs", [])):
        joints_raw: list[str] = []
        joints_godot: list[str] = []
        stiffness: list[float] = []
        gravity_power: list[float] = []
        gravity_dir: list[list[float]] = []
        drag: list[float] = []
        hit_radius: list[float] = []
        for jt in sp.get("joints", []):
            jn = int(jt["node"])
            joints_raw.append(str(nodes[jn].get("name", "")))
            joints_godot.append(godot_name_for(jn))
            stiffness.append(float(jt.get("stiffness", 1.0)))
            gravity_power.append(float(jt.get("gravityPower", 0.0)))
            gravity_dir.append([float(x) for x in jt.get("gravityDir", [0.0, -1.0, 0.0])])
            drag.append(float(jt.get("dragForce", 0.5)))
            hit_radius.append(float(jt.get("hitRadius", 0.02)))
        center_raw = ""
        center_godot = ""
        if "center" in sp and sp["center"] is not None:
            cn = int(sp["center"])
            if 0 <= cn < len(nodes):
                center_raw = str(nodes[cn].get("name", ""))
                center_godot = godot_name_for(cn)
        cg_indices = [int(i) for i in sp.get("colliderGroups", [])]
        springs_out.append({
            "index": sp_idx,
            "name": str(sp.get("name", f"Spring_{sp_idx}")),
            "center_raw_bone": center_raw,
            "center_godot_bone": center_godot,
            "joint_raw_bones": joints_raw,
            "joint_godot_bones": joints_godot,
            "stiffness": stiffness,
            "gravity_power": gravity_power,
            "gravity_dir": gravity_dir,
            "drag_force": drag,
            "hit_radius": hit_radius,
            "collider_group_indices": cg_indices,
        })

    return {
        "source_path": str(glb.path),
        "skin_bind_count": len(joint_indices),
        "skin_joint_raw_names": [str(nodes[j].get("name", "")) for j in joint_indices],
        "skin_joint_godot_names": [godot_name_for(j) for j in joint_indices],
        "bones_by_raw": bones_by_raw,
        "bones_by_godot": bones_by_godot,
        "colliders": colliders_out,
        "collider_groups": collider_groups_out,
        "springs": springs_out,
    }


def _matrices_approx_equal(
    a: np.ndarray,
    b: np.ndarray,
    pos_eps: float = 1e-3,
    basis_eps: float = 5e-3,
) -> tuple[bool, float, float]:
    pos_diff = float(np.linalg.norm(a[:3, 3] - b[:3, 3]))
    basis_diff = float(np.max(np.abs(a[:3, :3] - b[:3, :3])))
    return (pos_diff <= pos_eps and basis_diff <= basis_eps), pos_diff, basis_diff


def analyze_skeleton_diff(
    base_vrm: str | Path,
    variant_vrm: str | Path,
    semantic: str = "tops",
    manual_mapping: dict[str, Any] | None = None,
    pos_eps: float = 1e-3,
    basis_eps: float = 5e-3,
    normalize_hips_y_offset: bool = False,
) -> dict[str, Any]:
    """对比变体 VRM 指定语义单品相对基础 VRM 骨架的可复用骨、缺骨、父链、冲突与物理引用。"""
    base_glb = read_glb(base_vrm)
    var_glb = read_glb(variant_vrm)

    base_skel = extract_skeleton_snapshot(base_glb)
    var_skel = extract_skeleton_snapshot(var_glb)
    var_extract = extract_vrm_report(variant_vrm, manual_mapping=manual_mapping)

    if var_extract["sha256"] != var_glb.sha256:
        raise GlbFormatError("Variant changed during skeleton inspection")
    b_hips = base_skel["bones_by_godot"].get("Hips")
    v_hips = var_skel["bones_by_godot"].get("Hips")
    hips_y_delta = (
        float(v_hips["global_matrix"][1, 3] - b_hips["global_matrix"][1, 3])
        if (normalize_hips_y_offset and b_hips is not None and v_hips is not None)
        else 0.0
    )
    t_dy = np.eye(4, dtype=np.float64)
    t_dy[1, 3] = hips_y_delta

    grouped = var_extract.get("grouped_items", {})
    if semantic not in grouped:
        raise GlbFormatError(
            f"在 {variant_vrm} 中未找到语义分组 '{semantic}'（可用分组: {sorted(grouped.keys())}）",
            source=str(variant_vrm),
            location="grouped_items",
        )
    item_group = grouped[semantic]
    weighted_raw_bones: list[str] = list(item_group["used_bones"])

    base_raw_bones = base_skel["bones_by_raw"]
    var_raw_bones = var_skel["bones_by_raw"]

    reusable_bones: list[dict[str, Any]] = []
    missing_weighted_bones: list[str] = []
    conflicts: list[dict[str, Any]] = []

    for bname in weighted_raw_bones:
        v_rec = var_raw_bones.get(bname)
        if v_rec is None:
            conflicts.append({
                "code": "MISSING_BONE_IN_SOURCE_TREE",
                "bone_name": bname,
                "message": f"加权骨 {bname} 在源节点树中不存在",
            })
            continue
        if bname in base_raw_bones:
            b_rec = base_raw_bones[bname]
            same_parent = (b_rec["raw_parent"] == v_rec["raw_parent"])
            var_global_norm = v_rec["global_matrix"].copy()
            var_global_norm[1, 3] -= hips_y_delta
            rest_ok, pos_diff, basis_diff = _matrices_approx_equal(
                b_rec["global_matrix"], var_global_norm, pos_eps=pos_eps, basis_eps=basis_eps
            )
            ibm_ok = True
            ibm_diff = 0.0
            if b_rec["inverse_bind_matrix"] is not None and v_rec["inverse_bind_matrix"] is not None:
                v_ibm_norm = v_rec["inverse_bind_matrix"] @ t_dy
                ibm_diff = float(np.max(np.abs(b_rec["inverse_bind_matrix"] - v_ibm_norm)))
                ibm_ok = ibm_diff <= basis_eps
            if not same_parent or not rest_ok or not ibm_ok:
                conflicts.append({
                    "code": "REST_MISMATCH" if not rest_ok else ("PARENT_MISMATCH" if not same_parent else "BIND_MISMATCH"),
                    "bone_name": bname,
                    "godot_name": v_rec["godot_name"],
                    "base_parent": b_rec["raw_parent"],
                    "variant_parent": v_rec["raw_parent"],
                    "pos_diff": round(pos_diff, 6),
                    "basis_diff": round(basis_diff, 6),
                    "ibm_diff": round(ibm_diff, 6),
                })
            else:
                reusable_bones.append({
                    "raw_name": bname,
                    "godot_name": v_rec["godot_name"],
                    "raw_parent": v_rec["raw_parent"],
                    "godot_parent": v_rec["godot_parent"],
                })
        else:
            missing_weighted_bones.append(bname)

    # 为缺失加权骨追溯完整父链（直到遇到基础骨架中的骨骼）并按父先于子拓扑排序
    needed_chain_set: set[str] = set()
    anchor_bones_in_base: set[str] = set()
    for bname in missing_weighted_bones:
        cur = bname
        visited: set[str] = set()
        while cur and cur not in base_raw_bones:
            if cur in visited:
                conflicts.append({
                    "code": "CYCLE_IN_PARENT_CHAIN",
                    "bone_name": cur,
                    "message": f"骨骼父链出现环: {cur}",
                })
                break
            visited.add(cur)
            needed_chain_set.add(cur)
            v_rec = var_raw_bones.get(cur)
            if v_rec is None or not v_rec["raw_parent"]:
                conflicts.append({
                    "code": "ORPHAN_EXTRA_BONE",
                    "bone_name": cur,
                    "message": f"额外骨骼 {cur} 的父链无法连接到基础骨架",
                })
                break
            cur = v_rec["raw_parent"]
        if cur and cur in base_raw_bones:
            anchor_bones_in_base.add(cur)

    # 核对新增辅助骨挂载锚点骨（即使未被顶点直接加权）的静止姿态与父链一致性
    checked_anchors = {b["raw_name"] for b in reusable_bones} | {c.get("bone_name", "") for c in conflicts}
    for anchor_name in sorted(anchor_bones_in_base - checked_anchors):
        b_rec = base_raw_bones[anchor_name]
        v_rec = var_raw_bones.get(anchor_name)
        if v_rec is None:
            continue
        same_parent = (b_rec["raw_parent"] == v_rec["raw_parent"])
        var_anchor_norm = v_rec["global_matrix"].copy()
        var_anchor_norm[1, 3] -= hips_y_delta
        rest_ok, pos_diff, basis_diff = _matrices_approx_equal(
            b_rec["global_matrix"], var_anchor_norm, pos_eps=pos_eps, basis_eps=basis_eps
        )
        if not same_parent or not rest_ok:
            conflicts.append({
                "code": "REST_MISMATCH" if not rest_ok else "PARENT_MISMATCH",
                "bone_name": anchor_name,
                "godot_name": v_rec["godot_name"],
                "base_parent": b_rec["raw_parent"],
                "variant_parent": v_rec["raw_parent"],
                "pos_diff": round(pos_diff, 6),
                "basis_diff": round(basis_diff, 6),
                "reason": "attachment_anchor_for_extra_bone",
            })

    # 拓扑排序：先加父骨在基础骨架中的，再逐层向下
    extra_bones_ordered: list[dict[str, Any]] = []
    resolved = set(base_raw_bones.keys())
    pending = set(needed_chain_set)
    while pending:
        progressed = False
        for bname in sorted(pending):
            v_rec = var_raw_bones[bname]
            pname = v_rec["raw_parent"]
            if pname in resolved:
                extra_bones_ordered.append({
                    "raw_name": bname,
                    "godot_name": v_rec["godot_name"],
                    "raw_parent": pname,
                    "godot_parent": v_rec["godot_parent"],
                    "weighted_by_item": bname in missing_weighted_bones,
                    "local_rest": v_rec["local_rest"],
                    "global_rest": v_rec["global_rest"],
                })
                resolved.add(bname)
                pending.remove(bname)
                progressed = True
        if not progressed:
            break

    # 单列未加权但存在于 skin 绑定表中的新增差异骨（证明不能只做绑定总数相减）
    base_skin_set = set(base_skel["skin_joint_raw_names"])
    var_skin_set = set(var_skel["skin_joint_raw_names"])
    skin_only_diff = sorted(var_skin_set - base_skin_set)
    unweighted_extra_skin_bones = sorted(set(skin_only_diff) - set(missing_weighted_bones))

    # 提取关联该语义单品的弹簧骨链与碰撞体引用（区分真实加权骨链 vs 零权重预设残留链）
    relevant_bones = set(missing_weighted_bones) | set(weighted_raw_bones)
    unweighted_set = set(unweighted_extra_skin_bones)
    item_springs: list[dict[str, Any]] = []
    extra_item_springs: list[dict[str, Any]] = []
    unweighted_item_springs: list[dict[str, Any]] = []
    used_cg_indices: set[int] = set()

    slot_tokens = {
        "tops": ("Tops", "Hood", "Coat", "Sleeve", "Collar"),
        "bottoms": ("Bottoms", "Skirt"),
        "shoes": ("Shoes",),
        "accessory": ("Accessory", "Ribbon", "Tie"),
    }.get(semantic, (semantic.capitalize(),))

    for sp in var_skel["springs"]:
        sp_joints = set(sp["joint_raw_bones"])
        touches_missing_weighted = bool(sp_joints & set(missing_weighted_bones))
        touches_reusable_weighted = any(
            (b in relevant_bones and any(tok in b for tok in slot_tokens))
            for b in sp_joints
        )
        touches_unweighted_extra = any(
            (b in unweighted_set) or any(tok in b for tok in slot_tokens)
            for b in sp_joints
        ) and not (touches_missing_weighted or touches_reusable_weighted)
        name_matches_slot = any(tok in sp["name"] for tok in slot_tokens)

        if touches_missing_weighted or touches_reusable_weighted:
            item_springs.append(sp)
            if touches_missing_weighted:
                extra_item_springs.append(sp)
            for cg_i in sp["collider_group_indices"]:
                used_cg_indices.add(cg_i)
        elif touches_unweighted_extra or (name_matches_slot and sp["name"] not in ("Hair", "Bust")):
            unweighted_item_springs.append(sp)

    referenced_collider_groups = [
        var_skel["collider_groups"][i]
        for i in sorted(used_cg_indices)
        if 0 <= i < len(var_skel["collider_groups"])
    ]

    return {
        "schema_version": 1,
        "base_vrm": str(base_vrm),
        "variant_vrm": str(variant_vrm),
        "semantic": semantic,
        "hips_y_delta": round(hips_y_delta, 6),
        "surface_count": item_group["surface_count"],
        "base_skin_bind_count": base_skel["skin_bind_count"],
        "variant_skin_bind_count": var_skel["skin_bind_count"],
        "skin_bind_count_delta": var_skel["skin_bind_count"] - base_skel["skin_bind_count"],
        "skin_added_bones_raw": skin_only_diff,
        "weighted_bone_count": len(weighted_raw_bones),
        "reusable_bone_count": len(reusable_bones),
        "reusable_bones": reusable_bones,
        "extra_weighted_bone_count": len(missing_weighted_bones),
        "extra_weighted_bones": missing_weighted_bones,
        "extra_bones_with_parent_chain": extra_bones_ordered,
        "unweighted_extra_skin_bones": unweighted_extra_skin_bones,
        "conflicts": conflicts,
        "has_conflicts": len(conflicts) > 0,
        "base_spring_count": len(base_skel["springs"]),
        "variant_spring_count": len(var_skel["springs"]),
        "item_springs": item_springs,
        "extra_item_springs": extra_item_springs,
        "unweighted_item_springs": unweighted_item_springs,
        "referenced_collider_groups": referenced_collider_groups,
        "variant_collider_group_count": len(var_skel["collider_groups"]),
        "base_collider_group_count": len(base_skel["collider_groups"]),
    }
