"""Serialized aggregate hair groups and exact post-settle geometry verification."""
import math
import struct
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


class HairGroupTools:
    async def draw_hair_strand(self, expected_model, category, group_id, points,
                               normals, width, thickness, name):
        validate(expected_model, category, group_id, True)
        if self.mode != 'copy':
            raise ValueError('OWNED_COPY_REQUIRED')
        normals = stroke_normals(points, normals)
        if not name.strip() or '\0' in name:
            raise ValueError('INVALID_HAIR_STROKE_NAME')

        async with self.lock:
            await self._settled_for(expected_model)
            identity = {'expected_model': expected_model, 'category': category}
            result = None
            try:
                result = await self._call('draw_hair_strand', {
                    **identity, 'group_id': group_id, 'points': points, 'normals': normals,
                    'width': width, 'thickness': thickness, 'name': name})
                if not result.get('ok'):
                    self.uncertain = True
                    raise RuntimeError('HAIR_STROKE_UNCERTAIN: do not retry: ' + str(result))
                if result['model_token'] != expected_model or result['native_commands'] != len(points):
                    raise RuntimeError('HAIR_STROKE_RECEIPT_MISMATCH')
                await self._settled_for(expected_model, result['frame'])
                readback = await self._call('list_hair_strand_points', {**identity, 'node_id': result['strand_id']})
                rows = readback['points']
                if (readback['model_token'] != expected_model or len(rows) != len(points)
                        or any(not (math.dist(row['point'], p) < 1e-5 and math.dist(row['normal'], n) < 1e-5)
                               for row, p, n in zip(rows, points, normals))):
                    raise RuntimeError('HAIR_STROKE_POINT_READBACK_MISMATCH')
                return {**result, 'points': rows, 'undo_steps': 1, 'settled': True}
            except (NativeCallNotSent, bridge.frida.RPCException):
                # A received native error during preflight precedes all writes.
                # A native failure after entering history returns its own receipt.
                if result is not None:
                    self.uncertain = True
                raise
            except BaseException:
                self.uncertain = True
                raise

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
