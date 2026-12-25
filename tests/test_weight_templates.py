"""Tests for parameterized cross-body-type weight templates (FB-04)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "pipeline/blender-addons/vroid_xwear_direct/weight_templates.py"
)
SPEC = importlib.util.spec_from_file_location("xwear_weight_templates", MODULE_PATH)
wt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wt)

BONES = [
    "J_Bip_C_Hips", "J_Bip_C_Spine", "J_Bip_C_Chest", "J_Bip_C_UpperChest",
    "J_Bip_C_Neck", "J_Bip_C_Head",
    "J_Bip_L_Shoulder", "J_Bip_L_UpperArm", "J_Bip_L_LowerArm", "J_Bip_L_Hand",
    "J_Bip_R_Shoulder", "J_Bip_R_UpperArm", "J_Bip_R_LowerArm", "J_Bip_R_Hand",
    "J_Bip_L_UpperLeg", "J_Bip_L_LowerLeg",
    "J_Bip_R_UpperLeg", "J_Bip_R_LowerLeg",
]


def _scaled_landmarks(scale: float) -> dict[str, tuple[float, float, float]]:
    base = {
        "Hips": (0.0, 0.90, 0.0),
        "Spine": (0.0, 0.96, 0.0),
        "Chest": (0.0, 1.08, 0.0),
        "UpperChest": (0.0, 1.20, 0.0),
        "Neck": (0.0, 1.32, 0.0),
        "Head": (0.0, 1.44, 0.0),
        "LeftShoulder": (0.04, 1.27, 0.0),
        "LeftUpperArm": (0.12, 1.27, 0.0),
        "LeftLowerArm": (0.34, 1.27, 0.0),
        "LeftHand": (0.56, 1.27, 0.0),
        "RightShoulder": (-0.04, 1.27, 0.0),
        "RightUpperArm": (-0.12, 1.27, 0.0),
        "RightLowerArm": (-0.34, 1.27, 0.0),
        "RightHand": (-0.56, 1.27, 0.0),
        "LeftUpperLeg": (0.09, 0.85, 0.0),
        "LeftLowerLeg": (0.09, 0.45, 0.0),
        "RightUpperLeg": (-0.09, 0.85, 0.0),
        "RightLowerLeg": (-0.09, 0.45, 0.0),
    }
    return {k: (v[0] * scale, v[1] * scale, v[2] * scale) for k, v in base.items()}


def test_tops_tpose_weights_scale_invariantly():
    pts_1 = np.array([
        [0.0, 1.08, 0.08],    # torso center
        [0.10, 1.27, 0.0],    # shoulder transition
        [0.34, 1.27, 0.0],    # elbow
        [-0.55, 1.27, 0.0],   # right wrist
        [0.08, 0.84, 0.05],   # lower hem
    ], dtype=np.float64)
    w1 = wt.tops_tpose_weights(pts_1, BONES, _scaled_landmarks(1.0), smooth_iterations=0)
    w2 = wt.tops_tpose_weights(pts_1 * 1.18, BONES, _scaled_landmarks(1.18), smooth_iterations=0)
    assert np.allclose(w1, w2, atol=1e-6)
    assert np.allclose(w1.sum(axis=1), 1.0, atol=1e-6)
    # Wrist vertex has substantial Hand/LowerArm weight; torso center has zero arm weight.
    arm_ids = wt.arm_bone_indices(BONES)
    assert w1[0, arm_ids].sum() == 0.0
    assert w1[3, BONES.index("J_Bip_R_Hand")] > 0.1
    assert w1[4, BONES.index("J_Bip_L_UpperLeg")] > 0.1
    joints, vals = wt.pack_top4_weights(w1)
    assert joints.shape == (5, 4) and np.allclose(vals.sum(axis=1), 1.0, atol=1e-5)


def test_accessory_and_skirt_templates_enforce_zero_arm_weights():
    lm = _scaled_landmarks(1.0)
    pts = np.array([
        [0.05, 0.92, 0.06],
        [0.12, 1.16, 0.05],
        [0.06, 1.32, 0.04],
        [0.09, 0.42, 0.05],
    ], dtype=np.float64)
    arm_ids = wt.arm_bone_indices(BONES)

    w_bag = wt.accessory_torso_weights(pts, BONES, lm, edges=[(0, 1), (1, 2)], smooth_iterations=4)
    assert w_bag[:, arm_ids].sum() == 0.0
    assert np.allclose(w_bag.sum(axis=1), 1.0, atol=1e-6)

    w_wrap = wt.accessory_neck_weights(pts, BONES, lm, is_wrap=True, smooth_iterations=0)
    w_tail = wt.accessory_neck_weights(pts, BONES, lm, is_wrap=False, smooth_iterations=0)
    assert w_wrap[:, arm_ids].sum() == 0.0 and w_tail[:, arm_ids].sum() == 0.0
    assert float(w_wrap[:, BONES.index("J_Bip_C_Neck")].max()) <= 0.3401
    assert float(w_tail[:, BONES.index("J_Bip_C_Neck")].max()) <= 0.1601

    w_head = wt.accessory_head_weights(pts, BONES)
    assert np.all(w_head[:, BONES.index("J_Bip_C_Head")] == 1.0)

    w_skirt = wt.skirt_weights(pts, BONES, lm, include_lower_leg=True, smooth_iterations=0)
    assert w_skirt[:, arm_ids].sum() == 0.0
    assert w_skirt[0, BONES.index("J_Bip_C_Hips")] == pytest.approx(1.0)
    assert w_skirt[3, BONES.index("J_Bip_L_LowerLeg")] > 0.35
    assert np.allclose(w_skirt.sum(axis=1), 1.0, atol=1e-6)
    w_skirt_short = wt.skirt_weights(
        np.array([[0.09, 0.92, 0.0], [0.09, 0.60, 0.0]], dtype=np.float64),
        BONES, lm, smooth_iterations=0,
    )
    assert w_skirt_short[0, BONES.index("J_Bip_C_Hips")] == pytest.approx(1.0)
    assert w_skirt_short[1, BONES.index("J_Bip_L_UpperLeg")] > 0.95


def test_torso_inverse_skin_determinant_guard():
    mats = np.broadcast_to(np.eye(4, dtype=np.float64), (len(BONES), 4, 4)).copy()
    # Small torso idle rotation (~1.7 deg) stays near rigid (det > 0.999) -> passes.
    theta = 0.03
    mats[BONES.index("J_Bip_C_Spine"), :3, :3] = [
        [np.cos(theta), 0, np.sin(theta)],
        [0, 1, 0],
        [-np.sin(theta), 0, np.cos(theta)],
    ]
    w_torso = wt.accessory_torso_weights(np.array([[0.0, 1.05, 0.05]]), BONES, _scaled_landmarks(1.0))
    info = wt.compute_torso_inverse_skin_check(w_torso, mats, min_det=0.995)
    assert info["det_min"] > 0.999

    # Simulated 90-degree arm mix shrinks det(M) below 0.995 -> rejected.
    mats_arm = np.broadcast_to(np.eye(4, dtype=np.float64), (len(BONES), 4, 4)).copy()
    mats_arm[BONES.index("J_Bip_L_UpperArm"), :3, :3] = [
        [0, -1, 0],
        [1, 0, 0],
        [0, 0, 1],
    ]
    w_mix = np.zeros((1, len(BONES)))
    w_mix[0, BONES.index("J_Bip_C_UpperChest")] = 0.5
    w_mix[0, BONES.index("J_Bip_L_UpperArm")] = 0.5
    with pytest.raises(ValueError, match="determinant"):
        wt.compute_torso_inverse_skin_check(w_mix, mats_arm, min_det=0.995)


def test_partitioned_weight_transfer_isolates_torso_and_sleeve():
    lm = _scaled_landmarks(1.0)
    src_pts = np.array([
        [0.0, 1.25, 0.05],
        [0.08, 1.25, 0.05],
        [0.45, 1.27, 0.0],
        [0.52, 1.27, 0.0],
    ], dtype=np.float64)
    src_faces = np.array([[0, 1, 2], [1, 2, 3]], dtype=np.int64)
    src_w = np.zeros((4, len(BONES)))
    src_w[0, BONES.index("J_Bip_C_UpperChest")] = 1.0
    src_w[1, BONES.index("J_Bip_C_UpperChest")] = 0.7
    src_w[1, BONES.index("J_Bip_L_UpperArm")] = 0.3
    src_w[2, BONES.index("J_Bip_L_LowerArm")] = 1.0
    src_w[3, BONES.index("J_Bip_L_Hand")] = 1.0

    dst_collar = np.array([[0.06, 1.26, 0.06]], dtype=np.float64)
    transferred_torso = wt.transfer_weights_partitioned(
        src_pts, src_faces, src_w, dst_collar, BONES, lm, mode="torso_only"
    )
    assert transferred_torso[:, wt.arm_bone_indices(BONES)].sum() == 0.0
    assert transferred_torso[0, BONES.index("J_Bip_C_UpperChest")] == pytest.approx(1.0)

    dst_cuff = np.array([[0.50, 1.27, 0.0]], dtype=np.float64)
    transferred_sleeve = wt.transfer_weights_partitioned(
        src_pts, src_faces, src_w, dst_cuff, BONES, lm, mode="sleeve_only"
    )
    assert transferred_sleeve[0, BONES.index("J_Bip_L_Hand")] > 0.4
    assert transferred_sleeve[0, BONES.index("J_Bip_C_UpperChest")] == 0.0
