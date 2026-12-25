"""基于编辑态骨点划分衣物区域，跟踪原生 BakeMesh 的同一批顶点。"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from ..wear_fit import Surface, ray_triangle, sub, norm2
from ..wear_paths import wear_input
from ..wear_reference import validate_wear_reference


REGIONS = ('shoulder_L', 'armpit_L', 'cuff_L', 'shoulder_R', 'armpit_R', 'cuff_R',
           'waist', 'hem')
CATEGORIES = {
    'tops': REGIONS,
    'skirt': ('waist', 'hip', 'hem_L', 'hem_R', 'hem_front', 'hem_back'),
    'shoes': ('shoe_L', 'shoe_R', 'ankle_L', 'ankle_R'),
    'accessory_torso': ('strap_top', 'body', 'inner_side'),
    'accessory_head': ('head_mount',),
}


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
    bases = data.get('base_meshes', [])
    body = next((m for m in bases if m['name'] == 'Body'), None)
    if body is None or 'Body' in result:
        raise ValueError('Recapture with include_base_meshes=true and a unique base Body')
    for m in bases:
        if m['name'] not in result:
            result[m['name']] = m
    result['Body'] = body
    return result


def _landmarks(data, body, category='tops'):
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
    if category == 'tops':
        required = {'C_Hips', 'C_Spine', 'C_Neck'}
        required.update(s + '_' + joint for s in 'LR' for joint in ('UpperArm', 'LowerArm', 'Hand'))
    elif category in ('skirt', 'accessory_torso'):
        required = {'C_Hips', 'C_Spine', 'C_Neck'}
    else:
        required = {'C_Hips', 'C_Neck'}
    if not required <= points.keys():
        raise ValueError('Missing VRoid Body landmarks: ' + str(sorted(required - points.keys())))
    return points


def _frame(points, xyz):
    hip = points['C_Hips']
    up = _unit(points['C_Neck'] - hip)
    height = float(np.linalg.norm(points['C_Neck'] - hip))
    if 'R_UpperArm' in points and 'L_UpperArm' in points:
        across = points['R_UpperArm'] - points['L_UpperArm']
    elif 'R_UpperLeg' in points and 'L_UpperLeg' in points:
        across = points['R_UpperLeg'] - points['L_UpperLeg']
    elif 'R_Foot' in points and 'L_Foot' in points:
        across = points['R_Foot'] - points['L_Foot']
    else:
        ref = np.array([1.0, 0.0, 0.0]) if abs(up[0]) < 0.9 else np.array([0.0, 0.0, 1.0])
        across = ref - up * (ref @ up)
    right = _unit(across - up * (across @ up))
    front = np.cross(right, up)
    d = (xyz - hip) / height
    return hip, up, right, front, height, d @ up, d @ right, d @ front


def _zones(points, xyz, category='tops'):
    # 使用躯干长度和前臂长度作尺度，不复用某个角色的绝对坐标。
    hip, up, right, front, height, y, x, z = _frame(points, xyz)
    result = {}
    if category == 'tops':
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

    if category == 'skirt':
        waist = float((points['C_Spine'] - hip) @ up / height)
        result['waist'] = y >= (waist - 0.12)
        if 'L_UpperLeg' in points and 'R_UpperLeg' in points:
            hip_y = 0.5 * float(((points['L_UpperLeg'] - hip) @ up + (points['R_UpperLeg'] - hip) @ up) / height)
        else:
            hip_y = -0.10
        result['hip'] = (y >= hip_y - 0.25) & (y < waist)
        y_min = float(y.min())
        y_span = max(float(y.max()) - y_min, 1e-4)
        hem_band = y <= y_min + min(0.18, 0.22 * y_span)
        result['hem_L'] = hem_band & (x < 0)
        result['hem_R'] = hem_band & (x >= 0)
        result['hem_front'] = hem_band & (z >= 0)
        result['hem_back'] = hem_band & (z < 0)
        return result

    if category == 'shoes':
        y_foot = None
        if 'L_Foot' in points and 'R_Foot' in points:
            y_foot = 0.5 * float(((points['L_Foot'] - hip) @ up + (points['R_Foot'] - hip) @ up) / height)
        split_y = (y_foot + 0.08) if y_foot is not None else float(np.median(y))
        for side in 'LR':
            side_mask = (x >= 0) if side == 'R' else (x < 0)
            result['shoe_' + side] = side_mask & (y <= split_y)
            result['ankle_' + side] = side_mask & (y > split_y)
        return result

    if category == 'accessory_torso':
        mid_y = float(np.median(y))
        spine_y = float((points['C_Spine'] - hip) @ up / height)
        cut_y = max(mid_y, spine_y + 0.45)
        result['strap_top'] = y >= cut_y
        result['body'] = y < cut_y
        radius = np.hypot(x, z)
        result['inner_side'] = radius <= float(np.median(radius))
        return result

    if category == 'accessory_head':
        result['head_mount'] = np.ones(len(y), dtype=bool)
        return result

    raise ValueError('Unsupported pose fit category: ' + str(category))


def _profile(key, group, positions, bones):
    # 相对关节的轴向位置与半径，避免将整个人物的平移或转身当作衣物滑移。
    if key in ('head_mount',) and 'C_Head' in bones:
        origin = bones['C_Head']
        axis = _unit(origin - bones['C_Neck'])
        reference = 'neck_toward_head'
    elif key.startswith(('shoe_', 'ankle_')) and (key[-1] + '_Foot') in bones:
        side = key[-1]
        origin = bones[side + '_Foot']
        ref_up = bones.get(side + '_LowerLeg', bones['C_Hips'])
        axis = _unit(origin - ref_up)
        reference = 'shin_toward_foot'
    elif key.startswith('cuff'):
        side = key[-1]
        origin = bones[side + '_Hand']
        axis = _unit(origin - bones[side + '_LowerArm'])
        reference = 'wrist_toward_hand'
    elif key.startswith(('shoulder', 'armpit')):
        side = key[-1]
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


def _selection(data, meshes, names, limit, category='tops'):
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
    zones = _zones(_landmarks(data, meshes['Body'], category), np.concatenate(coords), category)
    bones = {b['id']: b['name'] for b in data['bones']}
    selected = {}
    for key, mask in zones.items():
        idx = np.flatnonzero(mask)
        samples = idx[np.linspace(0, len(idx)-1, min(len(idx), limit), dtype=int)]
        chosen = [vertices[i] for i in samples]
        weights = []
        used_bones = set()
        for name, i in chosen:
            g = meshes[name]
            w = g['weights'][i]
            arm_sum = 0.0
            for j, v in zip(w['indices'], w['weights']):
                if v <= 1e-6:
                    continue
                bname = bones[g['bone_ids'][j]]
                used_bones.add(bname)
                if any(t in bname for t in ('_Shoulder', '_UpperArm', '_LowerArm', '_Hand')):
                    arm_sum += v
            weights.append(arm_sum)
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
        selected[key] = dict(
            vertices=chosen,
            edges=sampled_edges,
            candidates=len(idx),
            arm_weight_max=round(max(weights), 4) if weights else None,
            used_bones=sorted(used_bones),
            single_head_bone_only=(len(used_bones) == 1 and next(iter(used_bones)).endswith('Head')) if used_bones else None,
        )
    return selected


def _self_intersections(world_by_mesh, meshes, names, max_triangles=512):
    """Detect non-adjacent triangle intersections after welding split UV seams."""
    count = 0
    examples = []
    for name in names:
        pts = np.asarray(world_by_mesh[name], dtype=np.float64)
        tris = np.asarray(meshes[name]['triangles'], dtype=np.int64).reshape(-1, 3)
        if len(tris) < 2:
            continue
        if len(tris) > max_triangles:
            pick = np.linspace(0, len(tris) - 1, max_triangles, dtype=int)
            tris = tris[pick]
        _, welded = np.unique(np.round(pts, 6), axis=0, return_inverse=True)
        tri_pts = pts[tris]
        bmin = tri_pts.min(axis=1)
        bmax = tri_pts.max(axis=1)
        neighbors = [set(row) for row in welded[tris].tolist()]
        for i in range(len(tris)):
            ai_min, ai_max = bmin[i], bmax[i]
            ni = neighbors[i]
            ti = tuple(map(tuple, tri_pts[i]))
            for j in range(i + 1, len(tris)):
                if (ai_max[0] < bmin[j, 0] or bmax[j, 0] < ai_min[0]
                        or ai_max[1] < bmin[j, 1] or bmax[j, 1] < ai_min[1]
                        or ai_max[2] < bmin[j, 2] or bmax[j, 2] < ai_min[2]):
                    continue
                if not ni.isdisjoint(neighbors[j]):
                    continue
                tj = tuple(map(tuple, tri_pts[j]))
                hit = False
                for p_tri, q_tri in ((ti, tj), (tj, ti)):
                    for e0, e1 in ((0, 1), (1, 2), (2, 0)):
                        origin = p_tri[e0]
                        direction = sub(p_tri[e1], origin)
                        length = math.sqrt(norm2(direction))
                        if length < 1e-7:
                            continue
                        unit = tuple(c / length for c in direction)
                        t = ray_triangle(origin, unit, q_tri)
                        if t is not None and 1e-6 < t < length - 1e-6:
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    count += 1
                    if len(examples) < 5:
                        examples.append(dict(mesh=name, triangles=[int(i), int(j)]))
    return dict(count=count, examples=examples)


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
            sample_limit: int = 128, clearance_mm: float = 3.0, *,
            category: str = 'tops', extra_targets: list[str] | None = None,
            check_self_intersection: bool = False):
    if category not in CATEGORIES:
        raise ValueError('Unsupported pose fit category: ' + str(category))
    if not 2 <= len(references) <= 8 or len(set(references)) != len(references):
        raise ValueError('Use 2..8 distinct reference files')
    if not 1 <= len(mesh_names) <= 16 or len(set(mesh_names)) != len(mesh_names):
        raise ValueError('Choose 1..16 distinct garment renderers')
    extras = list(extra_targets or ())
    if len(set(extras)) != len(extras) or any(t in mesh_names or t == 'Body' or t == lower_mesh for t in extras):
        raise ValueError('extra_targets must be distinct and separate from Body, lower_mesh and mesh_names')
    if lower_mesh in mesh_names or 'Body' in mesh_names or lower_mesh == 'Body':
        raise ValueError('Body and the optional lower garment must be separate targets')
    if type(sample_limit) is not int or not 16 <= sample_limit <= 512 or not 0 < clearance_mm <= 50:
        raise ValueError('Invalid sampling settings')
    captures = []
    seen = set()
    binding = None
    regions = {}
    self_hits = []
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
            needed_names = mesh_names + ([lower_mesh] if lower_mesh else []) + extras
            if not set(needed_names) <= meshes.keys():
                raise ValueError('Unknown renderer in edit reference')
            selected = _selection(data, meshes, sorted(mesh_names), sample_limit, category=category)
            for key, group in selected.items():
                row = dict(candidates=group['candidates'], arm_weight_max=group['arm_weight_max'],
                           sampled_indices=group['vertices'], poses=[])
                if category != 'tops':
                    row['used_bones'] = group['used_bones']
                if category == 'accessory_head':
                    row['single_head_bone_only'] = group['single_head_bone_only']
                regions[key] = row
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
        if check_self_intersection:
            self_hits.append(_self_intersections(world, meshes, mesh_names))
        landmarks = _landmarks(data, meshes['Body'], category=category)
        targets = {'Body': _surface(meshes['Body'])}
        if lower_mesh:
            targets[lower_mesh] = _surface(meshes[lower_mesh])
        for target_name in extras:
            targets[target_name] = _surface(meshes[target_name])
        lower_regions = ('waist', 'hem') if category == 'tops' else (
            ('waist', 'hip', 'hem_L', 'hem_R', 'hem_front', 'hem_back') if category == 'skirt' else None
        )
        for key, group in selected.items():
            if not group['vertices']:
                continue
            measurements = {
                n: _measure(group, world, s, clearance_mm)
                for n, s in targets.items()
                if n != lower_mesh or lower_regions is None or key in lower_regions
            }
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
        if category in ('tops', 'skirt') and key in ('waist', 'hem', 'hip', 'hem_L', 'hem_R', 'hem_front', 'hem_back') and region['arm_weight_max'] > .01:
            region['review'].append('arm_weight_on_torso')
        if category == 'accessory_torso' and (region['arm_weight_max'] or 0.0) > .001:
            region['review'].append('arm_weight_on_torso_accessory')
        if category == 'accessory_head' and not region.get('single_head_bone_only'):
            region['review'].append('non_head_weight_on_head_accessory')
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
    output = dict(schema='vroid-pose-fit-v1', wear_token=baseline[0], item_id=baseline[1],
                  hidden_body_vertices=(occlusion or {}).get("hidden_vertex_count"),
                  correspondence_sha256=baseline[-1], clearance_mm=clearance_mm, captures=captures,
                  requested_meshes=mesh_names, lower_mesh=lower_mesh, sample_limit=sample_limit,
                  regions=regions, model_modified=False, collision_free_certified=False,
                  scope='Visible meshes only. Distances are unsigned. Local normal signs are hints. '
                        'Sampled edge hits omit coplanar contact and do not prove volume penetration.')
    if category != 'tops':
        output['category'] = category
    if extras:
        output['extra_targets'] = extras
    if check_self_intersection:
        output['self_intersections'] = self_hits
    return output
