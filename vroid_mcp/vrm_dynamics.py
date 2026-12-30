"""Pure-NumPy VRM 1.0 VRMC_springBone dynamic hair motion and collision probe.

Simulates VRM 1.0 spring-bone physics (60 Hz Verlet integration with stiffness,
drag, gravity, sphere/capsule colliders, and optional center space) under head
and neck motion without requiring Blender, then checks deformed hair strands
for displacement, strict hair-vs-skin intersections, and optional surface-
exposed hair-to-hair crossings.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np

from .garments.analyzer import _node_local_matrix
from .garments.extractor import classify_material_semantic
from .garments.glb_reader import read_glb
from .hair_clearance import crossing_stats, select_layers
from .hair_geometry import (
    Geometry,
    _candidates_bipartite_indices,
    _proper_segments,
    analyze_exposed_crossings,
    crossings,
    match_strand_tips,
)
from .vrm_export import summarize_springs

# Motion presets: [time_s, yaw_deg, nod_deg, tilt_deg] (nod < 0 looks down, nod > 0 looks up).
MOTION_PRESETS: dict[str, list[tuple[float, float, float, float]]] = {
    'regular': [
        (0.0, 0.0, 0.0, 0.0),
        (0.35, 0.0, 0.0, 0.0),
        (1.08, -36.0, 1.0, -3.0),
        (1.35, -36.0, 1.0, -3.0),
        (2.42, 38.0, -2.0, 3.0),
        (2.70, 38.0, -2.0, 3.0),
        (3.38, 0.0, 0.0, 0.0),
        (3.72, 0.0, 0.0, 0.0),
        (4.20, 0.0, -17.0, 0.0),
        (4.73, 0.0, 8.0, 0.0),
        (5.22, 0.0, 0.0, 0.0),
        (6.00, 0.0, 0.0, 0.0),
    ],
    'fast': [
        (0.0, 0.0, 0.0, 0.0),
        (0.60, 0.0, 0.0, 0.0),
        (1.12, -55.0, -6.0, -8.0),
        (1.40, -55.0, -6.0, -8.0),
        (2.07, 55.0, 3.0, 8.0),
        (2.45, 55.0, 3.0, 8.0),
        (2.97, 0.0, 0.0, 0.0),
        (3.55, 0.0, 0.0, 0.0),
        (3.95, 0.0, -26.0, 0.0),
        (4.42, 0.0, 13.0, 0.0),
        (4.82, 0.0, 0.0, 0.0),
        (6.00, 0.0, 0.0, 0.0),
    ],
}


def _quat_norm(q: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(q))
    if n < 1e-12:
        return np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    return q / n


def _quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ], dtype=float)


def _quat_conj(q: np.ndarray) -> np.ndarray:
    return np.array([-q[0], -q[1], -q[2], q[3]], dtype=float)


def _quat_to_mat3(q: np.ndarray) -> np.ndarray:
    x, y, z, w = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return np.array([
        [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
        [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
        [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
    ], dtype=float)


def _mat3_to_quat(m: np.ndarray) -> np.ndarray:
    tr = float(m[0, 0] + m[1, 1] + m[2, 2])
    if tr > 0.0:
        s = np.sqrt(tr + 1.0) * 2.0
        q = np.array([(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s,
                      (m[1, 0] - m[0, 1]) / s, 0.25 * s], dtype=float)
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        q = np.array([0.25 * s, (m[0, 1] + m[1, 0]) / s,
                      (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s], dtype=float)
    elif m[1, 1] > m[2, 2]:
        s = np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        q = np.array([(m[0, 1] + m[1, 0]) / s, 0.25 * s,
                      (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s], dtype=float)
    else:
        s = np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        q = np.array([(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s,
                      0.25 * s, (m[1, 0] - m[0, 1]) / s], dtype=float)
    return _quat_norm(q)


def _quat_from_to(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    dot = float(np.dot(u, v))
    if dot > 1.0 - 1e-7:
        return np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    if dot < -1.0 + 1e-7:
        ortho = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(u, ortho)
        axis /= max(float(np.linalg.norm(axis)), 1e-12)
        return np.array([axis[0], axis[1], axis[2], 0.0], dtype=float)
    c = np.cross(u, v)
    return _quat_norm(np.array([c[0], c[1], c[2], 1.0 + dot], dtype=float))


def _axis_angle_quat(axis: np.ndarray, rad: float) -> np.ndarray:
    half = 0.5 * rad
    s = np.sin(half)
    return np.array([axis[0] * s, axis[1] * s, axis[2] * s, np.cos(half)], dtype=float)


def _head_turn_quat(yaw_deg: float, nod_deg: float, tilt_deg: float, factor: float) -> np.ndarray:
    # VRM 1.0: +Y up, +Z forward, +X character left.
    # nod < 0 tilts chin down (+X rotation), yaw > 0 turns left (+Y), tilt > 0 tilts right ear down (-Z).
    qy = _axis_angle_quat(np.array([0.0, 1.0, 0.0]), np.radians(yaw_deg * factor))
    qz = _axis_angle_quat(np.array([0.0, 0.0, 1.0]), np.radians(-tilt_deg * factor))
    qx = _axis_angle_quat(np.array([1.0, 0.0, 0.0]), np.radians(-nod_deg * factor))
    return _quat_norm(_quat_mul(qy, _quat_mul(qz, qx)))


def _eval_keyframes(keys: list[tuple[float, float, float, float]], t: float) -> tuple[float, float, float]:
    if t <= keys[0][0]:
        return keys[0][1], keys[0][2], keys[0][3]
    for a, b in zip(keys, keys[1:]):
        if t <= b[0]:
            span = b[0] - a[0]
            u = 0.0 if span <= 0 else max(0.0, min(1.0, (t - a[0]) / span))
            u = u * u * u * (10.0 + u * (-15.0 + 6.0 * u))
            return (
                a[1] + u * (b[1] - a[1]),
                a[2] + u * (b[2] - a[2]),
                a[3] + u * (b[3] - a[3]),
            )
    return keys[-1][1], keys[-1][2], keys[-1][3]


def _decompose_node(node: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if 'matrix' in node:
        m = _node_local_matrix(node)
        t = m[:3, 3].copy()
        s = np.array([np.linalg.norm(m[:3, 0]), np.linalg.norm(m[:3, 1]), np.linalg.norm(m[:3, 2])], dtype=float)
        r_mat = m[:3, :3] / np.maximum(s[None, :], 1e-12)
        return t, _mat3_to_quat(r_mat), s
    t = np.asarray(node.get('translation', [0.0, 0.0, 0.0]), dtype=float)
    q = _quat_norm(np.asarray(node.get('rotation', [0.0, 0.0, 0.0, 1.0]), dtype=float))
    s = np.asarray(node.get('scale', [1.0, 1.0, 1.0]), dtype=float)
    return t, q, s


def _trs_matrix(t: np.ndarray, q: np.ndarray, s: np.ndarray) -> np.ndarray:
    m = np.eye(4, dtype=float)
    m[:3, :3] = _quat_to_mat3(q) * s[None, :]
    m[:3, 3] = t
    return m


def _validate_keyframes(motion: str, keyframes: list[list[float]] | None) -> list[tuple[float, float, float, float]]:
    if motion in MOTION_PRESETS:
        if keyframes is not None:
            raise ValueError('INVALID_MOTION: pass keyframes only when motion="custom"')
        return MOTION_PRESETS[motion]
    if motion != 'custom':
        raise ValueError('INVALID_MOTION: use regular, fast, or custom')
    if not isinstance(keyframes, list) or len(keyframes) < 2 or len(keyframes) > 64:
        raise ValueError('INVALID_KEYFRAMES: supply 2..64 [time_s, yaw_deg, nod_deg, tilt_deg] entries')
    parsed = []
    prev_t = -1.0
    for row in keyframes:
        if not isinstance(row, (list, tuple)) or len(row) != 4 or not all(np.isfinite(v) for v in row):
            raise ValueError('INVALID_KEYFRAMES: each keyframe must be 4 finite floats [time_s, yaw, nod, tilt]')
        t_s, yaw, nod, tilt = (float(v) for v in row)
        if t_s < 0.0 or t_s <= prev_t or t_s > 20.0:
            raise ValueError('INVALID_KEYFRAMES: time_s must be strictly increasing in [0, 20]')
        if max(abs(yaw), abs(nod), abs(tilt)) > 180.0:
            raise ValueError('INVALID_KEYFRAMES: angles must be within [-180, 180] degrees')
        parsed.append((t_s, yaw, nod, tilt))
        prev_t = t_s
    if parsed[0][0] != 0.0:
        raise ValueError('INVALID_KEYFRAMES: first keyframe must start at time_s = 0')
    return parsed


def _group_prefix(lbl: str) -> str:
    return lbl.split('.', 1)[0] if '.' in lbl else lbl


def inspect_hair_dynamics(
    path: Path,
    *,
    motion: str = 'regular',
    keyframes: list[list[float]] | None = None,
    fps: int = 30,
    substeps_per_frame: int = 2,
    check_stride: int = 1,
    target: str = 'all_skin',
    include_base_hair: bool = False,
    strand_tips: dict[str, list[float]] | None = None,
    tip_match_mm: float = 5.0,
    exposed_views: list[str] | None = None,
    exposed_frames: list[int] | None = None,
    exposed_size: int = 512,
    exposed_min_px: float = 3.0,
    intergroup_only: bool = False,
    include_frame_series: bool = False,
    layer_pair: list[list[str]] | None = None,
) -> dict:
    """Simulate VRM 1.0 VRMC_springBone hair motion and check dynamic collisions offline."""
    keys = _validate_keyframes(motion, keyframes)
    if not isinstance(fps, int) or isinstance(fps, bool) or not 10 <= fps <= 60:
        raise ValueError('INVALID_FPS: use 10..60')
    if not isinstance(substeps_per_frame, int) or isinstance(substeps_per_frame, bool) or not 1 <= substeps_per_frame <= 6:
        raise ValueError('INVALID_SUBSTEPS: use 1..6')
    if not isinstance(check_stride, int) or isinstance(check_stride, bool) or not 1 <= check_stride <= 30:
        raise ValueError('INVALID_CHECK_STRIDE: use 1..30')
    if target not in ('all_skin', 'face_skin', 'body_skin'):
        raise ValueError('INVALID_DYNAMICS_TARGET: use all_skin, face_skin, or body_skin')

    glb = read_glb(path)
    doc = glb.gltf
    exts = doc.get('extensions', {})
    if 'VRMC_vrm' not in exts:
        raise ValueError('Expected a VRoid VRM 1.0 export')
    spring_ext = exts.get('VRMC_springBone') or {}
    springs = spring_ext.get('springs') or []
    if not springs:
        raise ValueError('NO_SPRING_BONES: VRM has no VRMC_springBone chains')

    nodes = doc['nodes']
    n_nodes = len(nodes)
    roots = doc['scenes'][doc.get('scene', 0)]['nodes']
    parent_of = [-1] * n_nodes
    topo: list[int] = []
    stack = list(reversed(roots))
    seen = set()
    while stack:
        ni = stack.pop()
        if ni in seen:
            raise ValueError('Repeated scene node')
        seen.add(ni)
        topo.append(ni)
        for ch in reversed(nodes[ni].get('children', [])):
            parent_of[ch] = ni
            stack.append(ch)

    rest_t = [None] * n_nodes
    rest_q = [None] * n_nodes
    rest_s = [None] * n_nodes
    for ni in range(n_nodes):
        rest_t[ni], rest_q[ni], rest_s[ni] = _decompose_node(nodes[ni])

    local_t = [t.copy() for t in rest_t]
    local_q = [q.copy() for q in rest_q]
    local_s = [s.copy() for s in rest_s]
    world_mat = [np.eye(4, dtype=float) for _ in range(n_nodes)]
    world_rot = [np.eye(3, dtype=float) for _ in range(n_nodes)]

    def update_world(node_order=topo):
        for ni in node_order:
            lm = _trs_matrix(local_t[ni], local_q[ni], local_s[ni])
            p = parent_of[ni]
            if p >= 0:
                wm = world_mat[p] @ lm
                wr = world_rot[p] @ _quat_to_mat3(local_q[ni])
            else:
                wm = lm
                wr = _quat_to_mat3(local_q[ni])
            world_mat[ni] = wm
            world_rot[ni] = wr

    update_world()
    rest_world_mat = [m.copy() for m in world_mat]
    rest_world_rot = [r.copy() for r in world_rot]

    human_bones = exts['VRMC_vrm']['humanoid']['humanBones']
    for lm_name in ('head', 'neck', 'leftEye', 'rightEye'):
        if lm_name not in human_bones or human_bones[lm_name]['node'] not in seen:
            raise ValueError('Missing landmark: ' + lm_name)
    head_idx = human_bones['head']['node']
    neck_idx = human_bones['neck']['node']
    head_rest_pos = rest_world_mat[head_idx][:3, 3]
    eye_y_mm = float((((rest_world_mat[human_bones['leftEye']['node']][:3, 3] +
                        rest_world_mat[human_bones['rightEye']['node']][:3, 3]) * 0.5 - head_rest_pos)[1]) * 1000.0)
    head_rest_rot_q = _mat3_to_quat(rest_world_rot[head_idx])
    neck_rest_rot_q = _mat3_to_quat(rest_world_rot[neck_idx])

    # Build spring chains and collider tables.
    raw_colliders = spring_ext.get('colliders') or []
    raw_cgroups = spring_ext.get('colliderGroups') or []
    parsed_colliders = []
    for col in raw_colliders:
        shape = col.get('shape') or {}
        if 'sphere' in shape:
            sp = shape['sphere']
            parsed_colliders.append(('sphere', int(col['node']),
                                     np.asarray(sp.get('offset', [0, 0, 0]), dtype=float),
                                     None, float(sp.get('radius', 0.0))))
        elif 'capsule' in shape:
            cp = shape['capsule']
            parsed_colliders.append(('capsule', int(col['node']),
                                     np.asarray(cp.get('offset', [0, 0, 0]), dtype=float),
                                     np.asarray(cp.get('tail', [0, 0, 0]), dtype=float),
                                     float(cp.get('radius', 0.0))))

    spring_nodes_set = set()
    chain_states = []
    for chain in springs:
        joints = chain.get('joints') or []
        if len(joints) < 2:
            continue
        center_node = chain.get('center')
        col_indices = []
        for gi in chain.get('colliderGroups') or []:
            if 0 <= gi < len(raw_cgroups):
                col_indices.extend(raw_cgroups[gi].get('colliders') or [])
        col_indices = sorted(set(ci for ci in col_indices if 0 <= ci < len(parsed_colliders)))
        c_inv = np.linalg.inv(rest_world_mat[center_node]) if center_node is not None else None
        j_list = []
        for k in range(len(joints) - 1):
            j_info = joints[k]
            ni = int(j_info['node'])
            ci = int(joints[k + 1]['node'])
            spring_nodes_set.add(ni)
            spring_nodes_set.add(ci)
            head_w = rest_world_mat[ni][:3, 3]
            tail_w = rest_world_mat[ci][:3, 3]
            bone_len = float(np.linalg.norm(tail_w - head_w))
            if bone_len < 1e-8:
                continue
            local_dir = rest_t[ci]
            axis_norm = float(np.linalg.norm(local_dir))
            bone_axis = local_dir / axis_norm if axis_norm > 1e-8 else np.array([0.0, -1.0, 0.0])
            init_tail = (c_inv[:3, :3] @ tail_w + c_inv[:3, 3]) if c_inv is not None else tail_w.copy()
            g_dir = np.asarray(j_info.get('gravityDir', [0.0, -1.0, 0.0]), dtype=float)
            gn = float(np.linalg.norm(g_dir))
            if gn > 1e-8:
                g_dir = g_dir / gn
            j_list.append({
                'node': ni,
                'child': ci,
                'parent': parent_of[ni],
                'init_q': rest_q[ni].copy(),
                'bone_axis': bone_axis,
                'bone_len': bone_len,
                'stiffness': float(j_info.get('stiffness', 1.0)),
                'drag': float(j_info.get('dragForce', 0.4)),
                'gravity_power': float(j_info.get('gravityPower', 0.0)),
                'gravity_dir': g_dir,
                'hit_radius': float(j_info.get('hitRadius', 0.0)),
                'curr_tail': init_tail.copy(),
                'prev_tail': init_tail.copy(),
            })
        if j_list:
            chain_states.append({'center': center_node, 'joints': j_list, 'colliders': col_indices})

    # Pre-build concatenated skinning buffers for hair, target skin, and (if needed) static parts.
    hair_roles = ('hair', 'hair_back') if include_base_hair else ('hair',)
    if target == 'face_skin':
        skin_roles = ('face_skin',)
    elif target == 'body_skin':
        skin_roles = ('body_skin',)
    else:
        skin_roles = ('face_skin', 'body_skin')

    # Pre-read skins' inverse bind matrices and joint indices.
    skin_cache = {}
    def get_skin(si):
        if si not in skin_cache:
            sk = doc['skins'][si]
            ibm = glb.read_accessor(sk['inverseBindMatrices']).astype(float).reshape(-1, 4, 4).transpose(0, 2, 1)
            skin_cache[si] = (np.asarray(sk['joints'], dtype=int), ibm)
        return skin_cache[si]

    parts = []
    hair_parts_meta = []
    # Each mesh batch stores per-vertex bind data for fast vectorized LBS.
    hair_batches = []
    skin_batches = []
    static_batches = []  # only used if exposed_views is requested (non-hair backing parts)

    hair_tri_list = []
    hair_label_list = []
    skin_tri_list = []
    skin_part_idx_list = []

    hair_v_offset = 0
    skin_v_offset = 0
    hair_part_slices = []  # (part_idx, name, v_start, v_end)

    for ni in sorted(seen):
        node = nodes[ni]
        if 'mesh' not in node:
            continue
        mesh = doc['meshes'][node['mesh']]
        has_skin = 'skin' in node
        skin_idx = node['skin'] if has_skin else -1
        for pj, prim in enumerate(mesh['primitives']):
            mat_name = doc['materials'][prim['material']]['name'] if 'material' in prim else ''
            part_name = node.get('name', str(ni))
            role, _ = classify_material_semantic(mat_name, part_name, pj)
            attrs = prim['attributes']
            xyz = glb.read_accessor(attrs['POSITION']).astype(float)
            idx = glb.read_accessor(prim['indices']).ravel().astype(int) if 'indices' in prim else np.arange(len(xyz), dtype=int)
            tris_local = idx.reshape(-1, 3)
            if has_skin:
                j_ids = glb.read_accessor(attrs['JOINTS_0']).astype(int)
                w = glb.read_accessor(attrs['WEIGHTS_0']).astype(float)
                w = w / np.maximum(w.sum(axis=1, keepdims=True), 1e-12)
                s_joints, s_ibm = get_skin(skin_idx)
            else:
                j_ids = w = s_joints = s_ibm = None

            # Compute rest world positions to determine skin cutoff & Geometry metadata.
            if has_skin:
                bind = np.array([rest_world_mat[jn] @ ibm for jn, ibm in zip(s_joints, s_ibm)])
                rest_w = np.zeros_like(xyz)
                for col in range(4):
                    bm = bind[j_ids[:, col]]
                    rest_w += w[:, col, None] * (np.einsum('ijk,ik->ij', bm[:, :3, :3], xyz) + bm[:, :3, 3])
            else:
                rest_w = xyz @ rest_world_mat[ni][:3, :3].T + rest_world_mat[ni][:3, 3]
            rest_head_mm = (rest_w - head_rest_pos) * 1000.0

            part_idx = len(parts)
            parts.append(dict(node=ni, name=part_name, primitive=pj, material=mat_name, role=role,
                              hair=role in ('hair', 'hair_back'), triangles=len(tris_local)))

            if role in hair_roles:
                v_start = hair_v_offset
                v_end = v_start + len(xyz)
                hair_v_offset = v_end
                hair_part_slices.append((part_idx, part_name, v_start, v_end))
                hair_parts_meta.append((part_idx, part_name, rest_head_mm[tris_local]))
                hair_batches.append((ni, has_skin, skin_idx, xyz, j_ids, w, v_start, v_end))
                hair_tri_list.append(tris_local + v_start)
                hair_label_list.append(np.full(len(tris_local), part_idx, dtype=int))
            elif role in skin_roles:
                # Filter upper-body/head skin triangles (within 280 mm below head joint) for speed.
                keep_tri = rest_head_mm[tris_local, 1].max(axis=1) > -280.0
                if keep_tri.any():
                    kept_tris = tris_local[keep_tri]
                    used_v, inv_v = np.unique(kept_tris, return_inverse=True)
                    sub_tris = inv_v.reshape(-1, 3)
                    v_start = skin_v_offset
                    v_end = v_start + len(used_v)
                    skin_v_offset = v_end
                    skin_batches.append((ni, has_skin, skin_idx, xyz[used_v],
                                         j_ids[used_v] if has_skin else None,
                                         w[used_v] if has_skin else None, v_start, v_end))
                    skin_tri_list.append(sub_tris + v_start)
                    skin_part_idx_list.append(np.full(len(sub_tris), part_idx, dtype=int))
            if exposed_views is not None and role not in hair_roles:
                static_batches.append((part_idx, rest_head_mm[tris_local]))

    if not hair_batches:
        raise ValueError('COLLISION_HAIR_NOT_FOUND: no hair meshes found in VRM')
    if not skin_batches:
        raise ValueError('COLLISION_TARGET_NOT_FOUND: ' + target)

    hair_tris_idx = np.vstack(hair_tri_list)
    hair_tri_part = np.concatenate(hair_label_list)
    if layer_pair is not None:
        if len(layer_pair) != 2:
            raise ValueError('Expected two lists of hair mesh names')
        groups = select_layers(parts, *layer_pair)
        layer_faces = [hair_tris_idx[np.isin(hair_tri_part, ids)] for ids in groups]
        layer_hits = []
    skin_tris_idx = np.vstack(skin_tri_list)
    skin_tri_part = np.concatenate(skin_part_idx_list)

    # Pre-flatten all hair/skin skinning arrays across batches using global skin-slot indices!
    def compile_skinning(batches, total_v):
        slot_node = []
        slot_ibm = []
        slot_offset = {}
        xyz_all = np.empty((total_v, 3), dtype=float)
        j_all = np.zeros((total_v, 4), dtype=int)
        w_all = np.zeros((total_v, 4), dtype=float)
        for ni, has_skin, skin_idx, xyz, j_ids, w, v0, v1 in batches:
            xyz_all[v0:v1] = xyz
            if has_skin:
                if ('s', skin_idx) not in slot_offset:
                    s_joints, s_ibm = get_skin(skin_idx)
                    off = len(slot_node)
                    slot_offset[('s', skin_idx)] = off
                    slot_node.extend(s_joints.tolist())
                    slot_ibm.extend(s_ibm)
                off = slot_offset[('s', skin_idx)]
                j_all[v0:v1] = j_ids + off
                w_all[v0:v1] = w
            else:
                if ('n', ni) not in slot_offset:
                    off = len(slot_node)
                    slot_offset[('n', ni)] = off
                    slot_node.append(ni)
                    slot_ibm.append(np.eye(4, dtype=float))
                off = slot_offset[('n', ni)]
                j_all[v0:v1, 0] = off
                w_all[v0:v1, 0] = 1.0
        return (xyz_all.astype(np.float32), j_all.astype(np.int32), w_all.astype(np.float32),
                np.asarray(slot_node, dtype=int), np.asarray(slot_ibm, dtype=float))

    h_xyz, h_j, h_w, h_snode, h_sibm = compile_skinning(hair_batches, hair_v_offset)
    s_xyz, s_j, s_w, s_snode, s_sibm = compile_skinning(skin_batches, skin_v_offset)
    # Pre-compute non-zero weight masks for columns 1..3 (most VRoid hair vertices use 1-2 bones).
    h_nz = [np.flatnonzero(h_w[:, c] > 0.0) for c in range(4)]
    s_nz = [np.flatnonzero(s_w[:, c] > 0.0) for c in range(4)]

    # Match native strand labels if strand_tips provided.
    rest_geom = Geometry(
        np.concatenate([t for _, _, t in hair_parts_meta]),
        np.concatenate([np.full(len(t), pid, dtype=int) for pid, _, t in hair_parts_meta]),
        parts,
        head_rest_pos * 1000.0,
        eye_y_mm,
        glb.sha256,
    )
    attribution = None
    matched = {}
    if strand_tips is not None:
        attribution = match_strand_tips(rest_geom, strand_tips, max_distance_mm=tip_match_mm)
        matched = attribution['matched']

    def part_display(name: str) -> str:
        return matched[name]['label'] if name in matched else name

    def eval_in_head_mm(xyz_all, j_all, w_all, nz_cols, snode, sibm):
        # Transform directly into head-local rest-oriented mm: inv(world_head) @ world_joint @ ibm
        head_inv = np.linalg.inv(world_mat[head_idx])
        align = np.eye(4, dtype=float)
        align[:3, :3] = rest_world_rot[head_idx]
        to_head = align @ head_inv
        wm = np.array([world_mat[n] for n in snode])
        bm = np.einsum('ab,sbc,scd->sad', to_head, wm, sibm)
        rot = bm[:, :3, :3].astype(np.float32)
        tr = bm[:, :3, 3].astype(np.float32)
        j0 = j_all[:, 0]
        w0 = w_all[:, 0:1]
        out = w0 * (np.einsum('ijk,ik->ij', rot[j0], xyz_all) + tr[j0])
        for col in range(1, 4):
            nz = nz_cols[col]
            if not len(nz):
                continue
            jc = j_all[nz, col]
            out[nz] += w_all[nz, col:col + 1] * (np.einsum('ijk,ik->ij', rot[jc], xyz_all[nz]) + tr[jc])
        return (out * 1000.0).astype(np.float64)

    # Rest positions in head-relative mm.
    rest_hair_v = eval_in_head_mm(h_xyz, h_j, h_w, h_nz, h_snode, h_sibm)

    # Pre-build per-part vertex slice boundaries for fast np.maximum.reduceat.
    v_starts = np.array([s[2] for s in hair_part_slices], dtype=int)
    part_names_ordered = [s[1] for s in hair_part_slices]
    part_id_to_name = {p[0]: p[1] for p in hair_part_slices}

    def set_head_pose(yaw: float, nod: float, tilt: float):
        # Express rig-space head/neck rotation in each bone's own rest local space.
        qn = _head_turn_quat(yaw, nod, tilt, 0.29)
        qh = _head_turn_quat(yaw, nod, tilt, 0.71)
        local_q[neck_idx] = _quat_norm(_quat_mul(rest_q[neck_idx], _quat_mul(_quat_conj(neck_rest_rot_q), _quat_mul(qn, neck_rest_rot_q))))
        local_q[head_idx] = _quat_norm(_quat_mul(rest_q[head_idx], _quat_mul(_quat_conj(head_rest_rot_q), _quat_mul(qh, head_rest_rot_q))))

    # Only neck/head and their non-spring descendants change during head-turn animation.
    moving_set = set()
    m_stack = [neck_idx, head_idx]
    while m_stack:
        cur = m_stack.pop()
        if cur in moving_set:
            continue
        moving_set.add(cur)
        m_stack.extend(nodes[cur].get('children', []))
    moving_non_spring_topo = [ni for ni in topo if ni in moving_set and ni not in spring_nodes_set]

    def step_springs(dt: float):
        update_world(moving_non_spring_topo)
        # Pre-compute world positions of all colliders once per substep.
        col_world = []
        for kind, cnode, off, tail, rad in parsed_colliders:
            wm = world_mat[cnode]
            p0 = wm[:3, :3] @ off + wm[:3, 3]
            if kind == 'capsule':
                p1 = wm[:3, :3] @ tail + wm[:3, 3]
                col_world.append((True, p0, p1, rad))
            else:
                col_world.append((False, p0, None, rad))

        for ch in chain_states:
            cnode = ch['center']
            if cnode is not None:
                c_mat = world_mat[cnode]
                c_inv = np.linalg.inv(c_mat)
            else:
                c_mat = c_inv = None
            ch_cols = ch['colliders']
            for js in ch['joints']:
                ni = js['node']
                ci = js['child']
                p = js['parent']
                p_mat = world_mat[p]
                p_rot = world_rot[p]
                # Current head position of this joint in world space.
                lm = _trs_matrix(local_t[ni], js['init_q'], local_s[ni])
                head_pos = (p_mat @ lm)[:3, 3]

                if c_mat is not None:
                    curr_w = c_mat[:3, :3] @ js['curr_tail'] + c_mat[:3, 3]
                    prev_w = c_mat[:3, :3] @ js['prev_tail'] + c_mat[:3, 3]
                else:
                    curr_w = js['curr_tail']
                    prev_w = js['prev_tail']

                init_world_rot = p_rot @ _quat_to_mat3(js['init_q'])
                stiff_dir = init_world_rot @ js['bone_axis']

                inertia = (curr_w - prev_w) * (1.0 - js['drag'])
                stiffness = stiff_dir * (js['stiffness'] * dt)
                external = js['gravity_dir'] * (js['gravity_power'] * dt)
                next_w = curr_w + inertia + stiffness + external

                # Constrain length.
                d = next_w - head_pos
                dn = float(np.linalg.norm(d))
                next_w = head_pos + (d / dn if dn > 1e-12 else stiff_dir) * js['bone_len']

                # Resolve colliders.
                hr = js['hit_radius']
                for cid in ch_cols:
                    is_cap, p0, p1, rad = col_world[cid]
                    r_sum = rad + hr
                    if not is_cap:
                        diff = next_w - p0
                        dist = float(np.linalg.norm(diff))
                        if dist < r_sum:
                            push = diff / dist if dist > 1e-12 else np.array([0.0, 1.0, 0.0])
                            next_w = p0 + push * r_sum
                            d2 = next_w - head_pos
                            dn2 = float(np.linalg.norm(d2))
                            next_w = head_pos + (d2 / dn2 if dn2 > 1e-12 else stiff_dir) * js['bone_len']
                    else:
                        seg_v = p1 - p0
                        seg_len2 = float(np.dot(seg_v, seg_v))
                        t_proj = 0.0 if seg_len2 < 1e-12 else max(0.0, min(1.0, float(np.dot(next_w - p0, seg_v)) / seg_len2))
                        closest = p0 + seg_v * t_proj
                        diff = next_w - closest
                        dist = float(np.linalg.norm(diff))
                        if dist < r_sum:
                            push = diff / dist if dist > 1e-12 else np.array([0.0, 1.0, 0.0])
                            next_w = closest + push * r_sum
                            d2 = next_w - head_pos
                            dn2 = float(np.linalg.norm(d2))
                            next_w = head_pos + (d2 / dn2 if dn2 > 1e-12 else stiff_dir) * js['bone_len']

                # Compute joint local rotation to point bone_axis toward next_w.
                to_dir = next_w - head_pos
                tn = float(np.linalg.norm(to_dir))
                if tn > 1e-12:
                    to_local = init_world_rot.T @ (to_dir / tn)
                    rot_delta = _quat_from_to(js['bone_axis'], to_local)
                    local_q[ni] = _quat_norm(_quat_mul(js['init_q'], rot_delta))
                else:
                    local_q[ni] = js['init_q'].copy()

                # Update joint & child world matrices for next joint in chain.
                jm = _trs_matrix(local_t[ni], local_q[ni], local_s[ni])
                world_mat[ni] = p_mat @ jm
                world_rot[ni] = p_rot @ _quat_to_mat3(local_q[ni])
                cm = _trs_matrix(local_t[ci], local_q[ci], local_s[ci])
                world_mat[ci] = world_mat[ni] @ cm
                world_rot[ci] = world_rot[ni] @ _quat_to_mat3(local_q[ci])

                if c_inv is not None:
                    js['prev_tail'] = js['curr_tail'].copy()
                    js['curr_tail'] = c_inv[:3, :3] @ next_w + c_inv[:3, 3]
                else:
                    js['prev_tail'] = curr_w.copy()
                    js['curr_tail'] = next_w.copy()

    duration = keys[-1][0]
    frame_count = max(1, int(round(duration * fps)))
    dt = 1.0 / (fps * substeps_per_frame)

    per_part_peak = np.zeros(len(hair_part_slices), dtype=float)
    per_part_sq_sum = np.zeros(len(hair_part_slices), dtype=float)
    per_part_end = np.zeros(len(hair_part_slices), dtype=float)
    rest_to_first = 0.0
    overall_peak_mm = 0.0
    overall_peak_frame = 0
    overall_peak_part = part_names_ordered[0]

    hit_frames: list[int] = []
    total_segments = 0
    by_part_hits: Counter = Counter()
    by_part_frames: dict[str, set[int]] = {}
    sample_hits: dict[str, list[float]] = {}
    frame_series: list[dict] = []
    checked_frames = 0

    # Keep deformed hair vertices for frames requested by exposed_views.
    saved_hair_v: dict[int, np.ndarray] = {}
    if exposed_views is not None:
        saved_hair_v[0] = rest_hair_v.copy()
    explicit_exposed = set(exposed_frames) if exposed_frames is not None else set()

    n_hair_tris = len(hair_tris_idx)
    n_skin_tris = len(skin_tris_idx)
    idx_hair_all = np.arange(n_hair_tris, dtype=int)
    idx_skin_all = np.arange(n_hair_tris, n_hair_tris + n_skin_tris, dtype=int)

    def _expand_tri_cells(c0: np.ndarray, c1: np.ndarray, dims: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (flat_cell_ids, tri_indices) for every grid cell overlapped by each triangle AABB."""
        span = c1 - c0 + 1
        vol = span[:, 0] * span[:, 1] * span[:, 2]
        prefix = np.r_[0, vol.cumsum()]
        total = int(prefix[-1])
        if total == 0:
            return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int32)
        k = np.arange(total, dtype=np.int64)
        ti = np.searchsorted(prefix, k, side='right') - 1
        rem = k - prefix[ti]
        sy = span[ti, 1]
        sz = span[ti, 2]
        dx = rem // (sy * sz)
        rem2 = rem - dx * (sy * sz)
        dy = rem2 // sz
        dz = rem2 - dy * sz
        cx = c0[ti, 0] + dx
        cy = c0[ti, 1] + dy
        cz = c0[ti, 2] + dz
        flat = (cx * int(dims[1]) + cy) * int(dims[2]) + cz
        return flat.astype(np.int64), ti.astype(np.int32)

    def check_frame_collisions(hair_v: np.ndarray, skin_v: np.ndarray, frame_no: int) -> int:
        nonlocal total_segments
        h_tris = hair_v[hair_tris_idx]
        s_tris = skin_v[skin_tris_idx]
        h_lo = h_tris.min(axis=1)
        h_hi = h_tris.max(axis=1)
        s_lo = s_tris.min(axis=1)
        s_hi = s_tris.max(axis=1)

        h_min = h_lo.min(axis=0)
        h_max = h_hi.max(axis=0)
        s_min = s_lo.min(axis=0)
        s_max = s_hi.max(axis=0)
        box_min = np.maximum(h_min, s_min)
        box_max = np.minimum(h_max, s_max)
        if (box_min > box_max).any():
            return 0
        h_cand = np.flatnonzero((h_hi >= box_min).all(1) & (h_lo <= box_max).all(1))
        s_cand = np.flatnonzero((s_hi >= box_min).all(1) & (s_lo <= box_max).all(1))
        if not len(h_cand) or not len(s_cand):
            return 0

        # Exact 3D cell-bucket broadphase over the hair∩skin overlap box (8 mm cells).
        cell = 8.0
        dims = np.maximum(np.ceil((box_max - box_min) / cell).astype(int) + 1, 1)
        n_cells = int(dims[0]) * int(dims[1]) * int(dims[2])
        if n_cells <= 500_000:
            sc0 = np.clip(np.floor((s_lo[s_cand] - box_min) / cell).astype(int), 0, dims - 1)
            sc1 = np.clip(np.floor((s_hi[s_cand] - box_min) / cell).astype(int), 0, dims - 1)
            s_cells, s_local_ti = _expand_tri_cells(sc0, sc1, dims)
            s_order = np.argsort(s_cells, kind='mergesort')
            s_cells_sorted = s_cells[s_order]
            s_ti_sorted = s_cand[s_local_ti[s_order]]
            counts = np.bincount(s_cells_sorted, minlength=n_cells)
            starts = np.r_[0, counts.cumsum()[:-1]]

            hc0 = np.clip(np.floor((h_lo[h_cand] - box_min) / cell).astype(int), 0, dims - 1)
            hc1 = np.clip(np.floor((h_hi[h_cand] - box_min) / cell).astype(int), 0, dims - 1)
            h_cells, h_local_ti = _expand_tri_cells(hc0, hc1, dims)
            lens = counts[h_cells]
            hit_mask = lens > 0
            if not hit_mask.any():
                return 0
            h_cells = h_cells[hit_mask]
            h_local_ti = h_local_ti[hit_mask]
            lens = lens[hit_mask]
            c_starts = starts[h_cells]
            prefix = np.r_[0, lens.cumsum()]
            total_pairs = int(prefix[-1])

            cand_h_parts = []
            cand_s_parts = []
            for offset in range(0, total_pairs, 300_000):
                k = np.arange(offset, min(offset + 300_000, total_pairs), dtype=np.int64)
                qi = np.searchsorted(prefix, k, side='right') - 1
                hl = h_local_ti[qi]
                si = s_ti_sorted[c_starts[qi] + (k - prefix[qi])]
                hg = h_cand[hl]
                keep = (h_lo[hg] <= s_hi[si]).all(1) & (s_lo[si] <= h_hi[hg]).all(1)
                if keep.any():
                    cand_h_parts.append(hg[keep])
                    cand_s_parts.append(si[keep])
            if not cand_h_parts:
                return 0
            pair_h = np.concatenate(cand_h_parts)
            pair_s = np.concatenate(cand_s_parts)
            # Deduplicate pairs that overlapped in multiple adjacent cells.
            keys_u = pair_h.astype(np.int64) * int(n_skin_tris) + pair_s.astype(np.int64)
            _, uniq_idx = np.unique(keys_u, return_index=True)
            pair_h = pair_h[uniq_idx]
            pair_s = pair_s[uniq_idx]
            ids, seg = _proper_segments(h_tris[pair_h], s_tris[pair_s])
            frame_segs = len(ids)
            if frame_segs:
                h_idx = pair_h[ids]
                mids = seg.mean(axis=1)
                for hi, pos in zip(h_idx.tolist(), mids.tolist()):
                    pname = part_id_to_name[int(hair_tri_part[hi])]
                    by_part_hits[pname] += 1
                    by_part_frames.setdefault(pname, set()).add(frame_no)
                    if pname not in sample_hits:
                        sample_hits[pname] = [round(v, 2) for v in pos]
                total_segments += frame_segs
                hit_frames.append(frame_no)
            return frame_segs

        # Fallback for unusually large bounding boxes.
        sub_h = h_tris[h_cand]
        all_tris = np.concatenate([sub_h, s_tris], axis=0)
        low = np.concatenate([h_lo[h_cand], s_lo], axis=0)
        high = np.concatenate([h_hi[h_cand], s_hi], axis=0)
        nh = len(h_cand)
        idx_h = np.arange(nh, dtype=int)
        idx_s = np.arange(nh, nh + n_skin_tris, dtype=int)
        frame_segs = 0
        for a, b in _candidates_bipartite_indices(low, high, idx_h, idx_s):
            ids, seg = _proper_segments(all_tris[a], all_tris[b])
            if not len(ids):
                continue
            frame_segs += len(ids)
            h_local = np.where(a[ids] < nh, a[ids], b[ids])
            h_idx = h_cand[h_local]
            mids = seg.mean(axis=1)
            for hi, pos in zip(h_idx.tolist(), mids.tolist()):
                pname = part_id_to_name[int(hair_tri_part[hi])]
                by_part_hits[pname] += 1
                by_part_frames.setdefault(pname, set()).add(frame_no)
                if pname not in sample_hits:
                    sample_hits[pname] = [round(v, 2) for v in pos]
        if frame_segs:
            total_segments += frame_segs
            hit_frames.append(frame_no)
        return frame_segs

    peak_hair_v = None
    step_idx = 0
    for f in range(1, frame_count + 1):
        angles = (0.0, 0.0, 0.0)
        for _ in range(substeps_per_frame):
            angles = _eval_keyframes(keys, step_idx * dt)
            set_head_pose(*angles)
            step_springs(dt)
            step_idx += 1

        hair_v = eval_in_head_mm(h_xyz, h_j, h_w, h_nz, h_snode, h_sibm)
        dif = np.linalg.norm(hair_v - rest_hair_v, axis=1)
        per_part_max = np.maximum.reduceat(dif, v_starts)
        per_part_peak = np.maximum(per_part_peak, per_part_max)
        per_part_sq_sum += per_part_max ** 2
        if f == 1:
            rest_to_first = float(per_part_max.max())
        if f == frame_count:
            per_part_end = per_part_max.copy()

        f_max_idx = int(per_part_max.argmax())
        f_max_mm = float(per_part_max[f_max_idx])
        if f_max_mm > overall_peak_mm:
            overall_peak_mm = f_max_mm
            overall_peak_frame = f
            overall_peak_part = part_names_ordered[f_max_idx]
            if exposed_views is not None:
                peak_hair_v = hair_v.copy()

        if exposed_views is not None and (f in explicit_exposed or f == frame_count):
            saved_hair_v[f] = hair_v.copy()

        do_check = (f == 1 or f == frame_count or (f - 1) % check_stride == 0)
        f_segs = 0
        if do_check:
            checked_frames += 1
            skin_v = eval_in_head_mm(s_xyz, s_j, s_w, s_nz, s_snode, s_sibm)
            f_segs = check_frame_collisions(hair_v, skin_v, f)
            if layer_pair is not None:
                stats = crossing_stats(hair_v[layer_faces[0]], hair_v[layer_faces[1]])
                if stats['segments']:
                    layer_hits.append(dict(frame=f, **stats))

        if include_frame_series:
            pname = part_names_ordered[f_max_idx]
            row = {
                'frame': f,
                'angles_deg': [round(v, 3) for v in angles],
                'max_mm': round(f_max_mm, 3),
                'max_part': pname,
                'checked': do_check,
                'segments': f_segs,
            }
            if matched:
                row['max_strand'] = part_display(pname)
            frame_series.append(row)

    # Ensure peak frame is collision-checked even when check_stride > 1.
    colliding_strands = []
    for pname, cnt in by_part_hits.most_common():
        row = {
            'name': pname,
            'segments': int(cnt),
            'hit_frame_count': len(by_part_frames[pname]),
            'sample_pos_mm': sample_hits[pname],
        }
        if matched and pname in matched:
            row['strand_label'] = matched[pname]['label']
        colliding_strands.append(row)

    # Top moving strands + optional group summary.
    strand_motion = []
    for i, pname in enumerate(part_names_ordered):
        entry = {
            'name': pname,
            'peak_mm': round(float(per_part_peak[i]), 3),
            'end_mm': round(float(per_part_end[i]), 3),
            'rms_mm': round(float(np.sqrt(per_part_sq_sum[i] / frame_count)), 3),
        }
        if matched and pname in matched:
            entry['strand_label'] = matched[pname]['label']
        strand_motion.append(entry)
    strand_motion.sort(key=lambda r: (-r['peak_mm'], r['name']))

    group_stats = None
    if matched:
        by_grp: dict[str, list[int]] = {}
        for i, pname in enumerate(part_names_ordered):
            lbl = part_display(pname)
            by_grp.setdefault(_group_prefix(lbl), []).append(i)
        group_stats = {
            grp: {
                'peak_mm': round(float(per_part_peak[idxs].max()), 3),
                'end_mm': round(float(per_part_end[idxs].max()), 3),
                'rms_mm': round(float(np.sqrt(per_part_sq_sum[idxs].mean() / frame_count)), 3),
            }
            for grp, idxs in sorted(by_grp.items())
        }

    result = {
        'schema': 'vroid-hair-dynamics-v1',
        'sha256': glb.sha256,
        'motion': motion,
        'duration_s': round(duration, 4),
        'fps': fps,
        'substeps_per_frame': substeps_per_frame,
        'frame_count': frame_count,
        'checked_frame_count': checked_frames,
        'check_stride': check_stride,
        'target': target,
        'spring_summary': summarize_springs(doc, 1),
        'peak_mm': round(overall_peak_mm, 3),
        'peak_frame': overall_peak_frame,
        'peak_part': overall_peak_part,
        'peak_strand': part_display(overall_peak_part) if matched else None,
        'end_max_mm': round(float(per_part_end.max()), 3),
        'rest_to_first_mm': round(rest_to_first, 3),
        'moving_strands_over_1mm': int(np.count_nonzero(per_part_peak > 1.0)),
        'hair_part_count': len(hair_part_slices),
        'segments': int(total_segments),
        'hit_frame_count': len(hit_frames),
        'hit_frames': hit_frames,
        'colliding_strands': colliding_strands,
        'top_moving_strands': strand_motion[:20],
        'scope': 'Offline pure-NumPy VRM 1.0 VRMC_springBone simulation (60 Hz Verlet default) and strict '
                 'transverse hair-vs-skin triangle intersection checks; excludes expressions, garment collars, '
                 'coplanar overlap, tangency, and runtime-specific solver quirks.',
    }
    if attribution is not None:
        result['strand_attribution'] = attribution
    if group_stats is not None:
        result['group_motion'] = group_stats
    if include_frame_series:
        result['frames'] = frame_series
    if layer_pair is not None:
        result['layer_crossings'] = dict(layer_pair=layer_pair, checked_frame_count=checked_frames,
                                         hit_frame_count=len(layer_hits), hits=layer_hits)

    if exposed_views is not None:
        if peak_hair_v is not None and overall_peak_frame not in saved_hair_v:
            saved_hair_v[overall_peak_frame] = peak_hair_v
        target_frames = sorted(set([0, overall_peak_frame, frame_count]) | explicit_exposed)
        target_frames = [fr for fr in target_frames if fr in saved_hair_v]
        non_hair_tris = [t for _, t in static_batches]
        non_hair_labels = [np.full(len(t), pid, dtype=int) for pid, t in static_batches]
        dyn_exposed = {}
        for fr in target_frames:
            h_tris = saved_hair_v[fr][hair_tris_idx]
            pairs, seg = crossings(h_tris, hair_tri_part)
            all_t = np.concatenate(non_hair_tris + [h_tris], axis=0) if non_hair_tris else h_tris
            all_l = np.concatenate(non_hair_labels + [hair_tri_part], axis=0) if non_hair_labels else hair_tri_part
            frame_g = Geometry(all_t, all_l, parts, head_rest_pos * 1000.0, eye_y_mm, glb.sha256)
            pair_parts = np.sort(hair_tri_part[pairs], axis=1) if len(seg) else np.empty((0, 2), int)
            exp = analyze_exposed_crossings(
                frame_g, pair_parts, seg,
                matched=matched,
                views=exposed_views if len(exposed_views) else None,
                size=exposed_size,
                min_px=exposed_min_px,
                intergroup_only=intergroup_only,
            )
            dyn_exposed[str(fr)] = exp
        result['dynamic_exposed_crossings'] = dyn_exposed

    return result
