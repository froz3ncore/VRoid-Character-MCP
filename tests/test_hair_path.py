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
