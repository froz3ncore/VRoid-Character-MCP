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


def _candidates_bipartite_indices(low, high, idx_a, idx_b):
    if not len(idx_a) or not len(idx_b):
        return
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


def _candidates_divide_conquer(low, high, layers, uniq):
    # Order layers spatially along the longest centroid axis so recursive
    # bisections maximize AABB separation and check every cross-layer pair once.
    by_layer = []
    centers = []
    for val in uniq:
        idx = np.flatnonzero(layers == val)
        by_layer.append(idx)
        centers.append((low[idx].min(axis=0) + high[idx].max(axis=0)) * 0.5)
    centers = np.asarray(centers, dtype=float)
    axis = int(np.argmax(np.ptp(centers, axis=0)))
    order = np.argsort(centers[:, axis])
    groups = [by_layer[i] for i in order]

    def recurse(lo_i, hi_i):
        if hi_i - lo_i < 2:
            return
        mid = (lo_i + hi_i) // 2
        idx_a = np.concatenate(groups[lo_i:mid])
        idx_b = np.concatenate(groups[mid:hi_i])
        yield from _candidates_bipartite_indices(low, high, idx_a, idx_b)
        yield from recurse(lo_i, mid)
        yield from recurse(mid, hi_i)

    yield from recurse(0, len(groups))


def _candidates(tris, layers):
    uniq = np.unique(layers)
    if len(uniq) < 2:
        return
    low, high = tris.min(axis=1), tris.max(axis=1)
    if len(uniq) == 2:
        yield from _candidates_bipartite_indices(
            low, high, np.flatnonzero(layers == uniq[0]), np.flatnonzero(layers == uniq[1]))
        return
    yield from _candidates_divide_conquer(low, high, layers, uniq)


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


proper_segments = _proper_segments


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


def measure_strand_widths(path: Path, g: Geometry | None = None) -> list[dict]:
    """Measure per-hair-part cross-section maximum chord width (mm) along UV rings in a VRM 1.0."""
    glb = read_glb(path)
    doc = glb.gltf
    world = _world_matrices(doc)
    bones = doc['extensions']['VRMC_vrm']['humanoid']['humanBones']
    head = world[bones['head']['node']][:3, 3] * 1000
    rows = []
    part_index = 0
    for i in sorted(world):
        node = doc['nodes'][i]
        if 'mesh' not in node:
            continue
        mesh = doc['meshes'][node['mesh']]
        cache = {}
        for j, p in enumerate(mesh['primitives']):
            material = doc['materials'][p['material']]['name'] if 'material' in p else ''
            name = node.get('name', str(i))
            role, _ = classify_material_semantic(material, name, j)
            if role == 'hair':
                attrs = p['attributes']
                key = tuple(sorted(attrs.items()))
                if key not in cache:
                    cache[key] = _positions(glb, world, i, attrs) * 1000 - head
                xyz = cache[key]
                max_chord = mean_chord = None
                ring_count = 0
                if 'TEXCOORD_0' in attrs:
                    uv = glb.read_accessor(attrs['TEXCOORD_0']).astype(float)
                    rings = uv[:, 1]
                    chords = []
                    for rv in np.unique(rings):
                        pts = xyz[rings == rv]
                        if len(pts) < 2:
                            continue
                        if len(pts) <= 64:
                            chords.append(float(np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=-1).max()))
                        else:
                            chords.append(float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))))
                    ring_count = len(chords)
                    if chords:
                        max_chord = round(max(chords), 3)
                        mean_chord = round(float(np.mean(chords)), 3)
                rows.append({
                    'part_index': part_index,
                    'name': name,
                    'material': material,
                    'max_chord_mm': max_chord,
                    'mean_chord_mm': mean_chord,
                    'ring_count': ring_count,
                })
            part_index += 1
    return rows


_EXPOSED_VIEW_YAWS = {
    'front': 0.0,
    'portrait': 12.0,
    'angle': 45.0,
    'right': 90.0,
    'back': 180.0,
    'left': -90.0,
}


def _raster_perspective_ids(tris, labels, cam_pos, right, up, forward, focal_px, size):
    """Vectorized perspective Z-buffer returning (depth_mm, part_id) for all triangles."""
    rel = tris - cam_pos
    depth = rel @ forward
    in_front = (depth > 50.0).all(axis=1)
    if not in_front.any():
        return np.full((size, size), np.inf, dtype=np.float32), np.full((size, size), -1, dtype=np.int32)
    rel = rel[in_front]
    depth = depth[in_front]
    lab = labels[in_front]
    half = size * 0.5
    px = half + (rel @ right) * (focal_px / depth)
    py = half - (rel @ up) * (focal_px / depth)
    xy = np.stack([px, py], axis=2)
    low = np.maximum(np.ceil(xy.min(axis=1)), 0).astype(int)
    high = np.minimum(np.floor(xy.max(axis=1)), size - 1).astype(int)
    span = np.maximum(high - low + 1, 0)
    visible_tri = (span[:, 0] > 0) & (span[:, 1] > 0)
    if not visible_tri.any():
        return np.full((size, size), np.inf, dtype=np.float32), np.full((size, size), -1, dtype=np.int32)
    xy, depth, lab, low, span = xy[visible_tri], depth[visible_tri], lab[visible_tri], low[visible_tri], span[visible_tri]
    areas = span[:, 0].astype(np.int64) * span[:, 1].astype(np.int64)
    prefix = np.r_[0, areas.cumsum()]
    total_cells = int(prefix[-1])
    if total_cells > 120_000_000:
        raise ValueError('EXPOSED_RASTER_BUDGET_EXCEEDED: reduce exposed_size')
    z_buf = np.full(size * size, np.inf, dtype=np.float32)
    id_buf = np.full(size * size, -1, dtype=np.int32)
    for offset in range(0, total_cells, 250_000):
        k = np.arange(offset, min(offset + 250_000, total_cells), dtype=np.int64)
        idx = np.searchsorted(prefix, k, side='right') - 1
        local = k - prefix[idx]
        v, u = np.divmod(local, span[idx, 0])
        x = low[idx, 0] + u
        y = low[idx, 1] + v
        p, q, r = xy[idx].transpose(1, 2, 0)
        ax, ay = q - p
        bx, by = r - p
        det = ax * by - ay * bx
        dx, dy = x - p[0], y - p[1]
        good = np.abs(det) > 1e-8
        den = np.where(good, det, 1.0)
        a = (dx * by - dy * bx) / den
        b = (ax * dy - ay * dx) / den
        inside = good & (a >= -1e-4) & (b >= -1e-4) & (a + b <= 1.0 + 1e-4)
        if not inside.any():
            continue
        ti = idx[inside]
        aa, bb = a[inside], b[inside]
        # Perspective-correct depth interpolation: 1/z is linear in screen space.
        inv_z = (1.0 - aa - bb) / depth[ti, 0] + aa / depth[ti, 1] + bb / depth[ti, 2]
        z_val = (1.0 / inv_z).astype(np.float32)
        pix = (y[inside] * size + x[inside]).astype(np.int64)
        # Sort descending by z so closer samples win when assigning into id_buf.
        order = np.argsort(-z_val)
        pix, z_val, tri_lab = pix[order], z_val[order], lab[ti[order]]
        closer = z_val < z_buf[pix]
        if closer.any():
            # Apply in order so multiple triangles hitting the same pixel in one chunk keep the nearest.
            z_buf[pix[closer]] = z_val[closer]
            id_buf[pix[closer]] = tri_lab[closer]
    return z_buf.reshape(size, size), id_buf.reshape(size, size)


def analyze_exposed_crossings(
    g: Geometry,
    pair_parts: np.ndarray,
    seg: np.ndarray,
    *,
    matched: dict | None = None,
    views: list[str] | None = None,
    size: int = 512,
    fov_deg: float = 15.5,
    distance_mm: float = 1650.0,
    step_mm: float = 1.0,
    min_px: float = 3.0,
    intergroup_only: bool = False,
) -> dict:
    """Filter hair-to-hair crossing segments to surface-exposed visible edges across camera views."""
    selected_views = list(_EXPOSED_VIEW_YAWS) if views is None else list(views)
    unknown = [v for v in selected_views if v not in _EXPOSED_VIEW_YAWS]
    if unknown:
        raise ValueError('INVALID_EXPOSED_VIEWS: ' + ', '.join(unknown))
    if not 128 <= size <= 1024:
        raise ValueError('INVALID_EXPOSED_SIZE: use 128..1024')
    if not len(seg):
        return {
            'size': size, 'fov_deg': fov_deg, 'min_px': min_px, 'intergroup_only': intergroup_only,
            'total_exposed_px': 0.0, 'exposed_pair_count': 0, 'views': {v: {'count': 0, 'total_px': 0.0} for v in selected_views},
            'pairs': [],
        }
    matched = matched or {}

    def part_label(pid):
        name = g.parts[int(pid)]['name']
        return matched[name]['label'] if name in matched else name

    def group_prefix(lbl):
        return lbl.split('.', 1)[0] if '.' in lbl else lbl

    unique_pairs, pair_inv = np.unique(pair_parts, axis=0, return_inverse=True)
    pair_inv = pair_inv.ravel()
    pair_meta = []
    for a_id, b_id in unique_pairs.tolist():
        la, lb = sorted([part_label(a_id), part_label(b_id)])
        same_grp = group_prefix(la) == group_prefix(lb) if (matched and '.' in la and '.' in lb) else False
        pair_meta.append((int(a_id), int(b_id), la, lb, same_grp))

    seg_len = np.linalg.norm(seg[:, 0] - seg[:, 1], axis=1)
    ns = np.maximum(np.ceil(seg_len / step_mm).astype(int), 1)
    si = np.repeat(np.arange(len(seg)), ns)
    starts = np.r_[0, np.cumsum(ns[:-1])]
    t0 = (np.arange(len(si)) - starts[si]) / ns[si]
    t1 = t0 + 1.0 / ns[si]
    delta = seg[si, 1] - seg[si, 0]
    p0 = seg[si, 0] + delta * t0[:, None]
    p1 = seg[si, 0] + delta * t1[:, None]
    mid = 0.5 * (p0 + p1)
    sample_pair_idx = pair_inv[si]
    sample_pa = pair_parts[si, 0]
    sample_pb = pair_parts[si, 1]

    target_y = g.eye_y + 10.5
    focal_px = (size * 0.5) / np.tan(np.radians(fov_deg * 0.5))
    half = size * 0.5
    per_pair_views = [{} for _ in range(len(unique_pairs))]
    view_summary = {}

    for vname in selected_views:
        rad = np.radians(_EXPOSED_VIEW_YAWS[vname])
        out_dir = np.array([np.sin(rad), 0.0, np.cos(rad)], dtype=float)
        forward = -out_dir
        right = np.array([np.cos(rad), 0.0, -np.sin(rad)], dtype=float)
        up = np.array([0.0, 1.0, 0.0], dtype=float)
        cam_pos = out_dir * distance_mm + np.array([0.0, target_y, 0.0], dtype=float)

        z_buf, id_buf = _raster_perspective_ids(g.triangles, g.labels, cam_pos, right, up, forward, focal_px, size)

        rm = mid - cam_pos
        dm = rm @ forward
        keep_front = (mid @ out_dir > -10.0) & (dm > 50.0)
        if not keep_front.any():
            view_summary[vname] = {'count': 0, 'intergroup_count': 0, 'total_px': 0.0}
            continue
        fi = np.flatnonzero(keep_front)
        r0 = p0[fi] - cam_pos
        r1 = p1[fi] - cam_pos
        d0 = r0 @ forward
        d1 = r1 @ forward
        u0 = half + (r0 @ right) * (focal_px / d0)
        v0 = half - (r0 @ up) * (focal_px / d0)
        u1 = half + (r1 @ right) * (focal_px / d1)
        v1 = half - (r1 @ up) * (focal_px / d1)
        um = half + (rm[fi] @ right) * (focal_px / dm[fi])
        vm = half - (rm[fi] @ up) * (focal_px / dm[fi])
        ln = np.hypot(u1 - u0, v1 - v0)

        iu = np.rint(um).astype(int)
        iv = np.rint(vm).astype(int)
        in_bounds = (iu >= 1) & (iu < size - 1) & (iv >= 1) & (iv < size - 1) & (ln > 1e-3)
        if not in_bounds.any():
            view_summary[vname] = {'count': 0, 'intergroup_count': 0, 'total_px': 0.0}
            continue
        fi = fi[in_bounds]
        iu, iv = iu[in_bounds], iv[in_bounds]
        u0, v0, u1, v1, ln = u0[in_bounds], v0[in_bounds], u1[in_bounds], v1[in_bounds], ln[in_bounds]
        dm_f = dm[fi]

        # Sample must be at or in front of the nearest rasterized surface (allowing 1.2 mm depth tolerance).
        surf_z = z_buf[iv, iu]
        near_surf = dm_f <= surf_z + 1.2
        if not near_surf.any():
            view_summary[vname] = {'count': 0, 'intergroup_count': 0, 'total_px': 0.0}
            continue
        fi = fi[near_surf]
        iu, iv = iu[near_surf], iv[near_surf]
        u0, v0, u1, v1, ln = u0[near_surf], v0[near_surf], u1[near_surf], v1[near_surf], ln[near_surf]

        # Check ±1 px perpendicular to the projected segment: both intersecting parts must appear on opposite sides.
        du = (u1 - u0) / ln
        dv = (v1 - v0) / ln
        pu = np.rint(-dv).astype(int)
        pv = np.rint(du).astype(int)
        # Fallback if rounding gave (0, 0)
        zero_p = (pu == 0) & (pv == 0)
        pu[zero_p] = 1
        id_l = id_buf[np.clip(iv - pv, 0, size - 1), np.clip(iu - pu, 0, size - 1)]
        id_r = id_buf[np.clip(iv + pv, 0, size - 1), np.clip(iu + pu, 0, size - 1)]
        pa = sample_pa[fi]
        pb = sample_pb[fi]
        exposed = ((id_l == pa) & (id_r == pb)) | ((id_l == pb) & (id_r == pa))
        if not exposed.any():
            view_summary[vname] = {'count': 0, 'intergroup_count': 0, 'total_px': 0.0}
            continue
        weights = np.bincount(sample_pair_idx[fi[exposed]], weights=ln[exposed], minlength=len(unique_pairs))
        v_count = v_inter = 0
        v_sum = 0.0
        for k in np.flatnonzero(weights >= min_px):
            if intergroup_only and pair_meta[k][4]:
                continue
            px_val = round(float(weights[k]), 2)
            per_pair_views[k][vname] = px_val
            v_count += 1
            if not pair_meta[k][4]:
                v_inter += 1
            v_sum += px_val
        view_summary[vname] = {'count': v_count, 'intergroup_count': v_inter, 'total_px': round(v_sum, 2)}

    rows = []
    for k, vdict in enumerate(per_pair_views):
        if not vdict:
            continue
        a_id, b_id, la, lb, same_grp = pair_meta[k]
        total_px = round(sum(vdict.values()), 2)
        rows.append({
            'parts': [g.parts[a_id]['name'], g.parts[b_id]['name']],
            'strand_labels': [la, lb],
            'same_group': same_grp,
            'total_exposed_px': total_px,
            'views': vdict,
        })
    rows.sort(key=lambda r: (-r['total_exposed_px'], r['strand_labels']))
    return {
        'size': size,
        'fov_deg': fov_deg,
        'min_px': min_px,
        'intergroup_only': intergroup_only,
        'total_exposed_px': round(sum(r['total_exposed_px'] for r in rows), 2),
        'exposed_pair_count': len(rows),
        'views': view_summary,
        'pairs': rows[:60],
    }


def analyze_silhouette_gaps(
    g: Geometry,
    *,
    views: list[str] | None = None,
    size: int = 512,
    fov_deg: float = 15.5,
    distance_mm: float = 1650.0,
    box: list[int] | None = None,
    matched: dict | None = None,
) -> dict:
    """Measure interior see-through background gaps from perspective camera views."""
    selected_views = list(_EXPOSED_VIEW_YAWS) if views is None else list(views)
    unknown = [v for v in selected_views if v not in _EXPOSED_VIEW_YAWS]
    if unknown:
        raise ValueError('INVALID_SILHOUETTE_GAP_VIEWS: ' + ', '.join(unknown))
    if not 128 <= size <= 1024:
        raise ValueError('INVALID_SILHOUETTE_GAP_SIZE: use 128..1024')
    if box is not None:
        if (len(box) != 4 or not all(type(v) is int for v in box)
                or not (0 <= box[0] < box[2] <= size and 0 <= box[1] < box[3] <= size)):
            raise ValueError('INVALID_SILHOUETTE_GAP_BOX: supply [x0, y0, x1, y1] within 0..size')
        x0, y0, x1, y1 = box
    else:
        x0, y0, x1, y1 = 0, 0, size, size

    matched = matched or {}

    def _part_ref(pid):
        if pid < 0 or pid >= len(g.parts):
            return None, None
        name = g.parts[int(pid)]['name']
        return name, (matched[name]['label'] if name in matched else None)

    target_y = g.eye_y + 10.5
    focal_px = (size * 0.5) / np.tan(np.radians(fov_deg * 0.5))
    view_results = {}
    total_gap_px = 0
    overall_max_w = 0

    for vname in selected_views:
        rad = np.radians(_EXPOSED_VIEW_YAWS[vname])
        out_dir = np.array([np.sin(rad), 0.0, np.cos(rad)], dtype=float)
        forward = -out_dir
        right = np.array([np.cos(rad), 0.0, -np.sin(rad)], dtype=float)
        up = np.array([0.0, 1.0, 0.0], dtype=float)
        cam_pos = out_dir * distance_mm + np.array([0.0, target_y, 0.0], dtype=float)

        _, id_buf = _raster_perspective_ids(g.triangles, g.labels, cam_pos, right, up, forward, focal_px, size)
        fg = id_buf >= 0
        # Interior see-through gaps: background pixels horizontally bounded by foreground on both sides.
        left_fg = np.logical_or.accumulate(fg, axis=1)
        right_fg = np.logical_or.accumulate(fg[:, ::-1], axis=1)[:, ::-1]
        interior_gap = (~fg) & left_fg & right_fg
        zone = interior_gap[y0:y1, x0:x1]

        spans = []
        gap_rows = 0
        gap_px = 0
        max_w = 0
        for ry in np.flatnonzero(zone.any(axis=1)):
            gap_rows += 1
            row = zone[ry]
            changes = np.diff(np.r_[0, row.astype(np.int8), 0])
            starts = np.flatnonzero(changes == 1)
            ends = np.flatnonzero(changes == -1)
            full_y = int(y0 + ry)
            for s_idx, e_idx in zip(starts.tolist(), ends.tolist()):
                w = e_idx - s_idx
                gap_px += w
                if w > max_w:
                    max_w = w
                full_x0 = x0 + s_idx
                full_x1 = x0 + e_idx
                left_pid = int(id_buf[full_y, full_x0 - 1]) if full_x0 > 0 else -1
                right_pid = int(id_buf[full_y, full_x1]) if full_x1 < size else -1
                mn_name, mn_strand = _part_ref(left_pid)
                pl_name, pl_strand = _part_ref(right_pid)
                entry = {
                    'x_px': full_x0,
                    'y_px': full_y,
                    'width_px': w,
                    'minus_x_part': mn_name,
                    'plus_x_part': pl_name,
                }
                if matched:
                    entry['minus_x_strand'] = mn_strand
                    entry['plus_x_strand'] = pl_strand
                spans.append(entry)
        spans.sort(key=lambda r: (-r['width_px'], r['y_px'], r['x_px']))
        total_gap_px += gap_px
        if max_w > overall_max_w:
            overall_max_w = max_w
        view_results[vname] = {
            'gap_pixels': gap_px,
            'max_width_px': max_w,
            'gap_rows': gap_rows,
            'span_count': len(spans),
            'spans': spans[:20],
        }

    return {
        'size': size,
        'fov_deg': fov_deg,
        'box': list(box) if box is not None else None,
        'total_gap_pixels': total_gap_px,
        'max_width_px': overall_max_w,
        'views': view_results,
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
    include_strand_widths: bool = False,
    exposed_views: list[str] | None = None,
    exposed_size: int = 512,
    exposed_min_px: float = 3.0,
    intergroup_only: bool = False,
    silhouette_gap_views: list[str] | None = None,
    silhouette_gap_size: int = 512,
    silhouette_gap_box: list[int] | None = None,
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
    matched = {}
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
    if intergroup_only and target == 'hair' and matched:
        def _grp(lbl):
            return lbl.split('.', 1)[0] if (lbl and '.' in lbl) else lbl
        result['colliding_parts'] = [
            row for row in result['colliding_parts']
            if not (row.get('strand_labels') and _grp(row['strand_labels'][0]) == _grp(row['strand_labels'][1]))
        ]
    if include_coverage:
        focus = focus_mm if focus_mm is not None else [-130.0, 100.0, 70.0]
        if len(focus) != 3 or not all(np.isfinite(v) for v in focus) or focus[0] >= focus[1] or focus[2] <= 0:
            raise ValueError('INVALID_COVERAGE_FOCUS: supply [low_y_mm, high_y_mm, half_width_mm]')
        grid = Grid.around([g], pitch_mm)
        view = project(g, grid)
        focus_mask = ((grid.y[:, None] >= focus[0]) & (grid.y[:, None] <= focus[1]) &
                      (np.abs(grid.x) <= focus[2]))
        gap = view['gap'] & focus_mask
        scalp = view['scalp']
        scalp_area = _area(scalp, grid)
        covered = _area(scalp & view['covered'], grid)
        rows = _opening_rows(gap, view, grid, g.parts)
        def _part_ref(pid):
            if pid is None or pid < 0 or pid >= len(g.parts):
                return None, None
            name = g.parts[pid]['name']
            return name, (matched[name]['label'] if name in matched else None)
        top_openings = []
        for row in sorted(rows, key=lambda r: (-r['width_mm'], r['y_mm'], r['x_mm']))[:20]:
            mn_name, mn_strand = _part_ref(row['minus_x_part'])
            pl_name, pl_strand = _part_ref(row['plus_x_part'])
            entry = {
                'x_mm': round(row['x_mm'], 2), 'y_mm': round(row['y_mm'], 2),
                'width_mm': round(row['width_mm'], 2),
                'minus_x_part': mn_name, 'plus_x_part': pl_name,
                'behind': row['behind'],
            }
            if matched:
                entry['minus_x_strand'] = mn_strand
                entry['plus_x_strand'] = pl_strand
            top_openings.append(entry)
        result['coverage'] = {
            'pitch_mm': pitch_mm,
            'focus_mm': list(focus),
            'scalp_projection_mm2': scalp_area,
            'scalp_uncovered_mm2': round(scalp_area - covered, 3),
            'scalp_covered_percent': round(100 * covered / scalp_area, 3) if scalp_area else None,
            'gap_mm2': _area(gap, grid),
            'no_hair_mm2': _area(gap & (view['layers'] == 0), grid),
            'max_gap_mm': max((r['width_mm'] for r in rows), default=0),
            'opening_count': len(rows),
            'openings': top_openings,
        }
    if include_strand_widths:
        widths = measure_strand_widths(path, g)
        if matched:
            for row in widths:
                if row['name'] in matched:
                    row['strand_label'] = matched[row['name']]['label']
        result['strand_widths_mm'] = widths
    if exposed_views is not None:
        if target != 'hair':
            raise ValueError('EXPOSED_VIEWS_HAIR_TARGET_REQUIRED: use target="hair" with exposed_views')
        pair_parts = np.sort(scoped_labels[pairs], axis=1) if len(seg) else np.empty((0, 2), int)
        result['exposed_crossings'] = analyze_exposed_crossings(
            g, pair_parts, seg,
            matched=matched,
            views=exposed_views if len(exposed_views) else None,
            size=exposed_size,
            min_px=exposed_min_px,
            intergroup_only=intergroup_only,
        )
    if silhouette_gap_views is not None:
        result['silhouette_gaps'] = analyze_silhouette_gaps(
            g,
            views=silhouette_gap_views if len(silhouette_gap_views) else None,
            size=silhouette_gap_size,
            box=silhouette_gap_box,
            matched=matched,
        )
    return result
