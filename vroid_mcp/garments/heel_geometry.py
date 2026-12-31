"""Foot/ToeBase posture, exact inverse skinning and presubdivision shoe checks."""

from __future__ import annotations

import numpy as np

from .cloth_drape import _mask, _points, _triangles
from .skin_deform import apply_lbs, skin_matrices


def _rotation(axis, angle):
    x, y, z = axis
    skew = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(angle) * skew + (1 - np.cos(angle)) * (skew @ skew)


def heel_bone_transforms(foot_origin, toe_origin, heel_degrees=30, toe_degrees=None):
    """Return rest-to-posed Foot and ToeBase affine transforms in upright glTF axes."""
    foot, toe = _points([foot_origin, toe_origin], "Foot and ToeBase origins")
    toe_degrees = heel_degrees if toe_degrees is None else toe_degrees
    if not np.isfinite([heel_degrees, toe_degrees]).all() or not (0 <= heel_degrees < 90 and 0 <= toe_degrees < 90):
        raise ValueError("Foot and ToeBase angles must lie in [0, 90) degrees")
    forward = (toe - foot) * [1, 0, 1]
    length = np.linalg.norm(forward)
    if length <= 1e-9:
        raise ValueError("Foot and ToeBase must have distinct ground-plane origins")
    axis = np.cross([0, 1, 0], forward / length)
    foot_rotation = _rotation(axis, np.deg2rad(heel_degrees))
    toe_rotation = foot_rotation @ _rotation(axis, -np.deg2rad(toe_degrees))
    posed_toe = foot + foot_rotation @ (toe - foot)
    transforms = np.repeat(np.eye(4)[None], 2, axis=0)
    transforms[:, :3, :3] = [foot_rotation, toe_rotation]
    transforms[0, :3, 3] = foot - foot_rotation @ foot
    transforms[1, :3, 3] = posed_toe - toe_rotation @ toe
    return transforms


def inverse_heel_shell(posed_vertices, joints, weights, foot_toe_transforms):
    """Map a sculpted shell in plantar flexion to bind pose, checking the forward result."""
    target = _points(posed_vertices, "posed_vertices")
    if len(joints) != len(target) or np.shape(foot_toe_transforms) != (2, 4, 4):
        raise ValueError("Use one weight row per vertex and local slots 0=Foot, 1=ToeBase")
    linear, translation = skin_matrices(joints, weights, foot_toe_transforms)
    if np.any(np.linalg.svd(linear, compute_uv=False)[:, -1] < 0.25):
        raise ValueError("Heel skin has an ill-conditioned blend")
    bind = np.linalg.solve(linear, (target - translation)[..., None])[..., 0]
    error = np.linalg.norm(apply_lbs(bind, linear, translation) - target, axis=1)
    return {"pos_bind": bind, "max_reconstruction_error": float(error.max())}


def _ease(value):
    t = np.clip(value, 0, 1)
    return t**3 * (10 - 15 * t + 6 * t**2)


def measure_shoe_envelope(pos, coordinates, directions, foot_pos, foot_coordinates, *, clearance, search_width=0.12):
    """Measure outward deficits against nearby posed foot samples in the same 2D shoe coordinates."""
    shell = _points(pos, "pos")
    uv = _points(coordinates, "coordinates", 2)
    outward = _points(directions, "directions")
    foot = _points(foot_pos, "foot_pos")
    foot_uv = _points(foot_coordinates, "foot_coordinates", 2)
    if (uv.shape[0] != len(shell) or outward.shape != shell.shape or len(foot_uv) != len(foot) or
            not np.allclose(np.linalg.norm(outward, axis=1), 1.0) or
            not np.isfinite([clearance, search_width]).all() or clearance < 0 or search_width <= 0):
        raise ValueError("Invalid shoe envelope coordinates, directions or measurement limits")
    seen = np.zeros(len(shell), dtype=bool)
    deficit = np.zeros(len(shell))
    for start in range(0, len(shell), 256):
        stop = min(start + 256, len(shell))
        relative_uv = uv[start:stop, None] - foot_uv
        matches = np.einsum("ijk,ijk->ij", relative_uv, relative_uv) <= search_width**2
        support = np.where(matches, outward[start:stop] @ foot.T, -np.inf).max(axis=1)
        surface = np.einsum("ij,ij->i", outward[start:stop], shell[start:stop])
        seen[start:stop] = matches.any(axis=1)
        deficit[start:stop] = np.maximum(support - surface + clearance, 0)
    return {"deficit": deficit, "sampled": seen}


def protect_before_subsurf(pos, coordinates, clearance, directions, rim_mask, *, width=0.15, rim_falloff=0.10):
    """Spread bounded outward sizing corrections in 2D, preserving the opening rim.

    Supply signed penetration/clearance deficits measured in the posed shoe, using
    matched 2D coordinates and direction for paired inner/outer shell vertices.
    """
    points = _points(pos, "pos")
    uv = _points(coordinates, "coordinates", 2)
    vec = _points(directions, "directions")
    required = np.asarray(clearance, dtype=float)
    rim = _mask(rim_mask, len(points), "rim_mask")
    if (uv.shape[0] != len(points) or vec.shape != points.shape or required.shape != (len(points),)
            or not np.isfinite(required).all() or not np.isfinite([width, rim_falloff]).all()
            or min(width, rim_falloff) <= 0 or not np.any(rim)):
        raise ValueError("Supply one deficit and direction per shoe vertex and a non-empty rim")
    length = np.linalg.norm(vec, axis=1)
    if not np.allclose(length, 1.0):
        raise ValueError("Envelope displacement directions must be unit vectors")
    deficit = np.maximum(required, 0)
    source = (deficit > 0) & ~rim
    offsets = np.zeros(len(points))
    max_push = float(deficit[source].max()) if source.any() else 0.0
    strength = deficit[source] / max_push if max_push else np.empty(0)
    for start in range(0, len(points), 256):
        panel = uv[start:start + 256]
        distance = np.linalg.norm(panel[:, None] - uv[source], axis=2)
        rim_distance = np.linalg.norm(panel[:, None] - uv[rim], axis=2)
        # Combine compact C2 influences without exceeding the measured maximum.
        influence = _ease(1 - distance / width) * strength
        envelope = max_push * (1 - np.prod(1 - influence, axis=1))
        offsets[start:start + len(panel)] = envelope * np.prod(_ease(rim_distance / rim_falloff), axis=1)
    offsets[rim] = 0
    return {"positions": points + vec * offsets[:, None], "offsets": offsets,
            "unresolved_deficit": np.maximum(deficit - offsets, 0)}


def enclosed_foot_faces(foot_pos, foot_faces, cavity_pos, cavity_faces, *, eligible):
    """Return eligible foot faces wholly inside a consistently wound, closed cavity."""
    foot = _points(foot_pos, "foot_pos")
    foot_faces = _triangles(foot_faces, len(foot))
    cavity = _points(cavity_pos, "cavity_pos")
    faces = _triangles(cavity_faces, len(cavity))
    candidate = _mask(eligible, len(foot_faces), "eligible")
    directed = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    undirected, edges, count = np.unique(np.sort(directed, axis=1), return_inverse=True, return_counts=True, axis=0)
    signs = np.bincount(edges, weights=np.where(directed[:, 0] < directed[:, 1], 1, -1))
    if np.any(count != 2) or np.any(signs != 0) or np.any(undirected[:, 0] == undirected[:, 1]):
        raise ValueError("Provide a closed consistently wound shoe cavity")
    extent = cavity.max(axis=0) - cavity.min(axis=0)
    padding = max(float(extent.max()) * 1e-6, 1e-10)
    inside_box = np.all((foot > cavity.min(axis=0) + padding) & (foot < cavity.max(axis=0) - padding), axis=1)
    inside = np.zeros(len(foot), dtype=bool)
    vertices = np.unique(foot_faces[candidate])
    triangles = cavity[faces]
    for index in vertices[inside_box[vertices]]:
        a, b, c = (triangles - foot[index]).transpose(1, 0, 2)
        la, lb, lc = (np.linalg.norm(component, axis=1) for component in (a, b, c))
        numerator = np.einsum("ni,ni->n", a, np.cross(b, c))
        denominator = la * lb * lc + np.einsum("ni,ni->n", a, b) * lc
        denominator += np.einsum("ni,ni->n", b, c) * la + np.einsum("ni,ni->n", c, a) * lb
        winding = abs(np.arctan2(numerator, denominator).sum()) / (2 * np.pi)
        inside[index] = abs(winding - 1.0) < 1e-5
    # A concave cavity can wrap around three inside vertices of one triangle.
    # Exclude every triangle whose AABB could touch a cavity triangle.
    lower, upper = triangles.min(axis=1), triangles.max(axis=1)
    enclosed = []
    for index in np.flatnonzero(candidate & inside[foot_faces].all(axis=1)):
        triangle = foot[foot_faces[index]]
        overlap = (upper >= triangle.min(axis=0) - padding) & (lower <= triangle.max(axis=0) + padding)
        if not overlap.all(axis=1).any():
            enclosed.append(index)
    return np.asarray(enclosed, dtype=int)
