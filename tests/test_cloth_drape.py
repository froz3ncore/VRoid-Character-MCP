"""Synthetic regressions for offline drape projection and skin weight repair."""

import numpy as np
import pytest

from vroid_mcp.garments.cloth_drape import (
    barycentric_project_uv_to_3d,
    depenetrate_from_body,
    preserve_edge_lengths,
    taubin_smooth,
)
from vroid_mcp.garments.weight_inpaint import inpaint_garment_weights


def _skin(bones):
    indices = np.zeros((len(bones), 4), dtype=int)
    weights = np.zeros_like(indices, dtype=float)
    indices[:, 0] = bones
    weights[:, 0] = 1
    return indices, weights


def _plane():
    return np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0.0]]), [[0, 1, 2], [0, 2, 3]]


def test_weight_inpaint_uses_anchors_and_reports_unsupported_shell():
    pos = np.array([[-1, 0, 0], [0, 1, 0], [1, 0, 0], [0, -1, 0],
                    [0, 1, 0], [3, 0, 0], [4, 0, 0], [3, 1, 0]])
    faces = [[0, 3, 1], [4, 3, 2], [5, 6, 7]]
    joints, weights = _skin([0, 1, 2, 2, 1, 1, 1, 1])
    fixed = np.array([True, False, True, False, False, False, False, False])
    result = inpaint_garment_weights(
        pos, faces, joints, weights, 3, rig_scale=2, preserve_mask=fixed,
        inpaint_mask=~fixed, smooth_iterations=0,
    )
    assert result["unanchored_vertices"] == 3
    assert result["repaired_vertices"] == 3
    assert result["welded_vertices"] == 7
    assert np.array_equal(result["joints"][1], result["joints"][4])
    assert set(result["joints"][1, :2]) == {0, 2}
    assert np.allclose(result["weights"][1, :2], [0.5, 0.5])
    assert np.allclose(result["weights"].sum(axis=1), 1)
    assert np.array_equal(result["joints"][fixed], joints[fixed])
    assert np.array_equal(result["joints"][5:], joints[5:])


def test_weight_transfer_rejects_opposed_normals_and_preserves_weights():
    pos, faces = _plane()
    joints, weights = _skin([2, 2, 2, 2])
    body_joints, body_weights = _skin([0, 1, 0, 2])
    fixed = np.array([False, False, False, True])
    normals = [[0, 0, 1], [0, 0, -1], [0, 0, 1], [0, 0, 1]]
    result = inpaint_garment_weights(
        pos, faces, joints, weights, 3, rig_scale=2, preserve_mask=fixed,
        body_pos=pos, body_normals=normals, body_joints=body_joints, body_weights=body_weights,
    )
    assert result["matched_vertices"] == 2
    assert result["repaired_vertices"] == 1
    assert result["joints"][:, 0].tolist() == [0, 0, 0, 2]
    assert np.all(result["weights"][:, 0] == 1)


def test_uv_projection_respects_actual_panel_and_refuses_ambiguous_overlap():
    pos, faces = _plane()
    pos[:, 2] = pos[:, 0] + 2 * pos[:, 1]
    uv = pos[:, :2]
    query = [[0.5, 0.5], [0.1, 0.8]]
    assert np.allclose(barycentric_project_uv_to_3d(query, uv, faces, pos), [[0.5, 0.5, 1.5], [0.1, 0.8, 1.7]])
    with pytest.raises(ValueError, match="outside"):
        barycentric_project_uv_to_3d([[1.2, 0.2]], uv, faces, pos)
    with pytest.raises(ValueError, match="overlapping"):
        barycentric_project_uv_to_3d(query, np.r_[uv, uv], np.r_[faces, np.asarray(faces) + 4],
                                     np.r_[pos, pos + [0, 0, 1]])


def test_refinement_preserves_pins_and_only_pushes_nearby_same_facing_points():
    pos, faces = _plane()
    pins = np.array([True, False, False, False])
    noisy = pos.copy()
    noisy[2, 2] = 0.1
    smooth = taubin_smooth(noisy, faces, pin_mask=pins)
    assert np.array_equal(smooth[0], noisy[0])
    assert abs(smooth[2, 2] - smooth[1, 2]) < abs(noisy[2, 2] - noisy[1, 2])
    stretched = pos.copy()
    stretched[1, 0] = 1.3
    corrected = preserve_edge_lengths(stretched, pos, faces, pin_mask=pins)
    assert np.array_equal(corrected[0], pos[0])
    assert abs(corrected[1, 0] - 1) < abs(stretched[1, 0] - 1)
    sunk = pos - [0, 0, 0.004]
    normals = [[0, 0, 1], [0, 0, 1], [0, 0, -1], [0, 0, 1]]
    restored = depenetrate_from_body(sunk, faces, pos, normals, rig_scale=1, pin_mask=pins)
    assert np.allclose(restored[:, 2], [-0.004, 0.0015, -0.004, 0.0015])
