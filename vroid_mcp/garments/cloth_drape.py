"""Array-based garment drape refinement and per-panel UV projection."""

from __future__ import annotations

import numpy as np


def _points(data, label, dimensions=3):
    values = np.asarray(data, dtype=np.float64)
    if values.ndim != 2 or values.shape[1] != dimensions or len(values) == 0 or not np.isfinite(values).all():
        raise ValueError(f"{label} must be a non-empty finite (N, {dimensions}) array")
    return values


def _triangles(data, vertex_count):
    faces = np.asarray(data)
    if (faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0 or
            faces.dtype.kind not in "iu" or faces.min() < 0 or faces.max() >= vertex_count):
        raise ValueError("faces must be a non-empty (M, 3) integer array with valid vertex indices")
    return faces.astype(np.intp)


def _mask(data, size, label):
    mask = np.zeros(size, dtype=bool) if data is None else np.asarray(data)
    if mask.shape != (size,) or mask.dtype.kind != "b":
        raise ValueError(f"{label} must be a boolean vector matching the vertices")
    return mask


def _edges(faces):
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    return np.unique(edges[edges[:, 0] != edges[:, 1]], axis=0)


def _unit(vectors):
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.divide(vectors, lengths, out=np.zeros_like(vectors), where=lengths > 0)


def _normals(points, faces):
    cross = np.cross(points[faces[:, 1]] - points[faces[:, 0]],
                     points[faces[:, 2]] - points[faces[:, 0]])
    normals = np.zeros_like(points)
    for corner in faces.T:
        np.add.at(normals, corner, cross)
    return _unit(normals)


def _nearest(points, reference, *, max_distance=np.inf):
    """Use exact distances with bounded scratch memory."""
    nearest = np.zeros(len(points), dtype=np.intp)
    distances = np.full(len(points), np.inf)
    for start in range(0, len(points), 256):
        query = points[start:start + 256]
        best = distances[start:start + len(query)]
        indices = nearest[start:start + len(query)]
        # A bounding box rejects reference blocks too far from this query batch.
        lower = query.min(axis=0) - max_distance
        upper = query.max(axis=0) + max_distance
        candidates = np.flatnonzero(np.all((reference >= lower) & (reference <= upper), axis=1))
        rows = np.arange(len(query))
        for ref_start in range(0, len(candidates), 2048):
            selected = candidates[ref_start:ref_start + 2048]
            offset = query[:, None, :] - reference[selected]
            squared = np.einsum("ijk,ijk->ij", offset, offset)
            local = squared.argmin(axis=1)
            closer = squared[rows, local] < best
            best[closer] = squared[rows[closer], local[closer]]
            indices[closer] = selected[local[closer]]
    return nearest, np.sqrt(distances)


def taubin_smooth(pos, faces, *, lam=0.5, mu=-0.53, iterations=5, pin_mask=None):
    """Filter high-frequency folds while reducing the shrinkage of repeated averaging."""
    points = _points(pos, "pos").copy()
    edges = _edges(_triangles(faces, len(points)))
    pinned = _mask(pin_mask, len(points), "pin_mask")
    if not 0 < lam <= 1 or not -1 <= mu < 0 or iterations < 0:
        raise ValueError("Invalid Taubin smoothing coefficients or iteration count")
    a, b = np.concatenate((edges, edges[:, ::-1])).T
    degree = np.bincount(a, minlength=len(points))
    mobile = ~pinned & (degree > 0)
    for _ in range(iterations):
        for coefficient in (lam, mu):
            centers = np.zeros_like(points)
            np.add.at(centers, a, points[b])
            delta = centers[mobile] / degree[mobile, None] - points[mobile]
            points[mobile] += coefficient * delta
    return points


def preserve_edge_lengths(pos, rest_pos, faces, *, stiffness=0.45, iterations=8, pin_mask=None):
    """Relax edge lengths toward their rest values with exact pin preservation."""
    points = _points(pos, "pos").copy()
    rest = _points(rest_pos, "rest_pos")
    if rest.shape != points.shape or not 0 <= stiffness <= 1 or iterations < 0:
        raise ValueError("Invalid rest positions, stiffness, or iteration count")
    a, b = _edges(_triangles(faces, len(points))).T
    mobile = (~_mask(pin_mask, len(points), "pin_mask")).astype(float)
    constraint_mass = np.maximum(1, mobile[a] + mobile[b])
    rest_length = np.linalg.norm(rest[b] - rest[a], axis=1)
    degree = np.maximum(1, np.bincount(np.r_[a, b], minlength=len(points)))
    for _ in range(iterations):
        edge = points[b] - points[a]
        length = np.linalg.norm(edge, axis=1)
        correction = stiffness * (length - rest_length) / constraint_mass
        delta = np.zeros_like(points)
        movement = correction[:, None] * _unit(edge)
        np.add.at(delta, a, movement)
        np.add.at(delta, b, -movement)
        points += delta * (mobile / degree)[:, None]
    return points


def depenetrate_from_body(pos, faces, body_pos, body_normals, *, rig_scale,
                          clearance_ratio=0.0015, search_ratio=0.025, max_push_ratio=0.005,
                          min_normal_dot=0.25, iterations=3, pin_mask=None):
    """Push nearby same-facing points against the sampled body's outward tangent planes."""
    points = _points(pos, "pos").copy()
    triangles = _triangles(faces, len(points))
    body = _points(body_pos, "body_pos")
    normals = _unit(_points(body_normals, "body_normals"))
    distances = np.asarray([rig_scale, clearance_ratio, search_ratio, max_push_ratio], dtype=float)
    if (normals.shape != body.shape or not np.isfinite(distances).all() or
            distances.min() <= 0 or clearance_ratio >= search_ratio or
            not 0 <= min_normal_dot <= 1 or iterations < 0):
        raise ValueError("Invalid drape collision parameters")
    pinned = _mask(pin_mask, len(points), "pin_mask")
    for _ in range(iterations):
        nearest, distance = _nearest(points, body, max_distance=search_ratio * rig_scale)
        normal = normals[nearest]
        same_side = np.einsum("ij,ij->i", _normals(points, triangles), normal) >= min_normal_dot
        signed_distance = np.einsum("ij,ij->i", points - body[nearest], normal)
        push = np.clip(clearance_ratio * rig_scale - signed_distance, 0, max_push_ratio * rig_scale)
        move = same_side & (distance <= search_ratio * rig_scale) & ~pinned
        points[move] += push[move, None] * normal[move]
    return points


def barycentric_project_uv_to_3d(low_uv, high_uv, high_faces, high_pos):
    """Map one non-overlapping UV panel to its solved 3D mesh without changing low-poly topology."""
    queries = _points(low_uv, "low_uv", 2)
    uv = _points(high_uv, "high_uv", 2)
    pos = _points(high_pos, "high_pos")
    if len(uv) != len(pos):
        raise ValueError("high_uv and high_pos must have the same vertex count")
    faces = _triangles(high_faces, len(uv))
    corners = uv[faces]
    edge1, edge2 = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    determinant = edge1[:, 0] * edge2[:, 1] - edge1[:, 1] * edge2[:, 0]
    lower, upper = corners.min(axis=1), corners.max(axis=1)
    tolerance = 1e-8
    position_tolerance = tolerance * max(1.0, np.ptp(pos, axis=0).max())
    projected = np.empty((len(queries), 3))
    for index, query in enumerate(queries):
        candidates = np.flatnonzero(np.all((query >= lower - tolerance) & (query <= upper + tolerance), axis=1))
        candidates = candidates[np.abs(determinant[candidates]) > np.finfo(float).eps]
        offset = query - corners[candidates, 0]
        a, b = edge1[candidates], edge2[candidates]
        u = (offset[:, 0] * b[:, 1] - offset[:, 1] * b[:, 0]) / determinant[candidates]
        v = (a[:, 0] * offset[:, 1] - a[:, 1] * offset[:, 0]) / determinant[candidates]
        weights = np.column_stack((1 - u - v, u, v))
        inside = np.all(weights >= -tolerance, axis=1)
        if not inside.any():
            raise ValueError(f"Low-poly UV vertex {index} falls outside the solved panel")
        hits = np.einsum("ij,ijk->ik", weights[inside], pos[faces[candidates[inside]]])
        if not np.allclose(hits, hits[0], rtol=0, atol=position_tolerance):
            raise ValueError(f"Low-poly UV vertex {index} maps to overlapping panel surfaces")
        projected[index] = hits[0]
    return projected
