import asyncio
import math
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from vroid_mcp.runtime_hair import HairGroupTools, stroke_normals


def test_automatic_orientation_handles_parallel_seed_and_reversal():
    # The initial direction is parallel to the radial seed. The central
    # difference also vanishes at the reversal.
    points = [[0, .02, 0], [0, .04, 0], [0, .02, 0]]
    normals = stroke_normals(points, None)
    assert len(normals) == len(points)
    assert all(math.isclose(math.hypot(*n), 1) and n[1] == 0 for n in normals)
    assert normals[0] == normals[1] == normals[2]


@pytest.mark.parametrize('points,normals', [
    ([[0, 0, 0], [0, 0, 0]], None),
    ([[0, 0, 0], [math.inf, 0, 0]], None),
    ([[0, 0, 0], [0, .02, 0]], [[0, 0, 1]]),
    ([[0, 0, 0], [0, .02, 0]], [[0, 0, 1], [0, 0, 0]]),
])
def test_invalid_path_never_calls_native(points, normals):
    runtime = SimpleNamespace(mode='copy', _call=AsyncMock())
    with pytest.raises(ValueError):
        asyncio.run(HairGroupTools.draw_hair_strand(
            runtime, 'model', 'HairFront', 'group', points, normals, .06, .03, 'Strand'))
    runtime._call.assert_not_called()


def test_unconfirmed_stroke_stops_before_further_native_calls():
    points = [[0, 0, 0], [0, .02, 0]]
    runtime = SimpleNamespace(mode='copy', lock=asyncio.Lock(), uncertain=False,
                              _settled_for=AsyncMock(), _call=AsyncMock(return_value={
                                  'ok': False, 'uncertain': True, 'attempted_commands': 2,
                                  'native_commands': 1, 'error': 'continuation failed'}))
    with pytest.raises(RuntimeError, match='HAIR_STROKE_UNCERTAIN'):
        asyncio.run(HairGroupTools.draw_hair_strand(
            runtime, 'model', 'HairFront', 'group', points, None, .06, .03, 'Strand'))
    assert runtime.uncertain
    assert runtime._call.await_count == 1


def test_fit_short_segments_stretches_stroke_and_refits():
    target_pts = [[0.0, 0.0, 0.0], [0.0, 0.005, 0.0], [0.0, 0.010, 0.0]]
    target_nrm = [[0.0, 0.0, 1.0]] * 3
    calls = []

    async def fake_call(op, args):
        calls.append((op, args))
        if op == 'draw_hair_strand':
            return {'ok': True, 'model_token': 'm', 'frame': 10, 'native_commands': len(args['points']),
                    'strand_id': 't/g/s1'}
        if op == 'list_hair_strand_points':
            stretched = calls[0][1]['points']
            return {'model_token': 'm', 'points': [
                {'index': i, 'point': p, 'normal': n, 'uv': [0.0, 0.0]}
                for i, (p, n) in enumerate(zip(stretched, target_nrm))]}
        if op == 'get_hair_group_state':
            stretched = calls[0][1]['points']
            pts = target_pts if any(c[0] == 'set_brush_hair_points' for c in calls) else stretched
            return {'model_token': 'm', 'group': {
                'scope': 't/g', 'category': 'HairFront', 'type': 'brush',
                'strands': [{'id': 't/g/gl/s1', 'transferable_id': 't', 'group_id': 'g',
                             'strand_id': 's1', 'type': 'brush',
                             'points': [{'point': p, 'normal': n, 'uv': [0.0, 0.0]}
                                        for p, n in zip(pts, target_nrm)]}]}}
        if op == 'set_brush_hair_points':
            snap = {
                'scope': 't/g', 'category': 'HairFront', 'type': 'brush',
                'strands': [{'id': 't/g/gl/s1', 'transferable_id': 't', 'group_id': 'g',
                             'strand_id': 's1', 'type': 'brush',
                             'points': [{'point': p, 'normal': n, 'uv': [0.0, 0.0]}
                                        for p, n in zip(target_pts, target_nrm)]}]}
            return {'ok': True, 'model_token': 'm', 'frame': 11, 'command_count': len(args['changes']),
                    'verification_snapshot': snap}
        raise AssertionError(op)

    rt = HairGroupTools()
    rt.mode, rt.lock, rt.uncertain = 'copy', asyncio.Lock(), False
    rt._settled_for = AsyncMock()
    rt._call = fake_call
    res = asyncio.run(rt.draw_hair_strand('m', 'HairFront', 't/g', target_pts, target_nrm,
                                          .06, .03, 'Short', fit_short_segments=True))
    assert res['extended_stroke'] is True
    assert res['refit_commands'] == 2
    assert res['undo_steps'] is None
    assert res['full_strand_id'] == 't/g/gl/s1'
    assert [p['point'] for p in res['points']] == target_pts
    # Drawn stroke segments must be stretched to at least 0.033 m.
    drawn = calls[0][1]['points']
    assert all(math.dist(a, b) >= 0.0329 for a, b in zip(drawn, drawn[1:]))


def test_get_hair_group_points_and_set_brush_hair_points():
    import numpy as np
    group = {
        'scope': 't/g', 'category': 'HairBack', 'type': 'brush', 'material': {'type': 0, 'id': 'm0'},
        'guide': {'Position': [0.0, 0.2, -0.01], 'Rotation': [0.0, 0.0, 0.0, 1.0], 'Scale': [1.0, 1.0, 1.0]},
        'strands': [{'id': 't/g/gl/s1', 'transferable_id': 't', 'group_id': 'g', 'strand_id': 's1',
                     'type': 'brush', 'points': [
                         {'point': [0.0, 0.0, 0.0], 'normal': [0.0, 0.0, 1.0], 'uv': [0.0, 0.0]},
                         {'point': [0.0, -0.05, 0.0], 'normal': [0.0, 0.0, 1.0], 'uv': [0.0, 1.0]},
                     ]}],
    }
    head_bone = {
        'position': [0.0, 1.4, -0.02], 'rotation': [0.0, 0.0, 0.0, 1.0], 'lossy_scale': [1.1, 1.1, 1.1],
        'local_to_world': [
            [1.1, 0.0, 0.0, 0.0],
            [0.0, 1.1, 0.0, 1.4],
            [0.0, 0.0, 1.1, -0.02],
            [0.0, 0.0, 0.0, 1.0],
        ],
    }
    updated_group = {
        **group,
        'strands': [{**group['strands'][0], 'points': [
            {'point': [0.01, 0.0, 0.0], 'normal': [0.0, 0.0, 1.0], 'uv': [0.0, 0.0]},
            {'point': [0.01, -0.06, 0.0], 'normal': [0.0, 1.0, 0.0], 'uv': [0.0, 1.0]},
        ]}],
    }
    written = []

    async def fake_call(op, args):
        if op == 'get_hair_group_state':
            return {'model_token': 'm', 'group': updated_group if written else group, 'head_bone': head_bone}
        if op == 'list_hair_nodes':
            return {'nodes': [
                {'id': 't/g', 'parent': None, 'label': 'Fringe Group'},
                {'id': 't/g/s1', 'parent': 't/g', 'label': 'Fringe.01'},
            ]}
        if op == 'set_brush_hair_points':
            written.append(args['changes'])
            return {'ok': True, 'model_token': 'm', 'frame': 5, 'command_count': len(args['changes']),
                    'verification_snapshot': updated_group}
        raise AssertionError(op)

    rt = HairGroupTools()
    rt.mode, rt.lock, rt.uncertain = 'copy', asyncio.Lock(), False
    rt._settled_for = AsyncMock()
    rt._call = fake_call
    info = asyncio.run(rt.get_hair_group_points('m', 'HairBack', 't/g'))
    assert info['label'] == 'Fringe Group'
    assert info['strands'][0]['node_id'] == 't/g/s1'
    assert info['strands'][0]['label'] == 'Fringe.01'
    assert np.allclose(info['strands'][0]['tip_head_vrm_mm'], [0.0, 165.0, -11.0])
    m_vrm = np.asarray(info['transforms']['guide_to_head_vrm_mm'])
    m_inv = np.asarray(info['transforms']['head_vrm_mm_to_guide_m'])
    # Guide origin [0, 0, 0] -> head-local [0, 0.2, -0.01] * 1.1 * 1000 = [0, 220, -11] mm
    assert np.allclose(m_vrm @ [0, 0, 0, 1], [0.0, 220.0, -11.0, 1.0])
    assert np.allclose(m_inv @ m_vrm, np.eye(4))
    # Node ID 't/g/s1' resolves cleanly to full 't/g/gl/s1' and allows index 0.
    res = asyncio.run(rt.set_brush_hair_points('m', 'HairBack', 't/g', [
        {'strand_id': 't/g/s1', 'index': 0, 'point': [0.01, 0.0, 0.0]},
        {'strand_id': 't/g/gl/s1', 'index': 1, 'point': [0.01, -0.06, 0.0], 'normal': [0.0, 1.0, 0.0]},
    ]))
    assert res['ok'] and res['settled']
    assert written[0][0]['strand'] == 't/g/gl/s1' and written[0][0]['normal'] is None
    # Attached mode and bad vectors are rejected prewrite.
    rt.mode = 'attached'
    with pytest.raises(ValueError, match='OWNED_COPY'):
        asyncio.run(rt.set_brush_hair_points('m', 'HairBack', 't/g', [
            {'strand_id': 't/g/s1', 'index': 0, 'point': [0.0, 0.0, 0.0]}]))
    rt.mode = 'copy'
    with pytest.raises(ValueError, match='INVALID_HAIR_NORMAL_VECTOR'):
        asyncio.run(rt.set_brush_hair_points('m', 'HairBack', 't/g', [
            {'strand_id': 't/g/s1', 'index': 0, 'point': [0.0, 0.0, 0.0], 'normal': [0.0, 2.0, 0.0]}]))
