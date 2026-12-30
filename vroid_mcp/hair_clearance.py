"""Separate two explicit, ordered sets of unmerged VRM hair meshes."""
from __future__ import annotations

import hashlib
import json
import struct

import numpy as np

from .garments.glb_reader import read_glb
from .hair_geometry import (
    _candidates_bipartite_indices, _positions, _world_matrices, load_geometry, proper_segments,
)


def _cross(a, b):
    return a[..., 0]*b[..., 1] - a[..., 1]*b[..., 0]


def _overlap(a, b):
    """Depth differences at the extrema of every projected triangle overlap.

    Depth on either triangle is affine. Its difference reaches a maximum
    at an enclosed vertex or an intersection of two projected edges.
    """
    for src, dst, sign in ((a, b, 1), (b, a, -1)):
        p, q, r = dst.transpose(1, 0, 2)
        u, v = q - p, r - p
        den = _cross(u, v)
        ok = np.abs(den) > 1e-10
        delta = src - p[:, None]
        den = np.where(ok, den, 1)[:, None]
        s = _cross(delta, v[:, None]) / den
        t = _cross(u[:, None], delta) / den
        i, j = np.nonzero(ok[:, None] & (s >= -1e-9) & (t >= -1e-9) & (s+t <= 1+1e-9))
        depth = p[i, 2] + s[i, j]*u[i, 2] + t[i, j]*v[i, 2]
        yield i, sign*(depth-src[i, j, 2])

    a0, b0 = a[:, :, None], b[:, None, :]
    u, v = np.roll(a0, -1, 1)-a0, np.roll(b0, -1, 2)-b0
    den = _cross(u, v)
    ok = np.abs(den) > 1e-10
    den = np.where(ok, den, 1)
    s, t = _cross(b0-a0, v)/den, _cross(b0-a0, u)/den
    ids = np.nonzero(ok & (s >= -1e-9) & (s <= 1+1e-9) & (t >= -1e-9) & (t <= 1+1e-9))
    i, j, k = ids
    x = a[i, j, 2] + s[ids]*u[i, j, 0, 2]
    y = b[i, k, 2] + t[ids]*v[i, 0, k, 2]
    yield i, y-x


def _contacts(outer, inner, direction, margin):
    side = np.cross(direction, np.eye(3)[np.argmin(abs(direction))])
    side /= np.linalg.norm(side)
    basis = np.stack([side, np.cross(direction, side), direction], axis=1)
    tri = np.concatenate((outer, inner)) @ basis
    lo, hi = tri.min(1), tri.max(1)
    # Only test surfaces in the direction of travel, including the clearance.
    n = len(outer)
    hi[:n, 2] = np.inf
    lo[:n, 2] -= margin
    for i, j in _candidates_bipartite_indices(lo, hi, np.arange(n), np.arange(n, len(tri))):
        if i[0] >= n:
            i, j = j, i
        for start in range(0, len(i), 16384):
            a, b = i[start:start+16384], j[start:start+16384]
            for ids, gap in _overlap(tri[a], tri[b]):
                mask = gap > -margin
                if mask.any():
                    yield a[ids[mask]], gap[mask]+margin


def _solve(vertices, faces, inner, direction, margin, limit, radius):
    # Give all three corners the maximum required translation on their
    # triangle. Linear interpolation then covers even edge/edge contacts.
    need = np.zeros(len(faces))
    for ids, depth in _contacts(vertices[faces], inner, direction, margin):
        np.maximum.at(need, ids, depth)
    height = np.zeros(len(vertices))
    np.maximum.at(height, faces, need[:, None])
    # Translate coincident seam vertices equally. Spread a peak to nearby
    # vertices in the projection plane, preserving the strand thickness.
    uv = vertices - (vertices @ direction)[:, None]*direction
    active = np.flatnonzero(height > 0)
    lift = np.zeros(len(vertices))
    grad = np.zeros_like(vertices)
    for start in range(0, len(active), 128):
        ids = active[start:start+128]
        delta = uv[:, None] - uv[ids]
        weight = np.exp(-np.einsum('ijk,ijk->ij', delta, delta)/(2*radius**2))*height[ids]
        best = weight.argmax(1)
        value = weight[np.arange(len(vertices)), best]
        take = value > lift
        lift[take] = value[take]
        grad[take] = -value[take, None]*delta[take, best[take]]/radius**2
    grad[lift >= limit] = 0
    return np.minimum(lift, limit), grad, float(need.max())

def select_layers(parts, outer, inner):
    """Return unambiguous hand-drawn hair part IDs in the requested order."""
    names = [p['name'] for p in parts if p['role'] == 'hair']
    if not outer or not inner or len(set(outer + inner)) != len(outer) + len(inner):
        raise ValueError('Expected two disjoint nonempty lists of unique hair names')
    if len(outer) + len(inner) > 64:
        raise ValueError('Select at most 64 strands per pass')
    lookup = {p['name']: i for i, p in enumerate(parts) if p['role'] == 'hair'}
    for name in outer + inner:
        if names.count(name) != 1:
            raise ValueError('Missing or ambiguous hair mesh: ' + name)
    return [lookup[k] for k in outer], [lookup[k] for k in inner]


def crossing_stats(a, b):
    t = np.concatenate((a, b))
    count, length = 0, 0.0
    for i, j in _candidates_bipartite_indices(t.min(1), t.max(1), np.arange(len(a)),
                                               np.arange(len(a), len(t))):
        _, seg = proper_segments(t[i], t[j])
        count += len(seg)
        length += np.linalg.norm(seg[:, 0]-seg[:, 1], axis=1).sum()
    return dict(segments=count, length_mm=round(float(length), 5))


def _append(glb, blob, attr, key, data):
    """Copy on write, even for interleaved or shared source accessors."""
    doc = glb.gltf
    values = np.asarray(data, dtype='<f4')
    if not np.isfinite(values).all():
        raise ValueError('Invalid transformed hair attributes')
    views, acc = doc['bufferViews'], doc['accessors']
    blob.extend(bytes(-len(blob) % 4))
    views.append(dict(buffer=0, byteOffset=len(blob), byteLength=values.nbytes, target=34962))
    blob.extend(values.tobytes())
    attr[key] = len(acc)
    acc.append(dict(bufferView=len(views)-1, componentType=5126, count=len(values),
                    type='VEC'+str(values.shape[1]), min=values.min(0).tolist(), max=values.max(0).tolist()))


def _pack(doc, blob):
    doc['buffers'][0]['byteLength'] = len(blob)
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    raw += b' ' * (-len(raw) % 4)
    blob.extend(bytes(-len(blob) % 4))
    return (struct.pack('<4sIII4s', b'glTF', 2, 28+len(raw)+len(blob), len(raw), b'JSON')
            + raw + struct.pack('<I4s', len(blob), b'BIN\0') + blob)


def _deform(glb, blob, world, part, head, inner, direction, share, margin, limit, radius):
    doc = glb.gltf
    ni = part['node']
    node = doc['nodes'][ni]
    if sum(n.get('mesh') == node['mesh'] for n in doc['nodes']) != 1:
        raise ValueError('Cannot edit an instanced hair mesh')
    mesh = doc['meshes'][node['mesh']]
    prim = mesh['primitives'][part['primitive']]
    if len(mesh['primitives']) != 1 or prim.get('targets') or prim.get('extensions'):
        raise ValueError('Expected a single uncompressed primitive without hair morphs')
    attrs = prim['attributes']
    raw = glb.read_accessor(attrs['POSITION']).astype(float)
    if len(raw) > 4096:
        raise ValueError('Expected an unmerged strand of at most 4096 vertices')
    idx = glb.read_accessor(prim['indices']) if 'indices' in prim else np.arange(len(raw))
    faces = idx.reshape(-1, 3)
    vertices = _positions(glb, world, ni, attrs)*1000-head
    lift, grad, peak = _solve(vertices, faces, inner, direction, margin, limit/share, radius)
    lift *= share
    grad *= share
    result = vertices
    if lift.max() > 0:
        # Map world translation and its derivative into the mesh bind space.
        if 'skin' in node:
            skin = doc['skins'][node['skin']]
            ibm = glb.read_accessor(skin['inverseBindMatrices'])
            bind = np.array([(world[j] @ m.reshape(4, 4).T)[:3, :3] for j, m in zip(skin['joints'], ibm)])
            weights = glb.read_accessor(attrs['WEIGHTS_0']).astype(float)
            weights /= weights.sum(1, keepdims=True)
            linear = np.einsum('ij,ijkl->ikl', weights, bind[glb.read_accessor(attrs['JOINTS_0'])])
        else:
            linear = np.broadcast_to(world[ni][:3, :3], (len(raw), 3, 3))
        local = np.linalg.inv(linear) @ direction
        slope = np.einsum('ij,ijk->ik', grad, linear)
        pos = np.asarray(raw + lift[:, None]*local/1000, dtype='<f4')
        _append(glb, blob, attrs, 'POSITION', pos)
        # Re-evaluate the rounded float32 data before accepting the candidate.
        result = vertices + np.einsum('ijk,ik->ij', linear, pos-raw)*1000
        # A shear I+d*g^T (g perpendicular to d) has inverse I-d*g^T.
        for key in ('NORMAL', 'TANGENT'):
            if key not in attrs:
                continue
            data = glb.read_accessor(attrs[key]).astype(float)
            vec = data[:, :3]
            u, v = (-slope, local) if key == 'NORMAL' else (local, slope)
            vec += u * (vec*v).sum(1, keepdims=True)
            vec /= np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-15)
            _append(glb, blob, attrs, key, data)
    return result[faces], dict(name=part['name'], peak_mm=round(float(lift.max()), 4),
                               required_mm=round(peak*share, 4), limited=peak*share > limit)


def separate_layers(path, outer, inner, direction, *, clearance_mm=2., max_move_mm=15.,
                    spread_mm=16., inner_share=0., output=None):
    direction = np.asarray(direction, dtype=float)
    norm = np.linalg.norm(direction)
    if direction.shape != (3,) or not np.isfinite(norm) or norm < 1e-8:
        raise ValueError('Expected a finite nonzero outward direction')
    direction = direction/norm
    if not (0.05 <= clearance_mm <= 20 and 0 < max_move_mm <= 50 and
            1 <= spread_mm <= 100 and 0 <= inner_share <= 1):
        raise ValueError('Invalid layer separation settings')
    g = load_geometry(path)
    glb = read_glb(path)
    if glb.sha256 != g.digest:
        raise ValueError('Source changed while reading')
    doc = glb.gltf
    if len(doc['buffers']) != 1 or 'uri' in doc['buffers'][0]:
        raise ValueError('Expected one embedded buffer')
    world = _world_matrices(doc)
    a, b = select_layers(g.parts, outer, inner)
    ma, mb = np.isin(g.labels, a), np.isin(g.labels, b)
    skin = np.array([p['role'] in ('face_skin', 'body_skin') for p in g.parts])[g.labels]
    neighbors = np.array([p['role'] == 'hair' for p in g.parts])[g.labels] & ~(ma | mb)

    def inspect(t):
        return dict(layers=crossing_stats(t[ma], t[mb]),
                    skin=crossing_stats(t[ma | mb], t[skin]),
                    neighbors=crossing_stats(t[ma | mb], t[neighbors]))

    blob = bytearray(glb.binary)
    t = g.triangles.copy()
    moves = []
    for group, fixed, dr, share in ((a, mb, direction, 1-inner_share), (b, ma, -direction, inner_share)):
        if not share:
            continue
        backing = g.triangles[fixed]
        for pid in group:
            updated, row = _deform(glb, blob, world, g.parts[pid], g.head_mm, backing,
                                   dr, share, clearance_mm, max_move_mm, spread_mm)
            t[g.labels == pid] = updated
            moves.append(row)
    before, after = inspect(g.triangles), inspect(t)
    problems = []
    if after['layers']['segments']:
        problems.append('remaining_layer_crossings')
    if after['skin']['segments']:
        problems.append('skin_crossings')
    residual = max((float(depth.max()) for _, depth in
                    _contacts(t[ma], t[mb], direction, clearance_mm)), default=0.)
    if residual > .001:
        problems.append('insufficient_clearance')
    report = dict(source_sha256=g.digest, outer=outer, inner=inner, direction=direction.tolist(),
                  clearance_mm=clearance_mm, max_move_mm=max_move_mm, spread_mm=spread_mm,
                  inner_share=inner_share, before=before, after=after, moves=moves,
                  clearance_shortfall_mm=round(residual, 5), blockers=problems, written=False,
                  scope='Rest pose, projected clearance along direction. Check neighboring layers and motion separately.')
    if output is not None and not problems:
        payload = _pack(doc, blob)
        with output.open('xb') as f:
            f.write(payload)
        report.update(written=True, filename=output.name, sha256=hashlib.sha256(payload).hexdigest())
    return report
