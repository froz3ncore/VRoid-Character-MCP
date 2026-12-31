"""Transfer reliable skin weights, then repair the remaining garment by harmonic diffusion."""

from __future__ import annotations

import numpy as np

from .cloth_drape import _edges, _mask, _nearest, _normals, _points, _triangles, _unit


def _skin_data(joints, weights, count, bone_count):
    indices = np.asarray(joints)
    values = np.asarray(weights, dtype=np.float64)
    if (indices.shape != (count, 4) or indices.dtype.kind not in "iu" or
            indices.min() < 0 or indices.max() >= bone_count):
        raise ValueError("joints must be (N, 4) integer indices into the target skin")
    if values.shape != indices.shape or not np.isfinite(values).all() or values.min() < 0:
        raise ValueError("weights must be finite and non-negative, with shape (N, 4)")
    row_sum = values.sum(axis=1, keepdims=True)
    if not np.isfinite(row_sum).all() or np.any(row_sum <= 0):
        raise ValueError("Every vertex must have positive finite weight sum")
    return indices.astype(np.uint16), values / row_sum


def _reachable(count, edges, known):
    neighbors = [[] for _ in range(count)]
    for left, right in edges.tolist():
        neighbors[left].append(right)
        neighbors[right].append(left)
    reached = known.copy()
    queue = np.flatnonzero(known).tolist()
    for vertex in queue:
        for neighbor in neighbors[vertex]:
            if not reached[neighbor]:
                reached[neighbor] = True
                queue.append(neighbor)
    return reached


def _diffuse(values, edges, strength, unknown, max_iterations, tolerance, smooth_iterations):
    """Solve the edge-weighted Dirichlet problem with Jacobi-preconditioned CG."""
    a, b = np.concatenate((edges, edges[:, ::-1])).T
    edge_weight = np.tile(strength, 2)
    degree = np.bincount(a, weights=edge_weight, minlength=len(values))
    inverse_diag = 1.0 / degree[unknown, None]

    def neighbor_sum(data):
        result = np.zeros_like(data)
        np.add.at(result, a, edge_weight[:, None] * data[b])
        return result

    values[unknown] = 0
    rhs = neighbor_sum(values)[unknown]
    solution = np.zeros_like(rhs)
    trial = np.zeros_like(values)
    residual = rhs.copy()
    direction = residual * inverse_diag
    energy = np.sum(residual * direction, axis=0)
    threshold = tolerance * np.maximum(np.linalg.norm(rhs, axis=0), 1e-30)
    for iteration in range(max_iterations + 1):
        active = np.linalg.norm(residual, axis=0) > threshold
        if not active.any():
            break
        if iteration == max_iterations:
            raise ValueError("Laplacian weight repair did not converge")
        direction[:, ~active] = 0
        trial[unknown] = direction
        applied = degree[unknown, None] * direction - neighbor_sum(trial)[unknown]
        curvature = np.sum(direction * applied, axis=0)
        if np.any(curvature[active] <= 0):
            raise ValueError("Laplacian weight repair encountered a singular system")
        step = np.divide(energy, curvature, out=np.zeros_like(energy), where=active)
        solution += direction * step
        residual -= applied * step
        preconditioned = residual * inverse_diag
        new_energy = np.sum(residual * preconditioned, axis=0)
        ratio = np.divide(new_energy, energy, out=np.zeros_like(energy), where=active)
        direction = preconditioned + direction * ratio
        energy = new_energy
    values[unknown] = solution
    for _ in range(smooth_iterations):
        values[unknown] = 0.65 * values[unknown] + 0.35 * neighbor_sum(values)[unknown] * inverse_diag
    return iteration, float(np.linalg.norm(residual, axis=0).max())


def inpaint_garment_weights(
    cloth_pos, cloth_faces, orig_joints, orig_weights, n_bones, *, rig_scale,
    body_pos=None, body_normals=None, body_joints=None, body_weights=None,
    inpaint_mask=None, preserve_mask=None, weld_groups=None,
    max_distance_ratio=0.018, max_normal_angle_deg=58.0, weld_ratio=0.00006,
    smooth_iterations=2, max_iterations=1000, tolerance=1e-8,
):
    """Repair four-influence skinning in the target rig's rest frame.

    Distances are fractions of rig_scale, a length measured on the target skeleton.
    Known anchors come from the body transfer, or from outside inpaint_mask in
    repair-only mode. Unanchored shells retain their original skinning and are reported.
    """
    points = _points(cloth_pos, "cloth_pos")
    faces = _triangles(cloth_faces, len(points))
    if not isinstance(n_bones, int) or not 1 <= n_bones <= 65536:
        raise ValueError("n_bones must be in 1..65536")
    controls = np.asarray([rig_scale, weld_ratio, max_distance_ratio, tolerance, max_normal_angle_deg])
    if (not np.isfinite(controls).all() or np.any(controls[:4] <= 0) or
            not 0 < max_normal_angle_deg < 90 or max_iterations < 1 or smooth_iterations < 0):
        raise ValueError("Invalid weight repair controls")

    original = _skin_data(orig_joints, orig_weights, len(points), n_bones)
    has_body = all(item is not None for item in (body_pos, body_normals, body_joints, body_weights))
    if not has_body and (inpaint_mask is None or any(
        item is not None for item in (body_pos, body_normals, body_joints, body_weights)
    )):
        raise ValueError("Provide all body arrays, or an inpaint_mask with no body arrays")
    repair = _mask(inpaint_mask, len(points), "inpaint_mask")
    preserve = _mask(preserve_mask, len(points), "preserve_mask")

    weld_distance = rig_scale * weld_ratio
    quantized = np.rint((points - points[0]) / weld_distance)
    if not np.isfinite(quantized).all() or np.max(np.abs(quantized)) >= 2**53:
        raise ValueError("Weld scale is too small for the garment coordinates")
    quantized = quantized.astype(np.int64)
    if weld_groups is not None:
        groups = np.asarray(weld_groups)
        if groups.shape != (len(points),) or groups.dtype.kind not in "iu":
            raise ValueError("weld_groups must be one integer per vertex")
        _, groups = np.unique(groups, return_inverse=True)
        quantized = np.column_stack((quantized, groups))
    _, representatives, inverse, counts = np.unique(
        quantized, axis=0, return_index=True, return_inverse=True, return_counts=True,
    )
    weld_points = points[representatives]
    repair_welded = np.zeros(len(weld_points), dtype=bool)
    np.logical_or.at(repair_welded, inverse, repair)
    pinned_welded = np.zeros(len(weld_points), dtype=bool)
    np.logical_or.at(pinned_welded, inverse, preserve)
    welded_faces = inverse[faces]
    edges = _edges(welded_faces)

    if has_body:
        body = _points(body_pos, "body_pos")
        normals = _unit(_points(body_normals, "body_normals"))
        if normals.shape != body.shape:
            raise ValueError("body_normals must match body_pos")
        body_skin = _skin_data(body_joints, body_weights, len(body), n_bones)
        distance_limit = max_distance_ratio * rig_scale
        hit, distance = _nearest(weld_points, body, max_distance=distance_limit)
        alignment = np.einsum("ij,ij->i", _normals(weld_points, welded_faces), normals[hit])
        matched = (distance <= distance_limit) & (alignment >= np.cos(np.deg2rad(max_normal_angle_deg)))
        matched &= ~repair_welded & ~pinned_welded
    else:
        matched = np.zeros(len(weld_points), dtype=bool)

    known = (matched if has_body else ~repair_welded) | pinned_welded
    reachable = _reachable(len(weld_points), edges, known)
    unknown = reachable & ~known
    active_bones = np.unique(original[0][original[1] > 0])
    if matched.any():
        hit_joints, hit_weights = (array[hit[matched]] for array in body_skin)
        active_bones = np.union1d(active_bones, hit_joints[hit_weights > 0])

    values = np.zeros((len(weld_points), len(active_bones)), dtype=np.float64)
    # A preserved seam weight becomes the anchor for its welded copies. Other
    # originals on that seam do not dilute the protected influence.
    seed = ~pinned_welded[inverse] | preserve
    seed_counts = np.bincount(inverse[seed], minlength=len(weld_points))
    indices, weights = (array[seed] for array in original)
    rows, columns = np.nonzero(weights)
    np.add.at(values, (inverse[seed][rows], np.searchsorted(active_bones, indices[rows, columns])),
              weights[rows, columns] / seed_counts[inverse[seed][rows]])
    if matched.any():
        values[matched] = 0.0
        rows, columns = np.nonzero(hit_weights)
        np.add.at(values, (np.flatnonzero(matched)[rows], np.searchsorted(active_bones, hit_joints[rows, columns])),
                  hit_weights[rows, columns])

    steps, residual = 0, 0.0
    if unknown.any():
        lengths = np.linalg.norm(weld_points[edges[:, 0]] - weld_points[edges[:, 1]], axis=1)
        strength = weld_distance / np.maximum(lengths, weld_distance)
        steps, residual = _diffuse(values, edges, strength, unknown, max_iterations, tolerance, smooth_iterations)

    # Keep fully protected and unsupported vertices byte-compatible after the
    # same weight normalization used by the VRM packer.
    joints_out, weights_out = original[0].copy(), original[1].astype(np.float32)
    modified = reachable[inverse] & ~preserve
    source = inverse[modified]
    top = np.argsort(-values, axis=1, kind="stable")[source, :4]
    best = np.maximum(np.take_along_axis(values[source], top, axis=1), 0)
    width = top.shape[1]
    joints_out[modified] = 0
    weights_out[modified] = 0
    joints_out[modified, :width] = np.where(best > 0, active_bones[top], 0)
    weights_out[modified, :width] = best / best.sum(axis=1, keepdims=True)
    return {
        "joints": joints_out,
        "weights": weights_out,
        "matched_vertices": int(matched[inverse].sum()),
        "repaired_vertices": int(unknown[inverse].sum()),
        "unanchored_vertices": int((~reachable[inverse]).sum()),
        "welded_vertices": len(weld_points),
        "solver_iterations": steps,
        "solver_residual": residual,
    }
