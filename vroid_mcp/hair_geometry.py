"""Offline geometry probes for VRoid VRM 1.0 exports. All internal coordinates are mm."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .garments.analyzer import _node_local_matrix
from .garments.extractor import classify_material_semantic
from .garments.glb_reader import read_glb


def sections(triangles, y):
    """Intersect y=constant with the mesh. Half-open rule at shared vertices."""
    h = triangles[:, :, 1]
    ids = np.flatnonzero((h.min(axis=1) <= y) & (h.max(axis=1) > y))
    a = triangles[ids]
    b = np.roll(a, -1, axis=1)
    edge = (a[:, :, 1] <= y) != (b[:, :, 1] <= y)
    start, delta = a[edge], (b-a)[edge]
    fraction = (y-start[:, 1]) / delta[:, 1]
    return ids, (start + fraction[:, None]*delta).reshape(-1, 2, 3)


def _bipartite_ranges(lo_x, hi_x, lo_y, hi_y, axis, strict_left):
    order_y = np.argsort(lo_y[:, axis])
    sorted_lo_y = lo_y[order_y, axis]
    side = 'right' if strict_left else 'left'
    starts = np.searchsorted(sorted_lo_y, lo_x[:, axis], side=side)
    stops = np.searchsorted(sorted_lo_y, hi_x[:, axis], side='right')
    lengths = np.maximum(stops - starts, 0)
    return order_y, starts, lengths


def _candidates_bipartite(tris, layers, val_a, val_b):
    idx_a = np.flatnonzero(layers == val_a)
    idx_b = np.flatnonzero(layers == val_b)
    if not len(idx_a) or not len(idx_b):
        return
    low, high = tris.min(axis=1), tris.max(axis=1)
    # Prune each set against the other set's global AABB before sweeping.
    a_lo_box, a_hi_box = low[idx_a].min(axis=0), high[idx_a].max(axis=0)
    b_lo_box, b_hi_box = low[idx_b].min(axis=0), high[idx_b].max(axis=0)
    idx_a = idx_a[(high[idx_a] >= b_lo_box).all(1) & (low[idx_a] <= b_hi_box).all(1)]
    idx_b = idx_b[(high[idx_b] >= a_lo_box).all(1) & (low[idx_b] <= a_hi_box).all(1)]
    if not len(idx_a) or not len(idx_b):
        return
    lo_a, hi_a = low[idx_a], high[idx_a]
    lo_b, hi_b = low[idx_b], high[idx_b]
    best = None
    for axis in range(3):
        ord_b, st_b, len_ab = _bipartite_ranges(lo_a, hi_a, lo_b, hi_b, axis, False)
        ord_a, st_a, len_ba = _bipartite_ranges(lo_b, hi_b, lo_a, hi_a, axis, True)
        total = int(len_ab.sum()) + int(len_ba.sum())
        if best is None or total < best[0]:
            best = (total, ord_b, st_b, len_ab, ord_a, st_a, len_ba)
    total, ord_b, st_b, len_ab, ord_a, st_a, len_ba = best
    if total > 150_000_000:
        raise ValueError('Excessive triangle overlap in sweep. Reduce the export mesh.')
    for src_idx, dst_idx, dst_order, starts, lengths in (
        (idx_a, idx_b, ord_b, st_b, len_ab),
        (idx_b, idx_a, ord_a, st_a, len_ba),
    ):
        prefix = np.r_[0, lengths.cumsum()]
        count = int(prefix[-1])
        for offset in range(0, count, 200_000):
            k = np.arange(offset, min(offset + 200_000, count))
            i = np.searchsorted(prefix, k, side='right') - 1
            j = starts[i] + (k - prefix[i])
            a = src_idx[i]
            b = dst_idx[dst_order[j]]
            keep = (low[a] <= high[b]).all(1) & (low[b] <= high[a]).all(1)
            if keep.any():
                yield a[keep], b[keep]


def _candidates(tris, layers):
    uniq = np.unique(layers)
    if len(uniq) < 2:
        return
    if len(uniq) == 2:
        yield from _candidates_bipartite(tris, layers, uniq[0], uniq[1])
        return
    # Sweep the longest axis then reject disjoint boxes on either other axis.
    low, high = tris.min(axis=1), tris.max(axis=1)
    axis = int(np.argmax(np.ptp(low, axis=0)))
    order = np.argsort(low[:, axis])
    stop = np.searchsorted(low[order, axis], high[order, axis], side='right')
    lengths = stop - np.arange(1, len(order)+1)
    prefix = np.r_[0, lengths.cumsum()]
    if prefix[-1] > 150_000_000:
        raise ValueError('Excessive triangle overlap in sweep. Reduce the export mesh.')
    for offset in range(0, prefix[-1], 200_000):
        k = np.arange(offset, min(offset+200_000, prefix[-1]))
        i = np.searchsorted(prefix, k, side='right') - 1
        a, b = order[i], order[i+1+k-prefix[i]]
        keep = (layers[a] != layers[b]) & (low[a] <= high[b]).all(1) & (low[b] <= high[a]).all(1)
        if keep.any():
            yield a[keep], b[keep]


def _proper_segments(a, b):
    """Strict transverse intersections only. Ignore tangencies and coplanar overlap."""
    eps = 1e-6

    def normal(t):
        n = np.cross(t[:, 1]-t[:, 0], t[:, 2]-t[:, 0])
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)

    na, nb = normal(a), normal(b)
    da = np.einsum('ijk,ik->ij', a-b[:, :1], nb)
    db = np.einsum('ijk,ik->ij', b-a[:, :1], na)
    axis = np.cross(na, nb)
    length = np.linalg.norm(axis, axis=1)
    valid = (length > 1e-8)
    for d in (da, db):
        valid &= (d.min(1) < -eps) & (d.max(1) > eps)
    ids = np.flatnonzero(valid)
    direction = axis[ids] / length[ids, None]

    def interval(t, d):
        t, d = t[ids], d[ids]
        cross = (d > 0) != (np.roll(d, -1, axis=1) > 0)
        u = d[cross] / (d - np.roll(d, -1, axis=1))[cross]
        ends = (t[cross] + u[:, None]*(np.roll(t, -1, axis=1)-t)[cross]).reshape(-1, 2, 3)
        projection = np.einsum('ijk,ik->ij', ends, direction)
        return projection.min(1), projection.max(1), ends[:, 0], projection[:, 0]

    lo, hi, origin, proj = interval(a, da)
    q, r, _, _ = interval(b, db)
    left, right = np.maximum(lo, q), np.minimum(hi, r)
    hit = right-left > eps
    endpoints = origin[:, None] + (np.stack([left, right], 1)-proj[:, None])[:, :, None]*direction[:, None]
    return ids[hit], endpoints[hit]


def crossings(tris, layers):
    pieces, pairs = [], []
    for a, b in _candidates(tris, layers):
        ids, seg = _proper_segments(tris[a], tris[b])
        if len(ids):
            pairs.append(np.column_stack((a[ids], b[ids])))
            pieces.append(seg)
    if not pairs:
        return np.empty((0, 2), int), np.empty((0, 2, 3))
    return np.concatenate(pairs), np.concatenate(pieces)


def _world_matrices(doc):
    nodes = doc['nodes']
    roots = doc['scenes'][doc.get('scene', 0)]['nodes']
    stack = [(i, np.eye(4)) for i in roots]
    result = {}
    while stack:
        i, parent = stack.pop()
        if i in result:
            raise ValueError('Repeated scene node')
        node = nodes[i]
        result[i] = parent @ _node_local_matrix(node)
        stack.extend((child, result[i]) for child in node.get('children', []))
    return result


def _positions(glb, world, i, attrs):
    """Evaluate linear skinning at the exported default pose."""
    doc = glb.gltf
    node = doc['nodes'][i]
    xyz = glb.read_accessor(attrs['POSITION']).astype(float)
    if xyz.shape[1] != 3 or not np.isfinite(xyz).all():
        raise ValueError('Invalid vertex positions')
    if 'skin' not in node:
        return xyz @ world[i][:3, :3].T + world[i][:3, 3]
    skin = doc['skins'][node['skin']]
    inverse = glb.read_accessor(skin['inverseBindMatrices'])
    if len(inverse) != len(skin['joints']) or not len(inverse):
        raise ValueError('Invalid inverse bind matrix count')
    bind = np.array([world[j] @ row.reshape(4, 4).T for j, row in zip(skin['joints'], inverse)])
    ids = glb.read_accessor(attrs['JOINTS_0'])
    weights = glb.read_accessor(attrs['WEIGHTS_0']).astype(float)
    if ('JOINTS_1' in attrs or 'WEIGHTS_1' in attrs or ids.dtype.kind != 'u' or
            ids.shape != (len(xyz), 4) or weights.shape != ids.shape or np.any(ids >= len(bind)) or
            not np.isfinite(weights).all() or np.any(weights < 0) or np.any(weights.sum(1) <= 0)):
        raise ValueError('Expected four valid joint weights per vertex')
    weights /= weights.sum(axis=1, keepdims=True)
    out = np.zeros_like(xyz)
    for column in range(4):
        matrix = bind[ids[:, column]]
        out += weights[:, column, None]*(np.einsum('ijk,ik->ij', matrix[:, :3, :3], xyz) + matrix[:, :3, 3])
    return out


@dataclass
class Geometry:
    triangles: np.ndarray
    labels: np.ndarray
    parts: list
    head_mm: np.ndarray
    eye_y: float
    digest: str


def load_geometry(path: Path):
    glb = read_glb(path)
    doc = glb.gltf
    if 'VRMC_vrm' not in doc.get('extensions', {}):
        raise ValueError('Expected a VRoid VRM 1.0 export')
    world = _world_matrices(doc)
    bones = doc['extensions']['VRMC_vrm']['humanoid']['humanBones']

    def landmark(name):
        if name not in bones or bones[name]['node'] not in world:
            raise ValueError('Missing landmark: ' + name)
        return world[bones[name]['node']][:3, 3] * 1000

    head = landmark('head')
    eyes = (landmark('leftEye') + landmark('rightEye')) / 2 - head
    if not (eyes[1] > 0 and eyes[2] > 0 and landmark('neck')[1] < head[1]):
        raise ValueError('Expected upright Y with face toward +Z')
    parts, triangles, labels = [], [], []
    count = 0
    for i in sorted(world):
        node = doc['nodes'][i]
        if 'mesh' not in node:
            continue
        mesh = doc['meshes'][node['mesh']]
        if any(node.get('weights', mesh.get('weights', []))):
            raise ValueError('Default morph weights must be zero')
        cache = {}
        for j, p in enumerate(mesh['primitives']):
            material = doc['materials'][p['material']]['name'] if 'material' in p else ''
            name = node.get('name', str(i))
            role, _ = classify_material_semantic(material, name, j)
            attrs = p['attributes']
            key = tuple(sorted(attrs.items()))
            if key not in cache:
                cache[key] = _positions(glb, world, i, attrs)*1000 - head
            xyz = cache[key]
            idx = glb.read_accessor(p['indices']).ravel() if 'indices' in p else np.arange(len(xyz))
            if len(idx) % 3 or not len(idx) or idx.max() >= len(xyz) or not np.isfinite(xyz).all():
                raise ValueError('Invalid triangle data')
            tri = xyz[idx.reshape(-1, 3)]
            count += len(tri)
            if count > 300_000 or len(parts) >= 1024:
                raise ValueError('Expected a standard VRoid export under 300k triangles and 1024 parts')
            labels.append(np.full(len(tri), len(parts), dtype=int))
            parts.append(dict(node=i, name=name, primitive=j, material=material, role=role,
                              hair=role in ('hair', 'hair_back'), triangles=len(tri)))
            triangles.append(tri)
    if not any(p['hair'] for p in parts):
        raise ValueError('Hair materials not found. Export with unmerged VRoid materials.')
    return Geometry(np.concatenate(triangles), np.concatenate(labels), parts, head, float(eyes[1]), glb.sha256)


@dataclass
class Grid:
    x: np.ndarray
    y: np.ndarray
    pitch: float

    @classmethod
    def around(cls, models, pitch=1.0):
        if not .5 <= pitch <= 4:
            raise ValueError('Pixel pitch must be 0.5–4 mm')
        extents = []
        for model in models:
            hair = np.array([p['hair'] for p in model.parts])[model.labels]
            points = model.triangles[hair, :, :2].reshape(-1, 2)
            extents.extend([points.min(0), points.max(0)])
        left, bottom = np.floor(np.min(extents, axis=0)/pitch)-5
        right, top = np.ceil(np.max(extents, axis=0)/pitch)+5
        if max(right-left, top-bottom) > 3200 or (right-left)*(top-bottom) > 4e6:
            raise ValueError('Hair bounds too large. Check mesh units or increase pitch.')
        return cls((np.arange(left, right)+.5)*pitch, (np.arange(top, bottom, -1)-.5)*pitch, pitch)


def raster(tris, grid):
    """Nearest Z from the back per projected cell. Two-sided opaque triangle geometry."""
    width, height = len(grid.x), len(grid.y)
    depth = np.full(width*height, np.inf)
    xy = (tris[:, :, :2]-[grid.x[0], grid.y[0]])/[grid.pitch, -grid.pitch]
    low = np.maximum(np.ceil(xy.min(1)), 0).astype(int)
    high = np.minimum(np.floor(xy.max(1)), [width-1, height-1]).astype(int)
    size = np.maximum(high-low+1, 0)
    prefix = np.r_[0, np.prod(size, axis=1).cumsum()]
    if prefix[-1] > 100_000_000:
        raise ValueError('Projected triangle budget exceeded')
    for offset in range(0, prefix[-1], 120_000):
        k = np.arange(offset, min(offset+120_000, prefix[-1]))
        idx = np.searchsorted(prefix, k, side='right')-1
        v, u = np.divmod(k-prefix[idx], size[idx, 0])
        x, y = low[idx, 0]+u, low[idx, 1]+v
        p, q, r = xy[idx].transpose(1, 2, 0)
        ax, ay = q-p
        bx, by = r-p
        det = ax*by-ay*bx
        dx, dy = x-p[0], y-p[1]
        good = np.abs(det) > 1e-10
        den = np.where(good, det, 1.)
        a, b = (dx*by-dy*bx)/den, (ax*dy-ay*dx)/den
        inside = good & (a >= -1e-9) & (b >= -1e-9) & (a+b <= 1+1e-9)
        z0, z1, z2 = tris[idx, :, 2].T
        z = z0 + a*(z1-z0) + b*(z2-z0)
        np.minimum.at(depth, (y*width+x)[inside], z[inside])
    return depth.reshape(height, width)


def project(model, grid, exclude=()):
    shape = (len(grid.y), len(grid.x))
    nearest, backing = np.full(shape, np.inf), np.full(shape, np.inf)
    top, under = np.full(shape, -1, dtype=int), np.full(shape, -1, dtype=int)
    layers = np.zeros(shape, dtype=np.uint16)
    skin = np.full(shape, np.inf)
    for idx, part in enumerate(model.parts):
        if idx in exclude:
            continue
        depth = raster(model.triangles[model.labels == idx], grid)
        if part['hair']:
            layers += np.isfinite(depth)
            closer = depth < nearest
            nearest[closer], top[closer] = depth[closer], idx
        else:
            if part['role'] in ('body_skin', 'face_skin'):
                np.minimum(skin, depth, out=skin)
            closer = depth < backing
            backing[closer], under[closer] = depth[closer], idx
    visible = nearest < backing
    # Count only internal openings between hair silhouettes in the same scanline.
    inside = np.logical_or.accumulate(visible, 1) & np.logical_or.accumulate(visible[:, ::-1], 1)[:, ::-1]
    scalp = (skin < 0) & (grid.y[:, None] >= model.eye_y)
    return dict(top=top, under=under, visible=visible, depth=nearest, backing=backing,
                layers=layers, gap=inside & ~visible, scalp=scalp, covered=nearest < skin)


def _area(mask, grid):
    return round(float(np.count_nonzero(mask)*grid.pitch**2), 3)


def _opening_rows(mask, view, grid, parts):
    rows = []
    for row in np.flatnonzero(mask.any(axis=1)):
        changes = np.diff(np.r_[0, mask[row], 0].astype(int))
        for start, end in zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)):
            ids = view['under'][row, start:end]
            target = Counter((parts[i]['material'] if i >= 0 else 'background') for i in ids)
            def neighbor(col):
                if 0 <= col < mask.shape[1] and view['visible'][row, col]:
                    return int(view['top'][row, col])
                return None
            rows.append(dict(x_mm=float(grid.x[start]), y_mm=float(grid.y[row]),
                             minus_x_part=neighbor(start-1), plus_x_part=neighbor(end),
                             width_mm=float((end-start)*grid.pitch), behind=dict(target)))
    return rows


def summarize(model, grid, view, focus, baseline=None):
    focus_mask = ((grid.y[:, None] >= focus[0]) & (grid.y[:, None] <= focus[1]) &
                  (np.abs(grid.x) <= focus[2]))
    gap = view['gap'] & focus_mask
    scalp = view['scalp']
    scalp_area = _area(scalp, grid)
    covered = _area(scalp & view['covered'], grid)
    hair = np.array([p['hair'] for p in model.parts])[model.labels]
    tri = model.triangles[hair]
    labels = model.labels[hair]
    pairs, seg = crossings(tri, labels)
    pair_ids = np.sort(labels[pairs], axis=1)
    counts = Counter(map(tuple, pair_ids.tolist()))
    distances = np.linalg.norm(seg[:, 0]-seg[:, 1], axis=1)
    lengths = Counter()
    for pair, length in zip(pair_ids.tolist(), distances.tolist()):
        lengths[tuple(pair)] += length
    details = [dict(parts=list(pair), segment_count=counts[pair], length_mm=round(length, 4))
               for pair, length in lengths.most_common()]
    rows = _opening_rows(gap, view, grid, model.parts)
    main = dict(sha256=model.digest, head_mm=model.head_mm.tolist(), eye_y_mm=model.eye_y,
                parts=model.parts, hair_triangles=len(tri), hair_primitives=len(np.unique(labels)),
                scalp_projection_mm2=scalp_area, scalp_uncovered_mm2=round(scalp_area-covered, 3),
                scalp_covered_percent=round(100*covered/scalp_area, 3) if scalp_area else None,
                gap_mm2=_area(gap, grid), openings=rows,
                max_gap_mm=max((r['width_mm'] for r in rows), default=0),
                no_hair_mm2=_area(gap & (view['layers']==0), grid),
                backing_mm2={str(i): _area(gap & (view['under']==i), grid) for i in np.unique(view['under'][gap])},
                inter_part_crossings=details, crossing_length_mm=round(float(distances.sum()), 3),
                triangle_pairs=len(pairs))
    if baseline is not None:
        added = gap & baseline['visible']
        closed = view['visible'] & baseline['gap'] & focus_mask
        main.update(previous_cover_mm2={str(i): _area(added & (baseline['top']==i), grid)
                                       for i in np.unique(baseline['top'][added])},
                    new_gap_mm2=_area(added, grid), closed_gap_mm2=_area(closed, grid),
                    new_openings=_opening_rows(added, view, grid, model.parts))
    return main, pair_ids, seg


def match_strand_tips(g: Geometry, strand_tips: dict[str, list[float]],
                      *, max_distance_mm: float = 5.0) -> dict:
    """Match unmerged VRM hair parts to native strand labels by 3D tip proximity (head-relative mm)."""
    if not isinstance(strand_tips, dict) or not strand_tips:
        raise ValueError('INVALID_STRAND_TIPS: supply a non-empty {label: [x, y, z]} mapping')
    if not np.isfinite(max_distance_mm) or max_distance_mm <= 0 or max_distance_mm > 50:
        raise ValueError('INVALID_TIP_MATCH_DISTANCE: use (0, 50] mm')
    targets = {}
    for label, xyz in strand_tips.items():
        if not isinstance(label, str) or not label:
            raise ValueError('INVALID_STRAND_TIPS: keys must be non-empty strings')
        arr = np.asarray(xyz, dtype=float)
        if arr.shape != (3,) or not np.isfinite(arr).all():
            raise ValueError('INVALID_STRAND_TIPS: values must be finite [x, y, z] mm coordinates')
        targets[label] = arr
    hair_tips = {}
    for idx, part in enumerate(g.parts):
        if part['role'] != 'hair':
            continue
        tris = g.triangles[g.labels == idx]
        if len(tris):
            hair_tips[part['name']] = tris.reshape(-1, 3)[-1]
    candidates = []
    for part_name, p_tip in hair_tips.items():
        for label, s_tip in targets.items():
            dist = float(np.linalg.norm(p_tip - s_tip))
            if dist <= max_distance_mm:
                candidates.append((dist, part_name, label))
    candidates.sort(key=lambda row: row[0])
    matched = {}
    used_parts, used_labels = set(), set()
    for dist, part_name, label in candidates:
        if part_name in used_parts or label in used_labels:
            continue
        used_parts.add(part_name)
        used_labels.add(label)
        matched[part_name] = {'label': label, 'error_mm': round(dist, 3)}
    errors = [row['error_mm'] for row in matched.values()]
    return {
        'matched': matched,
        'matched_count': len(matched),
        'hair_part_count': len(hair_tips),
        'supplied_tip_count': len(targets),
        'max_error_mm': round(max(errors), 3) if errors else None,
        'unmatched_parts': sorted(set(hair_tips) - used_parts),
        'unmatched_labels': sorted(set(targets) - used_labels),
    }


def inspect_collisions(
    path: Path,
    *,
    target: str = 'face_skin',
    include_base_hair: bool = False,
    y_min_mm: float | None = None,
    y_max_mm: float | None = None,
    z_min_mm: float | None = None,
    z_max_mm: float | None = None,
    x_abs_max_mm: float | None = None,
    include_coverage: bool = False,
    pitch_mm: float = 1.0,
    focus_mm: list[float] | None = None,
    strand_tips: dict[str, list[float]] | None = None,
    tip_match_mm: float = 5.0,
) -> dict:
    """Inspect strict transverse triangle intersections between hair and skin/hair in a VRM 1.0."""
    if target not in ('face_skin', 'body_skin', 'all_skin', 'hair'):
        raise ValueError('INVALID_COLLISION_TARGET: use face_skin, body_skin, all_skin, or hair')
    for name, value in (('y_min_mm', y_min_mm), ('y_max_mm', y_max_mm),
                        ('z_min_mm', z_min_mm), ('z_max_mm', z_max_mm), ('x_abs_max_mm', x_abs_max_mm)):
        if value is not None and not np.isfinite(value):
            raise ValueError('INVALID_COLLISION_REGION: ' + name)
    if y_min_mm is not None and y_max_mm is not None and y_min_mm >= y_max_mm:
        raise ValueError('INVALID_COLLISION_REGION: y_min_mm must be less than y_max_mm')
    if z_min_mm is not None and z_max_mm is not None and z_min_mm >= z_max_mm:
        raise ValueError('INVALID_COLLISION_REGION: z_min_mm must be less than z_max_mm')
    if x_abs_max_mm is not None and x_abs_max_mm <= 0:
        raise ValueError('INVALID_COLLISION_REGION: x_abs_max_mm must be positive')

    g = load_geometry(path)
    hair_roles = ('hair', 'hair_back') if include_base_hair else ('hair',)
    hair_part_flags = np.array([p['role'] in hair_roles for p in g.parts], dtype=bool)
    if not hair_part_flags.any():
        raise ValueError('COLLISION_HAIR_NOT_FOUND: set include_base_hair=true if only base scalp hair exists')
    hair_mask = hair_part_flags[g.labels]
    if target == 'hair':
        target_part_flags = hair_part_flags
    elif target == 'face_skin':
        target_part_flags = np.array([p['role'] == 'face_skin' for p in g.parts], dtype=bool)
    elif target == 'body_skin':
        target_part_flags = np.array([p['role'] == 'body_skin' for p in g.parts], dtype=bool)
    else:
        target_part_flags = np.array([p['role'] in ('face_skin', 'body_skin') for p in g.parts], dtype=bool)
    target_mask = target_part_flags[g.labels]
    if not target_mask.any():
        raise ValueError('COLLISION_TARGET_NOT_FOUND: ' + target)

    lo = g.triangles.min(axis=1)
    hi = g.triangles.max(axis=1)
    scope = (hair_mask if target == 'hair' else (hair_mask | target_mask)).copy()
    if y_min_mm is not None:
        scope &= hi[:, 1] > y_min_mm
    if y_max_mm is not None:
        scope &= lo[:, 1] < y_max_mm
    if z_min_mm is not None:
        scope &= hi[:, 2] > z_min_mm
    if z_max_mm is not None:
        scope &= lo[:, 2] < z_max_mm
    if x_abs_max_mm is not None:
        scope &= (lo[:, 0] < x_abs_max_mm) & (hi[:, 0] > -x_abs_max_mm)

    scoped_tris = g.triangles[scope]
    scoped_labels = g.labels[scope]
    scoped_hair = hair_mask[scope]
    if len(scoped_tris):
        layers = scoped_labels if target == 'hair' else scoped_hair.astype(int)
        pairs, seg = crossings(scoped_tris, layers)
    else:
        pairs, seg = np.empty((0, 2), int), np.empty((0, 2, 3))

    if len(seg):
        mid = seg.mean(axis=1)
        keep = np.ones(len(seg), dtype=bool)
        if y_min_mm is not None:
            keep &= mid[:, 1] > y_min_mm
        if y_max_mm is not None:
            keep &= mid[:, 1] < y_max_mm
        if z_min_mm is not None:
            keep &= mid[:, 2] > z_min_mm
        if z_max_mm is not None:
            keep &= mid[:, 2] < z_max_mm
        if x_abs_max_mm is not None:
            keep &= np.abs(mid[:, 0]) < x_abs_max_mm
        pairs, seg = pairs[keep], seg[keep]

    colliding = []
    if len(seg):
        seg_lengths = np.linalg.norm(seg[:, 0] - seg[:, 1], axis=1)
        if target == 'hair':
            pair_parts = np.sort(scoped_labels[pairs], axis=1)
            unique_pairs = sorted({(int(a), int(b)) for a, b in pair_parts.tolist()})
            for a_idx, b_idx in unique_pairs:
                mask = (pair_parts[:, 0] == a_idx) & (pair_parts[:, 1] == b_idx)
                pts = seg[mask].reshape(-1, 3)
                colliding.append({
                    'parts': [g.parts[a_idx]['name'], g.parts[b_idx]['name']],
                    'part_indices': [a_idx, b_idx],
                    'segments': int(mask.sum()),
                    'total_length_mm': round(float(seg_lengths[mask].sum()), 3),
                    'min_mm': pts.min(axis=0).round(2).tolist(),
                    'max_mm': pts.max(axis=0).round(2).tolist(),
                    'centroid_mm': pts.mean(axis=0).round(2).tolist(),
                })
        else:
            hair_tri_idx = np.where(scoped_hair[pairs[:, 0]], pairs[:, 0], pairs[:, 1])
            part_ids = scoped_labels[hair_tri_idx]
            for pid in np.unique(part_ids):
                mask = part_ids == pid
                pts = seg[mask].reshape(-1, 3)
                part = g.parts[int(pid)]
                colliding.append({
                    'part_index': int(pid),
                    'name': part['name'],
                    'material': part['material'],
                    'segments': int(mask.sum()),
                    'total_length_mm': round(float(seg_lengths[mask].sum()), 3),
                    'min_mm': pts.min(axis=0).round(2).tolist(),
                    'max_mm': pts.max(axis=0).round(2).tolist(),
                    'centroid_mm': pts.mean(axis=0).round(2).tolist(),
                })
        colliding.sort(key=lambda row: (-row['segments'], -row['total_length_mm']))

    result = {
        'schema': 'vroid-hair-collisions-v1',
        'sha256': g.digest,
        'target': target,
        'include_base_hair': include_base_hair,
        'region_mm': {
            'y_min_mm': y_min_mm, 'y_max_mm': y_max_mm,
            'z_min_mm': z_min_mm, 'z_max_mm': z_max_mm,
            'x_abs_max_mm': x_abs_max_mm,
        },
        'head_mm': g.head_mm.round(3).tolist(),
        'eye_y_mm': round(g.eye_y, 3),
        'hair_part_count': int(hair_part_flags.sum()),
        'target_part_count': int(target_part_flags.sum()),
        'segments': int(len(seg)),
        'colliding_parts': colliding,
        'scope': 'Default rest pose strict transverse triangle intersections only; '
                 'excludes coplanar overlap, tangency, expressions, and dynamic physics.',
    }
    if strand_tips is not None:
        attribution = match_strand_tips(g, strand_tips, max_distance_mm=tip_match_mm)
        matched = attribution['matched']
        for row in colliding:
            if 'name' in row and row['name'] in matched:
                row['strand_label'] = matched[row['name']]['label']
                row['match_error_mm'] = matched[row['name']]['error_mm']
            elif 'parts' in row:
                row['strand_labels'] = [matched[n]['label'] if n in matched else None for n in row['parts']]
        result['strand_attribution'] = attribution
    if include_coverage:
        focus = focus_mm if focus_mm is not None else [-130.0, 100.0, 70.0]
        if len(focus) != 3 or not all(np.isfinite(v) for v in focus) or focus[0] >= focus[1] or focus[2] <= 0:
            raise ValueError('INVALID_COVERAGE_FOCUS: supply [low_y_mm, high_y_mm, half_width_mm]')
        grid = Grid.around([g], pitch_mm)
        view = project(g, grid)
        cov, _, _ = summarize(g, grid, view, focus)
        result['coverage'] = {
            'pitch_mm': pitch_mm,
            'focus_mm': list(focus),
            'scalp_projection_mm2': cov['scalp_projection_mm2'],
            'scalp_uncovered_mm2': cov['scalp_uncovered_mm2'],
            'scalp_covered_percent': cov['scalp_covered_percent'],
            'gap_mm2': cov['gap_mm2'],
            'no_hair_mm2': cov['no_hair_mm2'],
            'max_gap_mm': cov['max_gap_mm'],
        }
    return result
