"""Scale-independent garment spring and skin plans for the offline VRM packer.

Coordinates are upright glTF coordinates. Landmarks can come from
weight_templates.landmarks_from_armature. Bone names are the actual skin slots.
"""

from __future__ import annotations

import math
import numpy as np


def _ease(values):
    t = np.clip(values, 0, 1)
    return t**3 * (10 + t * (-15 + 6 * t))


def _geometry(pos, joints, weights, names, landmarks, prefix):
    points = np.asarray(pos, dtype=float)
    joints = np.asarray(joints)
    weights = np.asarray(weights, dtype=float)
    if points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.isfinite(points).all():
        raise ValueError("Expected a finite (N, 3) garment mesh")
    if (not isinstance(prefix, str) or not prefix.strip() or
            any(name.startswith(prefix + "_") for name in names)):
        raise ValueError("Use a new non-empty garment bone prefix")
    if (not names or len(set(names)) != len(names) or joints.shape != (len(points), 4) or
            joints.dtype.kind not in "iu" or joints.min() < 0 or joints.max() >= len(names) or
            weights.shape != joints.shape or not np.isfinite(weights).all() or np.any(weights < 0)):
        raise ValueError("Invalid skin slots or four-channel weights")
    sums = weights.sum(axis=1, keepdims=True)
    if not np.isfinite(sums).all() or np.any(sums <= 0):
        raise ValueError("Each vertex requires positive weights")
    hips = np.asarray(landmarks["Hips"], dtype=float)
    chest = np.asarray(landmarks["UpperChest"], dtype=float)
    scale = float(chest[1] - hips[1])
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Expected upright Hips and UpperChest landmarks")
    return (points - hips) / scale, joints, weights / sums, hips, scale


def _sample(points, heights, quantile):
    """Sample the outward cloth surface around evenly spaced chain heights."""
    chain = []
    for height in heights:
        distance = np.abs(points[:, 1] - height)
        limit = min(len(points) - 1, max(2, len(points) // 10 - 1))
        near = points[distance <= np.partition(distance, limit)[limit] + 1e-9]
        radius = np.linalg.norm(near[:, [0, 2]], axis=1)
        outer = near[radius >= np.percentile(radius, quantile) - 1e-9]
        horizontal = np.median(outer[:, [0, 2]], axis=0)
        chain.append([horizontal[0], height, horizontal[1]])
    return np.asarray(chain)


def _assemble(points, joints, weights, origin, scale, bone_names, prefix, chains, distribution,
              parent_names, anchors, collider_groups, hit_radius_scale, radius_ratio):
    if len(bone_names) + sum(map(len, chains)) > 65536:
        raise ValueError("Garment spring slots exceed uint16")
    if any(parent not in bone_names for parent in parent_names):
        raise ValueError("Spring chain parent must be in the target skin")
    if not math.isfinite(radius_ratio) or radius_ratio < 0:
        raise ValueError("Invalid hit radius ratio")
    settings = (collider_groups or {}, hit_radius_scale or {})
    if any(not isinstance(setting, dict) or any(type(key) is not int or not 0 <= key < len(chains)
                                               for key in setting) for setting in settings):
        raise ValueError("Per-chain settings must be keyed by chain index")
    output_joints = joints.astype(np.uint16, copy=True)
    output_weights = weights.astype(np.float32, copy=True)
    extra_bones, spring_chains, moves = [], [], []
    for index, (chain, parent, anchor) in enumerate(zip(chains, parent_names, anchors)):
        name = f"{prefix}_{index:02d}"
        radius_scale = settings[1].get(index, 1.0)
        if not math.isfinite(radius_scale) or radius_scale < 0:
            raise ValueError("Invalid per-chain hit radius scale")
        group = settings[0].get(index, ())
        spring = {"name": name, "joints": [], "collider_groups": list(group)}
        first_slot = len(bone_names) + len(extra_bones)
        for step, point in enumerate(chain):
            bone = f"{name}_{step:02d}"
            extra_bones.append({"name": bone, "parent": parent, "global_origin": (origin + scale * point).tolist()})
            spring["joints"].append({"bone": bone, "hitRadius": scale * radius_ratio * radius_scale,
                                     "stiffness": 0.65, "dragForce": 0.5, "gravityPower": 0.12,
                                     "gravityDir": [0, -1, 0]})
            parent = bone
        spring_chains.append(spring)
        selected = np.flatnonzero(distribution[:, index] > 0)
        activation = _ease((anchor - points[selected, 1]) / max(anchor - chain[0, 1], 1e-9))
        blend = distribution[selected, index] * activation
        coordinates = np.interp(-points[selected, 1], -chain[:, 1], np.arange(len(chain)))
        low = np.minimum(coordinates.astype(int), len(chain) - 2)
        fraction = coordinates - low
        moves.append((selected, blend, low + first_slot, fraction))
    # Each vertex combines at most two neighbouring chains and two adjacent
    # joints per chain. Fold duplicate original joint slots before top-4.
    contributions = [dict() for _ in points]
    totals = np.zeros(len(points))
    for selected, blend, low, fraction in moves:
        totals[selected] += blend
        for vertex, strength, slot, mix in zip(selected.tolist(), blend, low, fraction):
            if strength > 0:
                contribution = contributions[vertex]
                contribution[slot] = strength * (1 - mix)
                contribution[slot + 1] = strength * mix
    for vertex in np.flatnonzero(totals > 1e-10):
        row = contributions[vertex]
        for slot, weight in zip(joints[vertex], weights[vertex]):
            row[int(slot)] = row.get(int(slot), 0) + (1 - min(1, totals[vertex])) * weight
        ranked = sorted(((slot, w) for slot, w in row.items() if w > 1e-10), key=lambda pair: (-pair[1], pair[0]))[:4]
        output_joints[vertex] = output_weights[vertex] = 0
        slots, values = zip(*ranked)
        output_joints[vertex, :len(slots)] = slots
        output_weights[vertex, :len(values)] = np.asarray(values) / sum(values)
    return {"extra_bones": extra_bones, "spring_chains": spring_chains,
            "joints": output_joints, "weights": output_weights}


def apply_skirt_ring_springs(pos, joints, weights, bone_names, landmarks, bone_roles, *, bone_prefix,
                             chain_count=8, joint_count=4, mode="hybrid_leg", vertex_mask=None,
                             per_chain_collider_group_ids=None, per_chain_hit_radius_scale=None,
                             radius_ratio=0.03):
    """Fit a closed ring. Left/right quadrants follow upper legs in hybrid mode."""
    rig = _geometry(pos, joints, weights, bone_names, landmarks, bone_prefix)
    points, _, _, hips, scale = rig
    if chain_count < 4 or chain_count % 4 or not 2 <= joint_count <= 8 or mode not in ("hips", "hybrid_leg"):
        raise ValueError("A ring requires a multiple of four chains, 2..8 joints, and a valid mode")
    active = np.ones(len(points), dtype=bool) if vertex_mask is None else np.asarray(vertex_mask)
    if active.shape != (len(points),) or active.dtype.kind != "b" or not active.any():
        raise ValueError("vertex_mask must select the skirt shell")
    leg_left = np.asarray(landmarks["LeftUpperLeg"], dtype=float)
    leg_right = np.asarray(landmarks["RightUpperLeg"], dtype=float)
    left_sign = float(np.sign(leg_left[0] - leg_right[0]))
    if not left_sign:
        raise ValueError("Expected distinct left and right upper legs")
    angle = np.arctan2(points[:, 0] * left_sign, points[:, 2]) % (2 * np.pi)
    angular_slot = angle * (chain_count / (2 * np.pi))
    low = np.floor(angular_slot).astype(int) % chain_count
    mix = _ease(angular_slot % 1)
    distribution = np.zeros((len(points), chain_count))
    rows = np.flatnonzero(active)
    distribution[rows, low[rows]] = 1 - mix[rows]
    distribution[rows, (low[rows] + 1) % chain_count] = mix[rows]
    chains, parents, anchors = [], [], []
    knee_level = min(float(landmarks[key][1]) for key in ("LeftLowerLeg", "RightLowerLeg"))
    thigh_level = min(leg_left[1], leg_right[1])
    if not np.isfinite([knee_level, thigh_level, left_sign]).all() or knee_level >= thigh_level:
        raise ValueError("Expected thigh joints above the corresponding knees")
    leg_level = (thigh_level - 0.12 * (thigh_level - knee_level) - hips[1]) / scale
    for index in range(chain_count):
        # Use angular proximity to the section; this includes the seam at 0/2π.
        distance = np.abs((angular_slot - index + chain_count / 2) % chain_count - chain_count / 2)
        samples = points[active & (distance <= 0.75 + 1e-9)]
        if len(samples) < 2:
            raise ValueError(f"Skirt section {index} has insufficient shell samples")
        waist, hem = np.percentile(samples[:, 1], [95, 3])
        hinge = np.clip(leg_level, hem + 0.35 * (waist - hem), waist - 0.18 * (waist - hem))
        if waist - hem <= 1e-6:
            raise ValueError(f"Skirt section {index} has no vertical span")
        chains.append(_sample(samples, np.linspace(hinge, hem, joint_count), 82))
        quadrant = math.sin(index * 2 * math.pi / chain_count)
        role = "Hips"
        if mode == "hybrid_leg" and abs(quadrant) >= 0.5:
            role = "LeftUpperLeg" if quadrant > 0 else "RightUpperLeg"
        parents.append(bone_roles[role])
        anchors.append(waist)
    return _assemble(*rig, bone_names, bone_prefix, chains, distribution, parents, anchors,
                     per_chain_collider_group_ids, per_chain_hit_radius_scale, radius_ratio)


def _segmented(pos, joints, weights, bone_names, landmarks, bone_prefix, sections, parents,
               joint_count, collider_groups, hit_radius_scale, radius_ratio):
    rig = _geometry(pos, joints, weights, bone_names, landmarks, bone_prefix)
    points = rig[0]
    sections = np.asarray(sections)
    if (not 2 <= joint_count <= 4 or sections.shape != (len(points),) or sections.dtype.kind not in "iu" or
            np.any((sections < -1) | (sections >= len(parents)))):
        raise ValueError("Each vertex requires a section index, or -1 for an unmodified region")
    distribution = sections[:, None] == np.arange(len(parents))
    chains, anchors = [], []
    for column in distribution.T:
        samples = points[column]
        if len(samples) < 2:
            raise ValueError("Each panel or tail requires at least two sampled vertices")
        hem, anchor = np.percentile(samples[:, 1], [2, 98])
        if anchor - hem <= 1e-6:
            raise ValueError("Panel or tail has no vertical span")
        start = anchor - 0.22 * (anchor - hem)
        chains.append(_sample(samples, np.linspace(start, hem, joint_count), 65))
        anchors.append(anchor)
    return _assemble(*rig, bone_names, bone_prefix, chains, distribution, parents, anchors,
                     collider_groups, hit_radius_scale, radius_ratio)


def apply_open_cardigan_hem_springs(pos, joints, weights, bone_names, landmarks, bone_roles, *, bone_prefix,
                                    sections, joint_count=4, per_chain_collider_group_ids=None,
                                    per_chain_hit_radius_scale=None, radius_ratio=0.026):
    """Bind 0/1 to separate open-hem panels. Partition by UV or seam topology first."""
    parents = [bone_roles["Hips"]] * 2
    return _segmented(pos, joints, weights, bone_names, landmarks, bone_prefix, sections, parents,
                      joint_count, per_chain_collider_group_ids, per_chain_hit_radius_scale, radius_ratio)


def apply_scarf_tail_springs(pos, joints, weights, bone_names, landmarks, bone_roles, *, bone_prefix,
                             sections, joint_count=4, per_chain_collider_group_ids=None, radius_ratio=0.02):
    """Bind two tails to UpperChest and keep vertices marked -1 on their original rig."""
    parents = [bone_roles["UpperChest"]] * 2
    return _segmented(pos, joints, weights, bone_names, landmarks, bone_prefix, sections, parents,
                      joint_count, per_chain_collider_group_ids, None, radius_ratio)


def layered_capsule_groups(bone_prefix, capsules, *, outer_padding_ratio=0.024):
    """Build coaxial inner/outer body collider groups from bone-local capsules."""
    if not bone_prefix or not math.isfinite(outer_padding_ratio) or outer_padding_ratio <= 0 or not capsules:
        raise ValueError("Layered groups require a prefix, positive padding, and capsules")
    groups = []
    for outer in (False, True):
        colliders = []
        for capsule in capsules:
            offset, tail = (np.asarray(capsule[key], dtype=float) for key in ("offset", "tail"))
            radius = float(capsule["radius"])
            length = np.linalg.norm(tail - offset)
            if (offset.shape != (3,) or tail.shape != (3,) or
                    not np.isfinite([radius, length]).all() or min(radius, length) <= 0):
                raise ValueError("Capsules require finite bone-local endpoints and a positive radius")
            shape = {"offset": offset.tolist(), "tail": tail.tolist(),
                     "radius": radius + (outer_padding_ratio * length if outer else 0)}
            colliders.append({"bone": capsule["bone"], "shape": {"capsule": shape}})
        groups.append({"name": f"{bone_prefix}_outer" if outer else bone_prefix, "colliders": colliders})
    return groups
