"""Linear blend skinning and guarded rest-space corrective shape keys."""

from __future__ import annotations

import numpy as np

from .cloth_drape import _mask, _points
from .weight_inpaint import _skin_data


def skin_matrices(joints, weights, matrices):
    """Blend row-major pose-world times inverse-bind matrices by skin slot."""
    matrices = np.asarray(matrices, dtype=float)
    if (matrices.ndim != 3 or matrices.shape[1:] != (4, 4) or
            not 1 <= len(matrices) <= 65536 or not np.isfinite(matrices).all() or
            not np.allclose(matrices[:, 3], [0, 0, 0, 1])):
        raise ValueError("Expected finite affine skin matrices with shape (J, 4, 4)")
    joints, weights = _skin_data(joints, weights, len(joints), len(matrices))
    blended = np.zeros((len(joints), 3, 4))
    for column in range(4):
        blended += matrices[joints[:, column], :3] * weights[:, column, None, None]
    return blended[:, :, :3], blended[:, :, 3]


def apply_lbs(points, linear, translation):
    return np.einsum("nij,nj->ni", linear, points) + translation


def bake_corrective(pos_bind, pos_target, joints, weights, matrices, *, rig_scale,
                    sigma_floor=0.10, max_delta_ratio=0.12, noise_ratio=1e-5, preserve_mask=None):
    """Return a rest-space morph and its measured forward reconstruction error."""
    rest = _points(pos_bind, "pos_bind")
    target = _points(pos_target, "pos_target")
    if target.shape != rest.shape or len(joints) != len(rest):
        raise ValueError("Corrective poses must preserve the bind mesh topology and vertex order")
    controls = [rig_scale, sigma_floor, max_delta_ratio, noise_ratio]
    if not np.isfinite(controls).all() or min(controls[:3]) <= 0 or noise_ratio < 0:
        raise ValueError("Invalid scale or SVD controls")
    pinned = _mask(preserve_mask, len(rest), "preserve_mask")
    linear, translation = skin_matrices(joints, weights, matrices)
    posed = apply_lbs(rest, linear, translation)
    desired = target - posed
    u, singular, vt = np.linalg.svd(linear)
    coefficients = np.einsum("nji,nj->ni", u, desired) / np.maximum(singular, sigma_floor)
    delta = np.einsum("nji,nj->ni", vt, coefficients)
    lengths = np.linalg.norm(delta, axis=1)
    cap = max_delta_ratio * rig_scale
    delta *= np.minimum(1, cap / np.maximum(lengths, np.finfo(float).tiny))[:, None]
    delta[pinned | (np.linalg.norm(desired, axis=1) <= noise_ratio * rig_scale)] = 0
    delivered = delta.astype(np.float32)
    recon = apply_lbs(rest + delivered, linear, translation)
    error = np.linalg.norm(recon - target, axis=1)
    return {
        "position_delta": delivered,
        "max_error": float(error.max()),
        "rms_error": float(np.sqrt(np.mean(error**2))),
        "svd_guarded_vertices": int((singular.min(axis=1) < sigma_floor).sum()),
        "limited_vertices": int((lengths > cap).sum()),
    }
