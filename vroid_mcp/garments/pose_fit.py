"""基于编辑态骨点划分衣物区域，跟踪原生 BakeMesh 的同一批顶点。"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from ..wear_fit import Surface, sub, norm2
from ..wear_paths import wear_input
from ..wear_reference import validate_wear_reference


REGIONS = ('shoulder_L', 'armpit_L', 'cuff_L', 'shoulder_R', 'armpit_R', 'cuff_R',
           'waist', 'hem')


def _world(mesh):
    matrix = np.asarray(mesh['world_matrix'], dtype=float)
    return np.asarray(mesh['positions']) @ matrix[:3, :3].T + matrix[:3, 3]


def _unit(vector):
    length = np.linalg.norm(vector)
    if length < 1e-6:
        raise ValueError('Coincident anatomical landmarks')
    return vector / length


def _meshes(data):
    result = {m['name']: m for m in data['garments']}
    body = next((m for m in data.get('base_meshes', []) if m['name'] == 'Body'), None)
    if body is None or 'Body' in result:
        raise ValueError('Recapture with include_base_meshes=true and a unique base Body')
    result['Body'] = body
    return result


def _landmarks(data, body):
    bones = {b['id']: b for b in data['bones']}
    points = {}
    for index in body['bone_ids']:
        b = bones[index]
        if b['name'].startswith('J_Bip_'):
            name = b['name'][6:]
            point = np.array(b['world_matrix'])[:3, 3]
            if name in points and not np.allclose(points[name], point):
                raise ValueError('Ambiguous Body landmark: ' + name)
            points[name] = point
    required = {'C_Hips', 'C_Spine', 'C_Neck'}
    required.update(s + '_' + joint for s in 'LR' for joint in ('UpperArm', 'LowerArm', 'Hand'))
    if not required <= points.keys():
        raise ValueError('Missing VRoid Body landmarks: ' + str(sorted(required - points.keys())))
    return points


def _zones(points, xyz):
    # 使用躯干长度和前臂长度作尺度，不复用某个角色的绝对坐标。
    hip = points['C_Hips']
    up = _unit(points['C_Neck'] - hip)
    height = np.linalg.norm(points['C_Neck'] - hip)
    across = points['R_UpperArm'] - points['L_UpperArm']
    right = _unit(across - up * (across @ up))
    front = np.cross(right, up)
    d = (xyz - hip) / height
    y, x, z = d @ up, d @ right, d @ front
    result = {}
    for side in 'LR':
        shoulder = points[side + '_UpperArm']
        elbow, wrist = points[side + '_LowerArm'], points[side + '_Hand']
        arm = _unit(elbow - shoulder)
        hand = _unit(wrist - elbow)
        if abs(arm @ right) < .7 or abs(hand @ right) < .65:
            raise ValueError('Capture the first reference in the native horizontal-arm edit pose')
        upper = (xyz - shoulder) / height
        along = upper @ arm
        radial = upper - along[:, None] * arm
        cap = ((along >= -.19) & (along <= .34) &
               (np.linalg.norm(radial, axis=1) <= .31) & ((x if side == 'R' else -x) > 0))
        under = (radial @ up) < -.035
        result['shoulder_' + side] = cap & ~under
        result['armpit_' + side] = cap & under
        fore = (xyz - wrist) / np.linalg.norm(wrist - elbow)
        axial = fore @ hand
        result['cuff_' + side] = ((axial >= -.30) & (axial <= .12) &
                                  (np.linalg.norm(fore - axial[:, None] * hand, axis=1) <= .40))
    waist = float((points['C_Spine'] - hip) @ up / height) + .06
    radius = np.hypot(x, z)
    result['waist'] = (np.abs(y - waist) <= .125) & (radius <= .64)
    # 分扇区沿衣物下沿取样，保留前后长短不同的衣摆。
    sector = np.floor((np.arctan2(z, x) + np.pi) * (6 / np.pi)).astype(int) % 12
    low = (y < waist + .1) & (radius <= 1.35)
    hem = np.zeros(len(y), dtype=bool)
    for k in np.unique(sector[low]):
        idx = np.flatnonzero(low & (sector == k))
        hem[idx] = y[idx] <= np.min(y[idx]) + .10
    result['hem'] = hem
    return result


def _profile(key, group, positions, bones):
    # 相对关节的轴向位置与半径，避免将整个人物的平移或转身当作衣物滑移。
    side = key[-1]
    if key.startswith('cuff'):
        origin = bones[side + '_Hand']
        axis = _unit(origin - bones[side + '_LowerArm'])
        reference = 'wrist_toward_hand'
    elif key.startswith(('shoulder', 'armpit')):
        origin = bones[side + '_UpperArm']
        axis = _unit(bones[side + '_LowerArm'] - origin)
        reference = 'shoulder_toward_elbow'
    else:
        origin = bones['C_Hips']
        axis = _unit(bones['C_Neck'] - origin)
        reference = 'hips_toward_neck'
    relative = np.array([positions[n][i] for n, i in group['vertices']]) - origin
    axial = relative @ axis
    radius = np.linalg.norm(relative - axial[:, None] * axis, axis=1)
    return dict(axis=reference, axial_median_mm=round(float(np.median(axial))*1000, 3),
                radius_p95_mm=round(float(np.percentile(radius, 95))*1000, 3))


def _fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                     separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def _identity(data, meshes):
    if not data.get('wear_token') or not data.get('item_id'):
        raise ValueError('Missing native item identity')
    # 预览会重建渲染器和骨表。跨模式使用拓扑与 UV，同一预览模式另查源顶点和权重。
    shapes = {name: (len(m['positions']), m['triangles'], m['uv0']) for name, m in meshes.items()}
    return (data['wear_token'], data['item_id'], data.get('coordinate_system'),
            _fingerprint(data.get('base_body_occlusion')), _fingerprint(shapes))


def _binding(data, meshes):
    names = {b['id']: b['name'] for b in data['bones']}
    return _fingerprint({name: [m['source_positions'], m['bindposes'], m['weights'],
                                [names[i] for i in m['bone_ids']]] for name, m in meshes.items()})


def _selection(data, meshes, names, limit):
    vertices = []
    coords = []
    adjacency = {}
    for name in names:
        mesh = meshes[name]
        triangles = np.array(mesh['triangles'], dtype=int).reshape(-1, 3)
        ids = np.unique(triangles)
        vertices.extend((name, int(i)) for i in ids)
        coords.append(_world(mesh)[ids])
        adjacency[name] = triangles
    if not vertices:
        raise ValueError('No garment triangles')
    zones = _zones(_landmarks(data, meshes['Body']), np.concatenate(coords))
    bones = {b['id']: b['name'] for b in data['bones']}
    selected = {}
    for key, mask in zones.items():
        idx = np.flatnonzero(mask)
        samples = idx[np.linspace(0, len(idx)-1, min(len(idx), limit), dtype=int)]
        chosen = [vertices[i] for i in samples]
        weights = []
        for name, i in chosen:
            g = meshes[name]
            w = g['weights'][i]
            weights.append(sum(v for j, v in zip(w['indices'], w['weights'])
                               if any(t in bones[g['bone_ids'][j]] for t in
                                      ('_Shoulder', '_UpperArm', '_LowerArm', '_Hand'))))
        edges = set()
        for name in names:
            ids = [i for n, i in chosen if n == name]
            chosen_ids = set(ids)
            if not ids:
                continue
            tris = adjacency[name]
            for a, b, c in tris[np.isin(tris, ids).any(axis=1)].tolist():
                for i, j in ((a,b), (b,c), (c,a)):
                    if i != j and (i in chosen_ids or j in chosen_ids):
                        edges.add((name, min(i,j), max(i,j)))
        sampled_edges = sorted(edges)
        if len(sampled_edges) > limit*4:
            sampled_edges = [sampled_edges[i] for i in np.linspace(0,len(edges)-1,limit*4,dtype=int)]
        selected[key] = dict(vertices=chosen, edges=sampled_edges, candidates=len(idx),
                             arm_weight_max=round(max(weights), 4) if weights else None)
    return selected


def _surface(mesh):
    xyz = _world(mesh)
    faces = np.array(mesh['triangles'], dtype=int).reshape(-1, 3)
    tri = xyz[faces]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    valid = np.flatnonzero(area > 1e-12)
    if not len(valid):
        raise ValueError('Empty or degenerate comparison surface')
    # 采用原生烘焙法线的逆转置，避免假设导出面的绕序或均匀缩放。
    matrix = np.array(mesh['world_matrix'])[:3, :3]
    if abs(np.linalg.det(matrix)) < 1e-12:
        raise ValueError('Singular target transform')
    normals = np.asarray(mesh['normals']) @ np.linalg.inv(matrix)
    averaged = normals[faces[valid]].mean(axis=1)
    return Surface(tri[valid].tolist()), valid, averaged


def _measure(group, world, surface, clearance):
    tree, face_ids, normals = surface
    gaps = []
    inward = []
    nearest = None
    uncertain = 0
    for name, i in group['vertices']:
        point = world[name][i]
        distance, face, hit = tree.nearest(point)
        mm = 1000 * distance
        normal = normals[face]
        length = np.linalg.norm(normal)
        projection = float(normal @ sub(point, hit)) * 1000 / length if length > 1e-8 else None
        if projection is None or abs(projection) < mm * .5:
            uncertain += 1
        elif projection < -.5:
            inward.append((projection, name, i, int(face_ids[face])))
        if not gaps or mm < min_gap:
            min_gap = mm
            nearest = dict(mesh=name, vertex=i, target_triangle=int(face_ids[face]),
                           world_m=[round(v, 6) for v in point])
        gaps.append(mm)
    tested = 0
    crossing = 0
    examples = []
    for name, a, b in group['edges']:
        p = world[name][a]
        direction = sub(world[name][b], p)
        length = math.sqrt(norm2(direction))
        if length < 1e-7:
            continue
        # 射线单位为米。略过两端，避免把共面或端点贴合计为穿越。
        tested += 1
        unit = tuple(x / length for x in direction)
        t, face = tree.ray_hit(p, unit)
        if t is not None and t < length - 1e-6:
            crossing += 1
            if len(examples) < 3:
                examples.append(dict(mesh=name, edge=[a, b], target_triangle=int(face_ids[face]),
                                     world_m=[round(v + t*u, 6) for v, u in zip(p, unit)],
                                     distance_mm=round(t*1000, 3)))
    worst = None
    if inward:
        value, name, index, face = min(inward)
        worst = dict(mesh=name, vertex=index, target_triangle=face, projection_mm=round(value, 3))
    return dict(samples=len(gaps), min_mm=round(min_gap, 3), median_mm=round(float(np.median(gaps)), 3),
                near_samples=sum(g < clearance for g in gaps), closest=nearest,
                inward_candidates=len(inward), worst_inward=worst, uncertain_normals=uncertain,
                tested_edges=tested, crossing_edges=crossing, crossings=examples)


def _read(path):
    if path.stat().st_size > 128*1024*1024:
        raise ValueError('Reference exceeds 128 MiB')
    raw = path.read_bytes()
    data = json.loads(raw)
    validate_wear_reference(data)
    return data, hashlib.sha256(raw).hexdigest()


def analyze(lab: Path, references: list[str], mesh_names: list[str], lower_mesh: str | None = None,
            sample_limit: int = 128, clearance_mm: float = 3.0):
    if not 2 <= len(references) <= 8 or len(set(references)) != len(references):
        raise ValueError('Use 2..8 distinct reference files')
    if not 1 <= len(mesh_names) <= 16 or len(set(mesh_names)) != len(mesh_names):
        raise ValueError('Choose 1..16 distinct garment renderers')
    if lower_mesh in mesh_names or 'Body' in mesh_names or lower_mesh == 'Body':
        raise ValueError('Body and the optional lower garment must be separate targets')
    if type(sample_limit) is not int or not 16 <= sample_limit <= 512 or not 0 < clearance_mm <= 50:
        raise ValueError('Invalid sampling settings')
    captures = []
    seen = set()
    binding = None
    regions = {}
    for index, filename in enumerate(references):
        data, sha = _read(wear_input(lab, filename, ('.json',)))
        source = 'native_edit' if index == 0 else 'native_preview'
        if data.get('pose_source') != source:
            raise ValueError('Expected native_edit first, then native_preview captures')
        frame = data.get('frame')
        if type(frame) is not int or frame in seen:
            raise ValueError('Missing or repeated native frame')
        seen.add(frame)
        meshes = _meshes(data)
        identity = _identity(data, meshes)
        if index == 0:
            baseline = identity
            if not set(mesh_names + ([lower_mesh] if lower_mesh else [])) <= meshes.keys():
                raise ValueError('Unknown renderer in edit reference')
            selected = _selection(data, meshes, sorted(mesh_names), sample_limit)
            for key, group in selected.items():
                regions[key] = dict(candidates=group['candidates'], arm_weight_max=group['arm_weight_max'],
                                    sampled_indices=group['vertices'], poses=[])
        else:
            if identity != baseline:
                raise ValueError('Assembly, item, mask, UV or triangle order changed')
            current = _binding(data, meshes)
            if binding is not None and current != binding:
                raise ValueError('Preview source or skin binding changed')
            binding = current
        if index == 0:
            occlusion = data.get('base_body_occlusion')
        captures.append(dict(filename=filename, sha256=sha, frame=frame, pose_source=source,
                             clip=data.get('selected_preview_clip')))
        world = {n: _world(meshes[n]).tolist() for n in mesh_names}
        landmarks = _landmarks(data, meshes['Body'])
        targets = {'Body': _surface(meshes['Body'])}
        if lower_mesh:
            targets[lower_mesh] = _surface(meshes[lower_mesh])
        for key, group in selected.items():
            if not group['vertices']:
                continue
            measurements = {n: _measure(group, world, s, clearance_mm) for n, s in targets.items()
                            if n == 'Body' or key in ('waist','hem')}
            result = regions[key]
            profile = _profile(key, group, world, landmarks)
            profiles = result.setdefault('profiles', [])
            previous = profiles[0] if profiles else profile
            for metric in ('axial_median_mm', 'radius_p95_mm'):
                profile[metric + '_delta'] = round(profile[metric] - previous[metric], 3)
            profiles.append(profile)
            for n, values in measurements.items():
                ref = result['poses'][0][n] if index else values
                values['median_delta_mm'] = round(values['median_mm'] - ref['median_mm'], 3)
                values['crossing_delta'] = values['crossing_edges'] - ref['crossing_edges']
            result['poses'].append(measurements)
        del meshes, data, world, targets
    for key, region in regions.items():
        poses = region['poses']
        if not poses:
            region['status'] = 'not_sampled'
            continue
        region['status'] = 'measured'
        region['review'] = []
        if key in ('waist','hem') and region['arm_weight_max'] > .01:
            region['review'].append('arm_weight_on_torso')
        region['largest_changes'] = {}
        for metric in ('axial_median_mm_delta', 'radius_p95_mm_delta'):
            i = max(range(1, len(poses)), key=lambda j: abs(region['profiles'][j][metric]))
            region['largest_changes'][metric] = dict(pose=i, mm=region['profiles'][i][metric])
        region['worst_pose'] = {}
        for target in poses[0]:
            worst = max(range(len(poses)), key=lambda i: (
                poses[i][target]['crossing_edges'], poses[i][target]['inward_candidates'],
                poses[i][target]['near_samples'], -poses[i][target]['min_mm']))
            region['worst_pose'][target] = worst
            for metric in ('crossing_edges','inward_candidates','near_samples'):
                if any(p[target][metric] for p in poses):
                    region['review'].append(target + ':' + metric)
    return dict(schema='vroid-pose-fit-v1', wear_token=baseline[0], item_id=baseline[1],
                hidden_body_vertices=(occlusion or {}).get("hidden_vertex_count"),
                correspondence_sha256=baseline[-1], clearance_mm=clearance_mm, captures=captures,
                requested_meshes=mesh_names, lower_mesh=lower_mesh, sample_limit=sample_limit,
                regions=regions, model_modified=False, collision_free_certified=False,
                scope='Visible meshes only. Distances are unsigned. Local normal signs are hints. '
                      'Sampled edge hits omit coplanar contact and do not prove volume penetration.')
