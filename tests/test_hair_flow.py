import asyncio
from copy import deepcopy
import math

import pytest

from vroid_mcp import batch, toolset
from vroid_mcp.hair_flow import FlowShape, plan
from vroid_mcp.runtime import Runtime
from vroid_mcp.server import create_server


def group():
    return dict(category='HairBack', scope='group', type='brush', guide=[1], strands=[
        dict(id=name, type='brush', points=[
            dict(point=[x, y, 0.], normal=[0., 0., 1.], uv=[0., y])
            for y in [0., .0625, .25, .5, .75, 1.]])
        for name, x in [('a', 0.), ('b', .125)]
    ])


def test_arc_window_pins_and_ordered_spread():
    g = group()
    raw = deepcopy(g)
    report, moves = plan('t', g, ['a', 'b'], FlowShape(start=.25, end=.75, spread_mm=30, lift_mm=5, twist_deg=30))
    assert g == raw
    assert report['before']['closest_shapes'][0]['shape_rms_mm'] == 0
    assert report['before']['strands'][0]['peak_at'] is None
    assert report['after']['closest_shapes'][0]['mid_gap_mm'] == 155
    assert [m['index'] for m in moves] == [3, 3]
    assert moves[0]['point'] == pytest.approx([-.015, .5, .005])
    assert moves[0]['normal'] == pytest.approx([.5, 0., math.sqrt(.75)])
    assert report['planned_points'] == 2
    assert report['after']['strands'][0]['peak_curvature_per_m'] > 0
    assert report['preview_sha256'] != plan('t', g, ['b', 'a'], FlowShape(
        start=.25, end=.75, spread_mm=30, lift_mm=5, twist_deg=30))[0]['preview_sha256']


def test_free_tip_and_phase():
    report, moves = plan('t', group(), ['a', 'b'], FlowShape(
        start=0., pin_tip=False, phase_deg=90., stagger_deg=180., wave_mm=10))
    assert [m['point'][0] for m in moves if m['index'] == 5] == pytest.approx([.01, .115])
    assert all(m['index'] != 0 for m in moves)
    assert report['after']['strands'][0]['peak_turn_deg'] > 0


@pytest.mark.parametrize('bad', [dict(start=.5, end=.4), dict(pin_tip=False, end=.9),
    dict(axis=[0., 0., 0.]), dict(axis=[0., 1.]), dict(wave_mm=float('nan')),
    dict(spread_mm=True), dict(twist_deg=100), dict(lift_mm='1'), dict(shift=1)])
def test_invalid_shape(bad):
    with pytest.raises(ValueError):
        FlowShape(**bad)


@pytest.mark.parametrize('ids', [['a', 'a'], ['missing'], [], ['a']])
def test_bad_selection(ids):
    with pytest.raises(ValueError):
        plan('t', group(), ids, FlowShape(spread_mm=4))


def test_collapsed_or_unusable():
    g = group()
    g['strands'][0]['points'][3]['normal'] = [0, 0, 0]
    with pytest.raises(ValueError, match='NORMAL'):
        plan('t', g, ['a'], FlowShape(lift_mm=2))
    g['strands'][0]['points'][1] = g['strands'][0]['points'][0]
    with pytest.raises(ValueError, match='COLLAPSED'):
        plan('t', g, ['a'], None)


def test_preview_is_bound_to_source_and_settings():
    async def exercise():
        rt = Runtime.__new__(Runtime)
        rt.mode, rt.lock = 'copy', asyncio.Lock()
        g = group()
        async def settle(*args):
            assert rt.lock.locked()
        async def call(op, payload):
            assert rt.lock.locked() and op == 'get_hair_group_state'
            return dict(model_token='m', group=g)
        rt._call, rt._settled_for = call, settle
        args = ('m', 'HairBack', 'group', ['a', 'b'])
        shape = FlowShape(spread_mm=10.)
        assert (await rt.shape_brush_hair(*args))['command_count'] == 0
        noop = await rt.shape_brush_hair(*args, FlowShape())
        assert not noop['preview_sha256'] and not noop['applied']
        digest = (await rt.shape_brush_hair(*args, shape))['preview_sha256']
        with pytest.raises(ValueError, match='STALE'):
            await rt.shape_brush_hair(*args, FlowShape(spread_mm=9.), digest)
        g['guide'][0] += 1
        with pytest.raises(ValueError, match='STALE'):
            await rt.shape_brush_hair(*args, shape, digest)
        rt.mode = 'attached'
        with pytest.raises(ValueError, match='OWNED_COPY'):
            await rt.shape_brush_hair(*args)
    asyncio.run(exercise())


def test_profiles_and_legacy_contract(tmp_path):
    async def check():
        names = {}
        for profile in ['full', 'compact', 'hair']:
            server = create_server(tmp_path, 'F00', profile=profile)
            tools = await server.list_tools()
            names[profile] = {t.name for t in tools}
            assert {'shape_brush_hair', 'get_hair_group_points', 'set_brush_hair_points',
                    'inspect_vrm_hair_collisions', 'inspect_vrm_hair_dynamics', 'separate_vrm_hair_layers'} <= names[profile]
            help_fn = server._tool_manager.get_tool('get_help').fn
            assert set((await help_fn(topic='tools'))['tools']) == names[profile]
            if profile == 'full':
                # Untouched tools preserve their exact contract hash.
                changed = {'shape_brush_hair', 'get_hair_group_points', 'set_brush_hair_points',
                           'inspect_vrm_hair_collisions', 'inspect_vrm_hair_dynamics',
                           'draw_hair_strand', 'screenshot', 'screenshot_metadata'}
                assert len(names[profile]) == 175
                assert not (changed - names[profile])
            else:
                assert 'return_to_main_menu' not in (await help_fn(topic='session'))['guide']
                assert {'list_presets', 'apply_preset', 'get_status', 'undo', 'save_as'} <= names[profile]
                assert not {'attach_open_vroid', 'apply_hair_preset', 'list_clothing_presets'} & names[profile]
                with pytest.raises(ValueError, match='BATCH_TOOL_UNAVAILABLE'):
                    batch._plan(server, [dict(tool='attach_open_vroid', args={})])
                with pytest.raises(ValueError, match='UNKNOWN_HELP_TOPIC'):
                    await help_fn(topic='attach_open_vroid')
                with pytest.raises(ValueError, match='extra_forbidden'):
                    batch._plan(server, [dict(tool='shape_brush_hair', args=dict(
                        expected_model='m', category='HairBack', scope='g', strand_ids=['a'],
                        shape=dict(unrecognized_mm=2)))])
        assert names['hair'] < names['compact'] < names['full']
    asyncio.run(check())
