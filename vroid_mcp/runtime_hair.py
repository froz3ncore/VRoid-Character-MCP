"""Serialized aggregate hair groups and exact post-settle geometry verification."""
import math
import struct
import numpy as np
from . import bridge
from . import hair_flow
from .bridge import NativeCallNotSent


CATEGORIES = ('HairFront', 'HairBack', 'AllHair', 'HairTied', 'HairSideburns', 'HairAhoge', 'HairHanege')


def validate(expected_model, category=None, scope=None, scoped=False):
    if not isinstance(expected_model, str) or not expected_model:
        raise ValueError('EXPECTED_MODEL_REQUIRED')
    if (scoped or category is not None) and category not in CATEGORIES:
        raise ValueError('HAIR_PART_CATEGORY_REQUIRED')
    if scoped and (not isinstance(scope, str) or not scope):
        raise ValueError('HAIR_GROUP_SCOPE_REQUIRED')


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def native_float(value):
    try:
        converted = struct.unpack('=f', struct.pack('=f', value))[0]
    except (OverflowError, struct.error):
        raise ValueError('INVALID_PROCEDURAL_LENGTH: outside native Single range') from None
    if not math.isfinite(converted):
        raise ValueError('INVALID_PROCEDURAL_LENGTH')
    return converted


def stroke_normals(points, normals):
    def xyz(v):
        return isinstance(v, (list, tuple)) and len(v) == 3 and all(
            finite(x) and abs(x) <= 2 for x in v)

    if not 2 <= len(points) <= 64 or not all(xyz(v) for v in points):
        raise ValueError('INVALID_HAIR_PATH: use 2–64 finite local XYZ points within ±2 m')
    if any(math.dist(a, b) < 1e-5 for a, b in zip(points, points[1:])):
        raise ValueError('INVALID_HAIR_PATH: consecutive points must be at least 0.01 mm apart')
    if normals is not None:
        if len(normals) != len(points) or any(
                not xyz(n) or abs(math.hypot(*n) - 1) > .001 for n in normals):
            raise ValueError('INVALID_HAIR_NORMALS: supply one unit XYZ vector per point')
        return normals

    def difference(a, b):
        return [x - y for x, y in zip(a, b)]

    def project(seed, tangent):
        dot = sum(a * b for a, b in zip(seed, tangent))
        return [a - dot * b for a, b in zip(seed, tangent)]

    result = []
    for i, point in enumerate(points):
        left = points[max(0, i - 1)]
        right = points[min(len(points) - 1, i + 1)]
        direction = difference(right, left)
        if math.hypot(*direction) < 1e-5:
            direction = difference(right, point)
        length = math.hypot(*direction)
        tangent = [v / length for v in direction]
        seed = result[-1] if result else difference(point, (0, -.1, 0))
        normal = project(seed, tangent)
        length = math.hypot(*normal)
        if length < 1e-5:
            axis = min(range(3), key=lambda k: abs(tangent[k]))
            normal = project([float(k == axis) for k in range(3)], tangent)
            length = math.hypot(*normal)
        result.append([v / length for v in normal])
    return result


def _strand_node_id(strand):
    parts = [strand.get(k) for k in ('transferable_id', 'group_id', 'strand_id')]
    if all(isinstance(p, str) and p for p in parts):
        return '/'.join(parts)
    return strand['id']


def _resolve_strand_id(group, strand_id):
    strands = group.get('strands') or []
    exact = [s['id'] for s in strands if s['id'] == strand_id]
    if len(exact) == 1:
        return exact[0]
    by_node = [s['id'] for s in strands if _strand_node_id(s) == strand_id]
    if len(by_node) == 1:
        return by_node[0]
    raise ValueError('UNKNOWN_OR_AMBIGUOUS_HAIR_STRAND: ' + str(strand_id))


def _extend_short_segments(points, min_step):
    if not any(math.dist(a, b) < min_step for a, b in zip(points, points[1:])):
        return [list(p) for p in points], False
    extended = [list(points[0])]
    for a, b in zip(points, points[1:]):
        gap = math.dist(a, b)
        scale = max(1.0, min_step / gap)
        nxt = [p + (y - x) * scale for x, y, p in zip(a, b, extended[-1])]
        if not all(finite(v) and abs(v) <= 2 for v in nxt):
            raise ValueError('EXTENDED_HAIR_PATH_OUT_OF_RANGE: shorten span or disable fit_short_segments')
        extended.append(nxt)
    return extended, True


def _trs_matrix(position, rotation, scale):
    x, y, z, w = rotation
    rot = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=float)
    mat = np.eye(4, dtype=float)
    mat[:3, :3] = rot * np.asarray(scale, dtype=float)[None, :]
    mat[:3, 3] = np.asarray(position, dtype=float)
    return mat


def _guide_transform_summary(guide, head_bone):
    if not isinstance(guide, dict) or not all(k in guide for k in ('Position', 'Rotation', 'Scale')):
        return None
    m_guide = _trs_matrix(guide['Position'], guide['Rotation'], guide['Scale'])
    summary = {
        'guide_to_head_local_m': m_guide.tolist(),
        'coordinate_note': 'Column-vector 4x4 row-major matrices (p_out = M @ [p_in, 1]). '
                           'Guide-local is Unity left-handed metres; head VRM mm is right-handed (+Y up, +Z front, -X Unity).',
    }
    if not isinstance(head_bone, dict) or 'local_to_world' not in head_bone or 'position' not in head_bone:
        return summary
    m_head = np.asarray(head_bone['local_to_world'], dtype=float)
    head_pos = np.asarray(head_bone['position'], dtype=float)
    if m_head.shape != (4, 4) or head_pos.shape != (3,) or not (np.isfinite(m_head).all() and np.isfinite(head_pos).all()):
        return summary
    m_world = m_head @ m_guide
    flip_mm = np.diag([-1000.0, 1000.0, 1000.0])
    m_vrm_mm = np.eye(4, dtype=float)
    m_vrm_mm[:3, :3] = flip_mm @ m_world[:3, :3]
    m_vrm_mm[:3, 3] = flip_mm @ (m_world[:3, 3] - head_pos)
    summary['guide_to_world_m'] = m_world.tolist()
    summary['guide_to_head_vrm_mm'] = m_vrm_mm.tolist()
    if abs(float(np.linalg.det(m_vrm_mm[:3, :3]))) > 1e-9:
        summary['head_vrm_mm_to_guide_m'] = np.linalg.inv(m_vrm_mm).tolist()
    return summary


class HairGroupTools:
    async def draw_hair_strand(self, expected_model, category, group_id, points,
                               normals, width, thickness, name, fit_short_segments=False):
        validate(expected_model, category, group_id, True)
        if self.mode != 'copy':
            raise ValueError('OWNED_COPY_REQUIRED')
        if type(fit_short_segments) is not bool:
            raise ValueError('INVALID_FIT_SHORT_SEGMENTS')
        normals = stroke_normals(points, normals)
        if not name.strip() or '\0' in name:
            raise ValueError('INVALID_HAIR_STROKE_NAME')
        stroke_points = points
        extended = False
        if fit_short_segments:
            min_step = max(0.033, width * 0.5)
            stroke_points, extended = _extend_short_segments(points, min_step)

        async with self.lock:
            await self._settled_for(expected_model)
            identity = {'expected_model': expected_model, 'category': category}
            result = None
            try:
                result = await self._call('draw_hair_strand', {
                    **identity, 'group_id': group_id, 'points': stroke_points, 'normals': normals,
                    'width': width, 'thickness': thickness, 'name': name})
                if not result.get('ok'):
                    self.uncertain = True
                    raise RuntimeError('HAIR_STROKE_UNCERTAIN: do not retry: ' + str(result))
                if result['model_token'] != expected_model or result['native_commands'] != len(stroke_points):
                    raise RuntimeError('HAIR_STROKE_RECEIPT_MISMATCH')
                await self._settled_for(expected_model, result['frame'])
                readback = await self._call('list_hair_strand_points', {**identity, 'node_id': result['strand_id']})
                rows = readback['points']
                if (readback['model_token'] != expected_model or len(rows) != len(stroke_points)
                        or any(not (math.dist(row['point'], p) < 1e-5 and math.dist(row['normal'], n) < 1e-5)
                               for row, p, n in zip(rows, stroke_points, normals))):
                    raise RuntimeError('HAIR_STROKE_POINT_READBACK_MISMATCH')
                if not extended:
                    extra = {'extended_stroke': False, 'refit_commands': 0} if fit_short_segments else {}
                    return {**result, 'points': rows, 'undo_steps': 1, 'settled': True, **extra}
                state = await self._call('get_hair_group_state', {
                    **identity, 'scope': group_id})
                if state.get('model_token') != expected_model:
                    raise RuntimeError('MODEL_CHANGED_DURING_OPERATION')
                group = state['group']
                full_id = _resolve_strand_id(group, result['strand_id'])
                refit_changes = [
                    {'strand': full_id, 'index': idx, 'point': list(pt), 'normal': list(nm)}
                    for idx, (pt, nm) in enumerate(zip(points, normals)) if idx > 0
                ]
                refit = await self._hair_step('set_brush_hair_points', expected_model, category, group_id,
                                              baseline=group, changes=refit_changes)
                if not refit.get('ok') or not refit.get('settled'):
                    self.uncertain = True
                    raise RuntimeError('HAIR_STROKE_REFIT_FAILED: do not retry: ' + str(refit.get('error')))
                settled_strand = next(s for s in refit['settled_readback']['strands'] if s['id'] == full_id)
                return {**result, 'full_strand_id': full_id, 'points': settled_strand['points'],
                        'extended_stroke': True, 'refit_commands': refit.get('command_count', len(refit_changes)),
                        'undo_steps': None, 'settled': True}
            except (NativeCallNotSent, bridge.frida.RPCException):
                # A received native error during preflight precedes all writes.
                # A native failure after entering history returns its own receipt.
                if result is not None:
                    self.uncertain = True
                raise
            except BaseException:
                self.uncertain = True
                raise

    async def get_hair_group_points(self, expected_model, category, scope):
        validate(expected_model, category, scope, True)
        async with self.lock:
            await self._settled_for(expected_model)
            result = await self._call('get_hair_group_state', {
                'expected_model': expected_model, 'category': category, 'scope': scope})
            if result.get('model_token') != expected_model:
                raise RuntimeError('STALE_MODEL')
            node_labels = {}
            try:
                listed = await self._call('list_hair_nodes', {
                    'expected_model': expected_model, 'category': category})
                for row in (listed or {}).get('nodes') or []:
                    if isinstance(row, dict) and row.get('id'):
                        node_labels[row['id']] = row.get('label')
            except Exception:
                node_labels = {}
            group = result['group']
            head_bone = result.get('head_bone')
            transforms = _guide_transform_summary(group.get('guide'), head_bone)
            vrm_mat = np.asarray(transforms['guide_to_head_vrm_mm'], dtype=float) if (
                transforms and 'guide_to_head_vrm_mm' in transforms) else None
            strands = []
            for s in group['strands']:
                nid = _strand_node_id(s)
                entry = dict(s, node_id=nid, label=node_labels.get(nid))
                if vrm_mat is not None and s.get('points'):
                    tip_local = np.array([*s['points'][-1]['point'], 1.0], dtype=float)
                    entry['tip_head_vrm_mm'] = (vrm_mat @ tip_local)[:3].round(3).tolist()
                strands.append(entry)
            return {
                'model_token': expected_model,
                'scope': group['scope'],
                'label': node_labels.get(group['scope']),
                'category': group['category'],
                'type': group['type'],
                'material': group.get('material'),
                'guide': group.get('guide'),
                'head_bone': head_bone,
                'transforms': transforms,
                'coordinate_space': 'native_control_point',
                'strand_count': len(strands),
                'point_count': sum(len(s['points']) for s in strands),
                'strands': strands,
            }

    async def set_brush_hair_points(self, expected_model, category, scope, changes):
        validate(expected_model, category, scope, True)
        if self.mode != 'copy':
            raise ValueError('OWNED_COPY_REQUIRED')
        if not isinstance(changes, list) or not 1 <= len(changes) <= 512:
            raise ValueError('HAIR_POINTS_LIMIT: supply 1-512 point edits')
        normalized = []
        for item in changes:
            row = item.model_dump() if hasattr(item, 'model_dump') else dict(item)
            sid = row.get('strand_id')
            idx = row.get('index')
            pt = row.get('point')
            nm = row.get('normal')
            if not isinstance(sid, str) or not sid:
                raise ValueError('INVALID_HAIR_POINT_STRAND_ID')
            if type(idx) is not int or idx < 0:
                raise ValueError('INVALID_HAIR_POINT_INDEX')
            if not isinstance(pt, (list, tuple)) or len(pt) != 3 or not all(finite(v) and abs(v) <= 2 for v in pt):
                raise ValueError('INVALID_HAIR_POINT_VECTOR: finite local XYZ within ±2 m required')
            if nm is not None:
                if (not isinstance(nm, (list, tuple)) or len(nm) != 3
                        or not all(finite(v) and abs(v) <= 2 for v in nm)
                        or abs(math.hypot(*nm) - 1) > 1e-3):
                    raise ValueError('INVALID_HAIR_NORMAL_VECTOR: supply a unit XYZ vector or null')
                nm = list(nm)
            normalized.append((sid, idx, list(pt), nm))

        async with self.lock:
            await self._settled_for(expected_model)
            state = await self._call('get_hair_group_state', {
                'expected_model': expected_model, 'category': category, 'scope': scope})
            if state.get('model_token') != expected_model:
                raise RuntimeError('STALE_MODEL')
            group = state['group']
            if group.get('type') != 'brush':
                raise ValueError('NOT_A_BRUSH_HAIR_GROUP')
            by_id = {s['id']: s for s in group['strands']}
            seen = set()
            resolved = []
            for sid, idx, pt, nm in normalized:
                full_id = _resolve_strand_id(group, sid)
                strand = by_id[full_id]
                if strand.get('type') != 'brush':
                    raise ValueError('NONBRUSH_GROUP_CHILD')
                if idx >= len(strand['points']):
                    raise ValueError(f'HAIR_POINT_INDEX_OUT_OF_RANGE: {idx} >= {len(strand["points"])}')
                key = (full_id, idx)
                if key in seen:
                    raise ValueError(f'DUPLICATE_HAIR_POINT_EDIT: {full_id}[{idx}]')
                seen.add(key)
                resolved.append({'strand': full_id, 'index': idx, 'point': pt, 'normal': nm})
            return await self._hair_step('set_brush_hair_points', expected_model, category, scope,
                                         baseline=group, changes=resolved)

    async def list_hair_groups(self, expected_model, category=None):
        validate(expected_model, category)
        async with self.lock:
            await self._settled_for(expected_model)
            result = await self._call('list_hair_groups', {'expected_model': expected_model, 'category': category})
            if result.get('model_token') != expected_model:
                raise RuntimeError('STALE_MODEL')
            return result

    async def _hair_step(self, operation, expected_model, category, scope, **changes):
        result = None
        try:
            result = await self._call(operation, {'expected_model': expected_model,
                'category': category, 'scope': scope, **changes})
            if result.get('model_token') != expected_model:
                raise RuntimeError('MODEL_CHANGED_DURING_OPERATION')
            if result.get('ok') is False:
                definite = (result.get('dispatch_state') == 'prewrite_rejected'
                    and result.get('native_invocation_attempted') is False
                    and not result.get('uncertain')
                    and not result.get('partial')
                    and not any(result.get(key) for key in ('command_count', 'attempted_commands',
                                                            'setter_count', 'attempted_setters')))
                if getattr(self, 'mode', 'copy') == 'attached':
                    definite = definite and result.get('attached_prewrite_verified') is True
                self.uncertain |= not definite
                result['uncertain'] = not definite
                return result
            if result.get('uncertain') or result.get('partial'):
                self.uncertain = True
                return result
            await self._settled_for(expected_model, result.get('frame', -1))
            procedural = operation == 'set_procedural_hair'
            expected = result.get('verification_identity') if procedural else result.get('verification_snapshot')
            if expected is None:
                raise RuntimeError('HAIR_VERIFICATION_RECEIPT_MISSING')
            current = await self._call('get_hair_group_state', {'expected_model': expected_model,
                'category': category, 'scope': expected['scope']})
            actual = current.get('group')
            if procedural:
                matches = actual is not None and actual.get('type') == 'procedural' and all(
                    actual.get(key) == value for key, value in expected.items()
                    if key in ('scope', 'transferable_id', 'group_id', 'owner')) and (
                    actual.get('configured') == result['requested_configured'])
            else:
                matches = actual == expected
            if current.get('model_token') != expected_model or not matches:
                raise RuntimeError('HAIR_SETTLED_READBACK_MISMATCH: do not retry')
            result.pop('verification_snapshot', None)
            result['settled'] = True
            result['verification_pending'] = False
            result['verification_stage'] = 'settled'
            result['settled_readback'] = actual
            if procedural:
                result['configured'] = actual['configured']
                result['readback'] = current.get('stats', actual)
            return result
        except Exception as error:
            self.uncertain = True
            if result is not None:
                result.pop('verification_snapshot', None)
                result['immediate_verified_points'] = result.get('verified_points', [])
                result['immediate_affected_points'] = result.get('affected_points', 0)
                result.update(ok=False, uncertain=True, settled=False, verification_stage='unconfirmed',
                    verified_points=[], changed_points=[], affected_points=0, affected_strands=0,
                    partial=(result.get('command_count') or result.get('setter_count') or 0) > 0,
                    error=str(error))
                return result
            return {'model_token': expected_model, 'source_scope': scope, 'category': category,
                'ok': False, 'uncertain': True, 'partial': None, 'settled': False,
                'dispatch_state': 'response_lost', 'native_invocation_attempted': None,
                'command_count': None, 'attempted_commands': None, 'completed_points': None,
                'verified_points': None, 'completion': 'native response unavailable; do not retry', 'error': str(error)}
        except BaseException:
            self.uncertain = True
            raise

    async def _hair_group_edit(self, operation, expected_model, category, scope, **changes):
        async with self.lock:
            await self._settled_for(expected_model)
            return await self._hair_step(operation, expected_model, category, scope, **changes)

    async def scale_brush_hair(self, expected_model, category, scope, factor):
        validate(expected_model, category, scope, True)
        if not finite(factor) or not 0 < factor <= 10:
            raise ValueError('INVALID_FACTOR: finite (0,10] required')
        return await self._hair_group_edit('scale_brush_hair', expected_model, category, scope, factor=factor)

    async def shape_brush_hair(self, expected_model, category, scope, strand_ids, shape=None, apply_preview=None):
        validate(expected_model, category, scope, True)
        if self.mode != 'copy':
            raise ValueError('OWNED_COPY_REQUIRED')
        if shape is not None:
            shape = hair_flow.FlowShape.model_validate(shape)
        async with self.lock:
            await self._settled_for(expected_model)
            state = await self._call('get_hair_group_state', dict(
                expected_model=expected_model, category=category, scope=scope))
            group = state['group']
            if (state['model_token'], group['scope'], group['category']) != (expected_model, scope, category):
                raise RuntimeError('HAIR_FLOW_IDENTITY_MISMATCH')
            report, changes = hair_flow.plan(expected_model, group, strand_ids, shape)
            if apply_preview is None:
                return dict(ok=True, model_token=expected_model, scope=scope, applied=False,
                            command_count=0, **report)
            if not changes or apply_preview != report['preview_sha256']:
                raise ValueError('STALE_OR_INVALID_HAIR_PREVIEW')
            result = await self._hair_step('shape_brush_hair', expected_model, category, scope,
                                           baseline=group, changes=changes)
            result['preview_sha256'] = apply_preview
            result['applied'] = True if result.get('ok') else None if result.get('uncertain') else False
            return result

    async def clone_brush_hair(self, expected_model, category, scope, offset):
        validate(expected_model, category, scope, True)
        if not isinstance(offset, list) or len(offset) != 3 or not all(finite(v) for v in offset):
            raise ValueError('INVALID_OFFSET: finite native XYZ required')
        return await self._hair_group_edit('clone_brush_hair', expected_model, category, scope, offset=offset)

    async def set_procedural_hair(self, expected_model, category, scope, length=None, hair_count=None):
        validate(expected_model, category, scope, True)
        changes = {k: v for k, v in (('length', length), ('hair_count', hair_count)) if v is not None}
        if not changes:
            raise ValueError('PROCEDURAL_CHANGES_REQUIRED')
        if length is not None and not finite(length):
            raise ValueError('INVALID_PROCEDURAL_LENGTH')
        if length is not None:
            changes['length'] = native_float(length)
        if hair_count is not None and (type(hair_count) is not int or hair_count <= 0):
            raise ValueError('INVALID_PROCEDURAL_HAIR_COUNT')
        async with self.lock:
            await self._settled_for(expected_model)
            native = await self._call('get_procedural_hair_controls', {'expected_model': expected_model,
                'category': category, 'scope': scope})
            if native.get('model_token') != expected_model:
                raise RuntimeError('STALE_MODEL')
            for key, value in changes.items():
                controls = [c for c in native['controls'] if c['key'] == key]
                if len(controls) != 1 or not controls[0]['min'] <= value <= controls[0]['max']:
                    raise ValueError('PROCEDURAL_NATIVE_RANGE')
            steps = []
            for key, value in changes.items():
                step = await self._hair_step('set_procedural_hair', expected_model, category, scope,
                    expected_identity=native.get('identity'), **{key: value})
                steps.append(step)
                if not step.get('ok') or step.get('uncertain') or step.get('partial'):
                    break
            last = dict(steps[-1])
            last.update(steps=steps,
                confirmed_setter_count=sum(s.get('setter_count') or 0 for s in steps),
                explicit_command_count=sum(s.get('command_count') or 0 for s in steps),history_entry_count=None)
            for counter in ('setter_count', 'attempted_setters', 'command_count', 'attempted_commands'):
                last[counter] = None if any(s.get(counter) is None for s in steps) else sum(s[counter] for s in steps)
            counters = ('setter_count', 'attempted_setters', 'command_count', 'attempted_commands')
            invoked = any(s.get('native_invocation_attempted') is True or any(
                (s.get(counter) or 0) > 0 for counter in counters) for s in steps)
            unknown_invocation = any(s.get('native_invocation_attempted') is None for s in steps)
            invocation = True if invoked else None if unknown_invocation else False
            complete = len(steps) == len(changes) and all(
                s.get('ok') and not s.get('uncertain') and not s.get('partial') for s in steps)
            response_lost = any(s.get('dispatch_state') == 'response_lost' for s in steps)
            completed_call = any((s.get('setter_count') or s.get('command_count') or 0) > 0 for s in steps)
            uncertain = any(s.get('uncertain') for s in steps) or (not complete and invocation is not False)
            partial = not complete and completed_call
            if response_lost:
                partial = None
            if response_lost:
                dispatch_state = 'response_lost'
            elif complete:
                dispatch_state = 'completed'
            elif invocation is False:
                dispatch_state = 'prewrite_rejected'
            elif completed_call and steps[-1].get('dispatch_state') == 'prewrite_rejected':
                dispatch_state = 'partially_completed'
            else:
                dispatch_state = 'invocation_unconfirmed'
            last.update(ok=complete, settled=complete and all(s.get('settled') for s in steps),
                native_invocation_attempted=invocation, dispatch_state=dispatch_state,
                partial=partial, uncertain=uncertain)
            self.uncertain |= uncertain
            return last
