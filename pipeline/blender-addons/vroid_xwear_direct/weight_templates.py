"""Parameterized cross-body-type weight templates for VRoid-compatible rigs.

Original implementation using normalized anatomical ratios computed from the
target armature's humanoid landmarks instead of fixed character dimensions.
Works standalone with NumPy arrays and optionally applies weights in Blender.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import Any

import numpy as np

ARM_SUFFIXES = ("Shoulder", "UpperArm", "LowerArm", "Hand")
REQUIRED_HUMANOID_KEYS = (
    "Hips", "Spine", "Chest", "UpperChest", "Neck", "Head",
    "LeftShoulder", "LeftUpperArm", "LeftLowerArm", "LeftHand", "LeftUpperLeg",
    "RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand", "RightUpperLeg",
)

# Canonical bone name lookup: supports both VRoid J_Bip_* and plain humanoid names.
_HUMANOID_TO_JBIP: dict[str, str] = {
    "Hips": "J_Bip_C_Hips",
    "Spine": "J_Bip_C_Spine",
    "Chest": "J_Bip_C_Chest",
    "UpperChest": "J_Bip_C_UpperChest",
    "Neck": "J_Bip_C_Neck",
    "Head": "J_Bip_C_Head",
    "LeftShoulder": "J_Bip_L_Shoulder",
    "LeftUpperArm": "J_Bip_L_UpperArm",
    "LeftLowerArm": "J_Bip_L_LowerArm",
    "LeftHand": "J_Bip_L_Hand",
    "LeftUpperLeg": "J_Bip_L_UpperLeg",
    "LeftLowerLeg": "J_Bip_L_LowerLeg",
    "LeftFoot": "J_Bip_L_Foot",
    "RightShoulder": "J_Bip_R_Shoulder",
    "RightUpperArm": "J_Bip_R_UpperArm",
    "RightLowerArm": "J_Bip_R_LowerArm",
    "RightHand": "J_Bip_R_Hand",
    "RightUpperLeg": "J_Bip_R_UpperLeg",
    "RightLowerLeg": "J_Bip_R_LowerLeg",
    "RightFoot": "J_Bip_R_Foot",
}


def smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: float | np.ndarray) -> np.ndarray:
    """Increasing cubic smoothstep mapping [edge0, edge1] -> [0, 1]."""
    span = np.maximum(np.asarray(edge1, dtype=np.float64) - np.asarray(edge0, dtype=np.float64), 1e-9)
    t = np.clip((np.asarray(x, dtype=np.float64) - np.asarray(edge0, dtype=np.float64)) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def resolve_bone_indices(bone_names: Sequence[str], required: Sequence[str]) -> dict[str, int]:
    """Map canonical humanoid keys to indices inside ``bone_names``."""
    lookup = {name: idx for idx, name in enumerate(bone_names)}
    resolved: dict[str, int] = {}
    missing: list[str] = []
    for key in required:
        jbip = _HUMANOID_TO_JBIP.get(key)
        if jbip and jbip in lookup:
            resolved[key] = lookup[jbip]
        elif key in lookup:
            resolved[key] = lookup[key]
        else:
            missing.append(key)
    if missing:
        raise ValueError(f"Missing required bones in skeleton: {missing}")
    return resolved


def arm_bone_indices(bone_names: Sequence[str]) -> list[int]:
    """Return indices for all shoulder/arm/hand bones present in ``bone_names``."""
    hits: list[int] = []
    for idx, name in enumerate(bone_names):
        if any(
            name.endswith("_" + suffix) or name in ("Left" + suffix, "Right" + suffix)
            for suffix in ARM_SUFFIXES
        ):
            hits.append(idx)
    return hits


def _normalize_landmarks(landmarks: Mapping[str, Sequence[float]], keys: Sequence[str]) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    missing: list[str] = []
    for key in keys:
        if key in landmarks:
            pt = np.asarray(landmarks[key], dtype=np.float64)
        else:
            jbip = _HUMANOID_TO_JBIP.get(key)
            if jbip and jbip in landmarks:
                pt = np.asarray(landmarks[jbip], dtype=np.float64)
            else:
                missing.append(key)
                continue
        if pt.shape != (3,) or not np.isfinite(pt).all():
            raise ValueError(f"Invalid landmark coordinate for {key}")
        out[key] = pt
    if missing:
        raise ValueError(f"Missing required landmarks: {missing}")
    return out


def _validate_verts(verts_g: np.ndarray) -> np.ndarray:
    pts = np.asarray(verts_g, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0 or not np.isfinite(pts).all():
        raise ValueError("verts_g must be a non-empty finite (N, 3) array")
    return pts


def _validate_mask(mask: np.ndarray | None, n: int, name: str) -> np.ndarray:
    if mask is None:
        return np.zeros(n, dtype=np.float64)
    arr = np.asarray(mask, dtype=np.float64)
    if arr.shape != (n,) or not np.isfinite(arr).all():
        raise ValueError(f"{name} must be a finite 1D array of length {n}")
    return np.clip(arr, 0.0, 1.0)


def laplacian_smooth_weights(
    weights: np.ndarray,
    edges: Sequence[tuple[int, int]] | np.ndarray,
    *,
    iterations: int = 8,
    self_weight: float = 0.56,
) -> np.ndarray:
    """Apply topological Laplacian smoothing across mesh edges and renormalize."""
    W = np.asarray(weights, dtype=np.float64).copy()
    if W.ndim != 2 or len(W) == 0:
        raise ValueError("weights must be a non-empty 2D array")
    if iterations <= 0 or len(edges) == 0:
        denom = np.maximum(W.sum(axis=1, keepdims=True), 1e-12)
        return W / denom
    if not 0.0 < self_weight <= 1.0:
        raise ValueError("self_weight must lie in (0, 1]")

    n = len(W)
    adj: list[list[int]] = [[] for _ in range(n)]
    for u_raw, v_raw in edges:
        u, v = int(u_raw), int(v_raw)
        if u == v or not (0 <= u < n and 0 <= v < n):
            continue
        adj[u].append(v)
        adj[v].append(u)

    nbr_weight = 1.0 - self_weight
    for _ in range(int(iterations)):
        next_w = W.copy()
        for vi in range(n):
            nbrs = adj[vi]
            if nbrs:
                next_w[vi] = self_weight * W[vi] + nbr_weight * W[nbrs].mean(axis=0)
        W = next_w

    sums = W.sum(axis=1, keepdims=True)
    if float(sums.min()) <= 1e-12:
        raise ValueError("Zero-weight vertex encountered after smoothing")
    return W / sums


def pack_top4_weights(weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Clamp each vertex to its top-4 positive influences normalized to sum 1."""
    W = np.asarray(weights, dtype=np.float64)
    if W.ndim != 2 or len(W) == 0 or not np.isfinite(W).all():
        raise ValueError("weights must be a non-empty finite 2D array")
    if float(W.min()) < -1e-12:
        raise ValueError("weights must be non-negative")
    W = np.maximum(W, 0.0)
    cols = W.shape[1]
    k = min(4, cols)
    order = np.argsort(-W, axis=1)[:, :k]
    vals = np.take_along_axis(W, order, axis=1)
    if k < 4:
        pad_i = np.zeros((len(W), 4 - k), dtype=np.int32)
        pad_w = np.zeros((len(W), 4 - k), dtype=np.float64)
        order = np.concatenate([order, pad_i], axis=1)
        vals = np.concatenate([vals, pad_w], axis=1)
    row_sums = vals.sum(axis=1, keepdims=True)
    if float(row_sums.min()) <= 1e-8:
        raise ValueError("Every vertex must have positive bone weight sum")
    return order.astype(np.int32), (vals / row_sums).astype(np.float32)


def compute_torso_inverse_skin_check(
    weights: np.ndarray,
    skin_matrices: np.ndarray,
    *,
    min_det: float = 0.995,
) -> dict[str, float]:
    """Verify blended linear skin matrices stay near-rigid before inverse skinning."""
    W = np.asarray(weights, dtype=np.float64)
    mats = np.asarray(skin_matrices, dtype=np.float64)
    if W.ndim != 2 or mats.ndim != 3 or mats.shape[1:] != (4, 4) or W.shape[1] != mats.shape[0]:
        raise ValueError("Incompatible weights and skin_matrices shapes")
    blended = np.einsum("nb,bij->nij", W, mats)
    dets = np.linalg.det(blended[:, :3, :3])
    det_min = float(dets.min())
    det_max = float(dets.max())
    if not math.isfinite(det_min) or det_min <= min_det:
        raise ValueError(
            f"Blended matrix determinant {det_min:.6f} <= {min_det:.6f}; "
            "refusing pose-to-bind inverse skinning to avoid LBS volume inflation"
        )
    return {"det_min": det_min, "det_max": det_max}


def _finalize(
    W: np.ndarray,
    edges: Sequence[tuple[int, int]] | np.ndarray | None,
    smooth_iterations: int,
    self_weight: float = 0.56,
) -> np.ndarray:
    if edges is not None and smooth_iterations > 0:
        return laplacian_smooth_weights(W, edges, iterations=smooth_iterations, self_weight=self_weight)
    sums = W.sum(axis=1, keepdims=True)
    if float(sums.min()) <= 1e-12:
        raise ValueError("Every vertex must have positive weight")
    return W / sums


def tops_tpose_weights(
    verts_g: np.ndarray,
    bone_names: Sequence[str],
    landmarks: Mapping[str, Sequence[float]],
    *,
    edges: Sequence[tuple[int, int]] | np.ndarray | None = None,
    sleeve_mask_L: np.ndarray | None = None,
    sleeve_mask_R: np.ndarray | None = None,
    smooth_iterations: int = 8,
    leg_follow: float = 0.45,
    neck_max: float = 0.36,
) -> np.ndarray:
    """Compute normalized T-Pose weights for sleeved tops from landmark ratios."""
    pts = _validate_verts(verts_g)
    n = len(pts)
    b_idx = resolve_bone_indices(bone_names, REQUIRED_HUMANOID_KEYS)
    lm = _normalize_landmarks(landmarks, REQUIRED_HUMANOID_KEYS)

    y_hips = float(lm["Hips"][1])
    y_spine = float(lm["Spine"][1])
    y_chest = float(lm["Chest"][1])
    y_upper = float(lm["UpperChest"][1])
    y_neck = float(lm["Neck"][1])
    torso_h = y_neck - y_hips
    if torso_h <= 1e-4:
        raise ValueError("Invalid torso span between Hips and Neck")

    x_sh = 0.5 * (abs(float(lm["LeftShoulder"][0])) + abs(float(lm["RightShoulder"][0])))
    x_ua = 0.5 * (abs(float(lm["LeftUpperArm"][0])) + abs(float(lm["RightUpperArm"][0])))
    x_la = 0.5 * (abs(float(lm["LeftLowerArm"][0])) + abs(float(lm["RightLowerArm"][0])))
    x_ha = 0.5 * (abs(float(lm["LeftHand"][0])) + abs(float(lm["RightHand"][0])))
    y_ua = 0.5 * (float(lm["LeftUpperArm"][1]) + float(lm["RightUpperArm"][1]))
    arm_span = max(x_ha - x_ua, 1e-4)
    upper_arm_len = max(x_la - x_ua, 1e-4)
    fore_len = max(x_ha - x_la, 1e-4)

    sl_L = _validate_mask(sleeve_mask_L, n, "sleeve_mask_L")
    sl_R = _validate_mask(sleeve_mask_R, n, "sleeve_mask_R")
    is_sleeve = np.maximum(sl_L, sl_R)

    x = pts[:, 0]
    y = pts[:, 1]
    ax = np.abs(x)

    # Torso vertical transitions anchored to actual Spine/Chest/UpperChest/Neck heights.
    hip_t = smoothstep(y_hips - 0.04 * torso_h, y_spine + 0.14 * torso_h, y)
    chest_t = smoothstep(y_spine + 0.09 * torso_h, y_chest + 0.13 * torso_h, y)
    upper_t = smoothstep(y_chest + 0.08 * torso_h, y_upper + 0.13 * torso_h, y)
    neck_t = (
        smoothstep(y_neck - 0.07 * torso_h, y_neck + 0.08 * torso_h, y)
        * (1.0 - smoothstep(0.35 * x_ua, 0.98 * x_ua, ax))
        * float(np.clip(neck_max, 0.0, 0.8))
    )
    leg_t = (
        (1.0 - smoothstep(y_hips - 0.17 * torso_h, y_hips + 0.04 * torso_h, y))
        * float(np.clip(leg_follow, 0.0, 0.9))
        * smoothstep(0.20 * x_ua, 0.85 * x_ua, ax)
    )

    # Shoulder/arm transition band in T-Pose expressed as ratios of real arm joints.
    arm_y_raw = smoothstep(y_ua - 0.28 * torso_h, y_ua - 0.09 * torso_h, y)
    arm_y_mask = np.where(is_sleeve >= 0.5, 1.0, arm_y_raw)
    w_arm = smoothstep(x_ua - 0.02 * arm_span, x_ua + 0.24 * arm_span, ax) * arm_y_mask
    w_sh = (
        smoothstep(max(0.0, x_sh * 0.85), x_ua + 0.05 * upper_arm_len, ax)
        * (1.0 - smoothstep(x_ua + 0.08 * upper_arm_len, x_ua + 0.45 * upper_arm_len, ax))
        * smoothstep(y_ua - 0.21 * torso_h, y_ua - 0.01 * torso_h, y)
        * 0.42
    )
    w_sh = np.minimum(w_sh, np.maximum(0.0, 1.0 - w_arm))

    t_elbow = smoothstep(x_la - 0.34 * upper_arm_len, x_la + 0.26 * fore_len, ax)
    t_wrist = smoothstep(x_ha - 0.28 * fore_len, x_ha + 0.06 * fore_len, ax) * 0.46

    torso_rem = np.maximum(0.0, 1.0 - neck_t - w_sh - w_arm)
    use_left = (sl_L > sl_R) | ((sl_L == sl_R) & (x >= 0.0))

    W = np.zeros((n, len(bone_names)), dtype=np.float64)
    W[:, b_idx["Hips"]] = torso_rem * (1.0 - hip_t) * (1.0 - leg_t)
    W[:, b_idx["Spine"]] = torso_rem * hip_t * (1.0 - chest_t)
    W[:, b_idx["Chest"]] = torso_rem * hip_t * chest_t * (1.0 - upper_t)
    W[:, b_idx["UpperChest"]] = torso_rem * hip_t * chest_t * upper_t
    W[:, b_idx["Neck"]] = neck_t

    for is_left, prefix in ((True, "Left"), (False, "Right")):
        sel = use_left if is_left else ~use_left
        if not np.any(sel):
            continue
        W[sel, b_idx[prefix + "UpperLeg"]] = torso_rem[sel] * (1.0 - hip_t[sel]) * leg_t[sel]
        W[sel, b_idx[prefix + "Shoulder"]] = w_sh[sel]
        W[sel, b_idx[prefix + "UpperArm"]] = w_arm[sel] * (1.0 - t_elbow[sel])
        W[sel, b_idx[prefix + "LowerArm"]] = w_arm[sel] * t_elbow[sel] * (1.0 - t_wrist[sel])
        W[sel, b_idx[prefix + "Hand"]] = w_arm[sel] * t_elbow[sel] * t_wrist[sel]

    return _finalize(W, edges, smooth_iterations, self_weight=0.56)


def accessory_torso_weights(
    verts_g: np.ndarray,
    bone_names: Sequence[str],
    landmarks: Mapping[str, Sequence[float]],
    *,
    edges: Sequence[tuple[int, int]] | np.ndarray | None = None,
    smooth_iterations: int = 4,
) -> np.ndarray:
    """Torso-only accessory weights (Spine/Chest/UpperChest; 0% arm bones)."""
    pts = _validate_verts(verts_g)
    keys = ("Hips", "Spine", "Chest", "UpperChest", "Neck")
    b_idx = resolve_bone_indices(bone_names, ("Spine", "Chest", "UpperChest"))
    lm = _normalize_landmarks(landmarks, keys)
    y_hips = float(lm["Hips"][1])
    y_spine = float(lm["Spine"][1])
    y_chest = float(lm["Chest"][1])
    y_upper = float(lm["UpperChest"][1])
    y_neck = float(lm["Neck"][1])
    torso_h = y_neck - y_hips
    if torso_h <= 1e-4:
        raise ValueError("Invalid torso span between Hips and Neck")

    y = pts[:, 1]
    t_uc = smoothstep(0.5 * (y_spine + y_chest), y_upper + 0.15 * (y_neck - y_upper), y)
    t_ch = smoothstep(y_hips - 0.06 * torso_h, 0.5 * (y_chest + y_upper), y) * (1.0 - t_uc)
    t_sp = np.clip(1.0 - t_uc - t_ch, 0.0, 1.0)

    W = np.zeros((len(pts), len(bone_names)), dtype=np.float64)
    W[:, b_idx["UpperChest"]] = t_uc
    W[:, b_idx["Chest"]] = t_ch
    W[:, b_idx["Spine"]] = t_sp
    return _finalize(W, edges, smooth_iterations, self_weight=0.60)


def accessory_neck_weights(
    verts_g: np.ndarray,
    bone_names: Sequence[str],
    landmarks: Mapping[str, Sequence[float]],
    *,
    is_wrap: bool = False,
    neck_max: float | None = None,
    edges: Sequence[tuple[int, int]] | np.ndarray | None = None,
    smooth_iterations: int = 6,
) -> np.ndarray:
    """Neck/chest accessory weights (Chest/UpperChest/Neck; 0% arm bones)."""
    pts = _validate_verts(verts_g)
    keys = ("Chest", "UpperChest", "Neck")
    b_idx = resolve_bone_indices(bone_names, keys)
    lm = _normalize_landmarks(landmarks, keys)
    y_chest = float(lm["Chest"][1])
    y_upper = float(lm["UpperChest"][1])
    y_neck = float(lm["Neck"][1])
    span = y_neck - y_chest
    if span <= 1e-4:
        raise ValueError("Invalid span between Chest and Neck")

    cap = float(neck_max) if neck_max is not None else (0.34 if is_wrap else 0.16)
    cap = float(np.clip(cap, 0.0, 0.85))
    y = pts[:, 1]
    upper_t = smoothstep(y_chest + 0.14 * span, y_upper + 0.23 * span, y)
    neck_t = smoothstep(y_neck - 0.10 * span, y_neck + 0.10 * span, y) * cap
    rem = 1.0 - neck_t

    W = np.zeros((len(pts), len(bone_names)), dtype=np.float64)
    W[:, b_idx["Neck"]] = neck_t
    W[:, b_idx["UpperChest"]] = rem * upper_t
    W[:, b_idx["Chest"]] = rem * (1.0 - upper_t)
    return _finalize(W, edges, smooth_iterations, self_weight=0.60)


def accessory_head_weights(
    verts_g: np.ndarray,
    bone_names: Sequence[str],
) -> np.ndarray:
    """Rigid single-bone Head weights (100% Head; zero deformation)."""
    pts = _validate_verts(verts_g)
    b_idx = resolve_bone_indices(bone_names, ("Head",))
    W = np.zeros((len(pts), len(bone_names)), dtype=np.float64)
    W[:, b_idx["Head"]] = 1.0
    return W


def skirt_weights(
    verts_g: np.ndarray,
    bone_names: Sequence[str],
    landmarks: Mapping[str, Sequence[float]],
    *,
    include_lower_leg: bool = False,
    edges: Sequence[tuple[int, int]] | np.ndarray | None = None,
    smooth_iterations: int = 6,
) -> np.ndarray:
    """Skirt weights blending Hips cleanly into L/R UpperLeg (optional LowerLeg)."""
    pts = _validate_verts(verts_g)
    keys = ["Hips", "LeftUpperLeg", "RightUpperLeg"]
    if include_lower_leg:
        keys.extend(["LeftLowerLeg", "RightLowerLeg"])
    b_idx = resolve_bone_indices(bone_names, keys)
    lm = _normalize_landmarks(landmarks, keys)

    y_hips = float(lm["Hips"][1])
    y_ul = 0.5 * (float(lm["LeftUpperLeg"][1]) + float(lm["RightUpperLeg"][1]))
    hip_x = max(0.5 * (abs(float(lm["LeftUpperLeg"][0])) + abs(float(lm["RightUpperLeg"][0]))), 0.02)
    y = pts[:, 1]
    x = pts[:, 0]

    # Upper waistband stays rigidly on Hips; transition smoothly below hip joint.
    leg_scale = max(abs(y_hips - y_ul), 0.05)
    t_leg = 1.0 - smoothstep(y_ul - 1.2 * leg_scale, y_hips + 0.35 * leg_scale, y)
    # Soft left/right blend across midline prevents harsh skirt hem splitting.
    lr_left = smoothstep(-0.85 * hip_x, 0.85 * hip_x, x)
    lr_right = 1.0 - lr_left

    W = np.zeros((len(pts), len(bone_names)), dtype=np.float64)
    W[:, b_idx["Hips"]] = 1.0 - t_leg
    if include_lower_leg:
        y_ll = 0.5 * (float(lm["LeftLowerLeg"][1]) + float(lm["RightLowerLeg"][1]))
        thigh_len = max(y_ul - y_ll, 0.1)
        t_knee = (1.0 - smoothstep(y_ll - 0.20 * thigh_len, y_ll + 0.25 * thigh_len, y)) * 0.55
        W[:, b_idx["LeftUpperLeg"]] = t_leg * lr_left * (1.0 - t_knee)
        W[:, b_idx["RightUpperLeg"]] = t_leg * lr_right * (1.0 - t_knee)
        W[:, b_idx["LeftLowerLeg"]] = t_leg * lr_left * t_knee
        W[:, b_idx["RightLowerLeg"]] = t_leg * lr_right * t_knee
    else:
        W[:, b_idx["LeftUpperLeg"]] = t_leg * lr_left
        W[:, b_idx["RightUpperLeg"]] = t_leg * lr_right

    return _finalize(W, edges, smooth_iterations, self_weight=0.58)


def transfer_weights_partitioned(
    src_verts_g: np.ndarray,
    src_faces: np.ndarray,
    src_weights: np.ndarray,
    dst_verts_g: np.ndarray,
    bone_names: Sequence[str],
    landmarks: Mapping[str, Sequence[float]],
    *,
    mode: str = "torso_only",
) -> np.ndarray:
    """Transfer weights from filtered source regions using inverse-distance weighting.

    ``mode='torso_only'`` restricts source vertices to the torso core and zeros
    all shoulder/arm/hand weights so collars, trims and chest accents never
    stretch with raised arms. ``mode='sleeve_only'`` restricts to the outer
    sleeve region so cuffs track wrists accurately.
    """
    if mode not in ("torso_only", "sleeve_only", "all"):
        raise ValueError("mode must be 'torso_only', 'sleeve_only', or 'all'")
    src_pts = _validate_verts(src_verts_g)
    dst_pts = _validate_verts(dst_verts_g)
    W_src = np.asarray(src_weights, dtype=np.float64)
    faces = np.asarray(src_faces, dtype=np.int64)
    if W_src.shape != (len(src_pts), len(bone_names)):
        raise ValueError("src_weights shape does not match src_verts_g and bone_names")
    if faces.ndim != 2 or faces.shape[1] != 3:
        raise ValueError("src_faces must have shape (M, 3)")

    lm = _normalize_landmarks(landmarks, ("LeftUpperArm", "RightUpperArm", "LeftLowerArm", "RightLowerArm"))
    x_ua = 0.5 * (abs(float(lm["LeftUpperArm"][0])) + abs(float(lm["RightUpperArm"][0])))
    x_la = 0.5 * (abs(float(lm["LeftLowerArm"][0])) + abs(float(lm["RightLowerArm"][0])))
    if mode == "torso_only":
        cutoff = x_ua + 0.24 * max(x_la - x_ua, 0.02)
        keep_mask = np.abs(src_pts[:, 0]) <= cutoff
    elif mode == "sleeve_only":
        cutoff = 0.5 * (x_ua + x_la)
        keep_mask = np.abs(src_pts[:, 0]) >= cutoff
    else:
        keep_mask = np.ones(len(src_pts), dtype=bool)

    keep_indices = np.flatnonzero(keep_mask)
    if len(keep_indices) == 0:
        raise ValueError(f"No source vertices matched partition mode={mode!r}")

    filt_pts = src_pts[keep_indices]
    filt_w = W_src[keep_indices]

    # Use nearest k vertices with inverse-distance weights (pure NumPy, deterministic).
    k = min(6, len(filt_pts))
    W_dst = np.zeros((len(dst_pts), len(bone_names)), dtype=np.float64)
    chunk = 512
    for start in range(0, len(dst_pts), chunk):
        end = min(len(dst_pts), start + chunk)
        diff = dst_pts[start:end, None, :] - filt_pts[None, :, :]
        dist2 = np.sum(diff * diff, axis=2)
        nn = np.argpartition(dist2, kth=k - 1, axis=1)[:, :k]
        d = np.sqrt(np.maximum(np.take_along_axis(dist2, nn, axis=1), 0.0))
        inv = 1.0 / np.maximum(d, 1e-5)
        inv /= inv.sum(axis=1, keepdims=True)
        W_dst[start:end] = np.einsum("mk,mkb->mb", inv, filt_w[nn])

    if mode == "torso_only":
        arm_ids = arm_bone_indices(bone_names)
        if arm_ids:
            W_dst[:, arm_ids] = 0.0
        sums = W_dst.sum(axis=1, keepdims=True)
        zero_rows = sums[:, 0] <= 1e-12
        if np.any(zero_rows):
            fallback = resolve_bone_indices(bone_names, ("UpperChest",))["UpperChest"]
            W_dst[zero_rows, fallback] = 1.0
            sums = W_dst.sum(axis=1, keepdims=True)
        W_dst /= sums
    else:
        W_dst /= np.maximum(W_dst.sum(axis=1, keepdims=True), 1e-12)
    return W_dst


def landmarks_from_armature(armature: Any, coordinate_matrix: Any = None) -> dict[str, np.ndarray]:
    """Extract canonical humanoid bone positions from a Blender armature in glTF space."""
    from mathutils import Matrix

    if coordinate_matrix is None:
        coordinate_matrix = Matrix(((-1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
    coord = coordinate_matrix
    world = armature.matrix_world
    result: dict[str, np.ndarray] = {}

    extension = getattr(armature.data, "vrm_addon_extension", None)
    if extension is not None:
        human_bones = extension.vrm1.humanoid.human_bones.human_bone_name_to_human_bone()
        for human, bone_ref in human_bones.items():
            bone_name = bone_ref.node.bone_name
            if bone_name and bone_name in armature.data.bones:
                key = human.value[0].upper() + human.value[1:]
                pos = (coord @ world @ armature.data.bones[bone_name].matrix_local).translation
                result[key] = np.array([pos.x, pos.y, pos.z], dtype=np.float64)

    for key, jbip in _HUMANOID_TO_JBIP.items():
        if key in result:
            continue
        target = jbip if jbip in armature.data.bones else (key if key in armature.data.bones else None)
        if target is not None:
            pos = (coord @ world @ armature.data.bones[target].matrix_local).translation
            result[key] = np.array([pos.x, pos.y, pos.z], dtype=np.float64)
    return result


def apply_weights_to_object(
    mesh_obj: Any,
    weights_full: np.ndarray,
    bone_names: Sequence[str],
    *,
    clear_existing: bool = True,
) -> dict[str, Any]:
    """Write normalized top-4 bone weights to a Blender mesh's vertex groups."""
    joints, vals = pack_top4_weights(weights_full)
    if len(joints) != len(mesh_obj.data.vertices):
        raise ValueError("weights_full row count does not match mesh vertices")

    if clear_existing:
        name_set = set(bone_names)
        for group in list(mesh_obj.vertex_groups):
            if group.name in name_set:
                mesh_obj.vertex_groups.remove(group)

    groups: dict[int, Any] = {}
    used_bones: set[str] = set()
    for vi in range(len(joints)):
        for k in range(4):
            w = float(vals[vi, k])
            if w <= 1e-8:
                continue
            bi = int(joints[vi, k])
            if bi not in groups:
                bname = bone_names[bi]
                groups[bi] = mesh_obj.vertex_groups.get(bname) or mesh_obj.vertex_groups.new(name=bname)
                used_bones.add(bname)
            groups[bi].add([vi], w, "REPLACE")

    return {"vertices": len(joints), "used_bones": sorted(used_bones), "used_bone_count": len(used_bones)}
