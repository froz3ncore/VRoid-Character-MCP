import json
from types import SimpleNamespace

import numpy as np
import pytest

from tools.inspect_hair_geometry import compare, run
from tools.hair_report import render
from vroid_mcp import hair_geometry as h


def test_strict_crossing_segment_and_layers():
    tri = np.array([[[0, 0, 0], [4, 0, 0], [0, 4, 0]],
                    [[1, -1, -1], [1, 5, -1], [1, 1, 1]]], float)
    pairs, seg = h.crossings(tri, np.array([0, 1]))
    assert pairs.shape == (1, 2)
    assert np.allclose(sorted(seg[0].tolist()), [[1, 0, 0], [1, 3, 0]])
    assert not h.crossings(tri, np.array([1, 1]))[0].size


@pytest.mark.parametrize('other', [
    [[0, 0, 0], [4, 0, 0], [0, 4, 0]],
    [[0, 0, 0], [4, 0, 0], [0, 4, -2]],
    [[1, 1, 0], [0, 4, -1], [1, 2, -1]],
    [[1, 0, 0], [1, 0, 0], [1, 0, 0]],
    [[1, 3, -1], [1, 5, -1], [1, 3, 1]],
    [[10, 3, -1], [10, 5, -1], [10, 3, 1]],
])
def test_contacts_and_misses(other):
    tri = np.array([[[0, 0, 0], [4, 0, 0], [0, 4, 0]], other], float)
    assert not h.crossings(tri, np.array([0, 1]))[0].size


def test_sections_half_open():
    tri = np.array([[[0, 0, 0], [4, 0, 0], [0, 4, 2]]], float)
    ids, seg = h.sections(tri, 2.)
    assert ids.tolist() == [0]
    assert np.allclose(sorted(seg[0].tolist()), [[0, 2, 1], [2, 2, 1]])
    assert h.sections(tri, 4.)[1].shape == (0, 2, 3)


def sample(opening):
    points, labels, parts = [], [], []
    for i, (x0, x1, z) in enumerate([(-5, 5, -1), (-4, -opening, -3), (opening, 4, -5), (-4, -2, -2)]):
        a, b, c, d = [(x0, 0, z), (x0, 4, z), (x1, 4, z), (x1, 0, z)]
        points.extend([[a, b, c], [a, c, d]])
        parts.append(dict(name=str(i), primitive=0, material='test', role='hair' if i else 'body_skin', hair=i>0))
        labels.extend([i, i])
    return h.Geometry(np.array(points, float), np.array(labels), parts, np.zeros(3), 2., 'test')


def test_coverage_distinct_layers_and_baseline():
    base, other = sample(0), sample(1)
    grid = h.Grid.around([base, other])
    before, after = h.project(base, grid), h.project(other, grid)
    report, _, _ = h.summarize(other, grid, after, [0, 4, 4], before)
    assert report['new_gap_mm2'] == report['no_hair_mm2'] == 8
    assert report['previous_cover_mm2'] == {'1': 4, '2': 4}
    assert report['max_gap_mm'] == 2
    assert report['scalp_projection_mm2'] == 20
    assert report['scalp_uncovered_mm2'] == 8
    assert after['layers'].max() == 2
    assert report['openings'][0]['minus_x_part'] == 1
    assert report['openings'][0]['plus_x_part'] == 2
    assert compare(base, other) == [1, 2]
    other.triangles[0, 0, 0] += 1
    with pytest.raises(ValueError, match='Non-hair'):
        compare(base, other)


def test_unsupported_grid_and_ambiguous_compare():
    with pytest.raises(ValueError, match='pitch'):
        h.Grid.around([sample(1)], .01)
    g = sample(1)
    g.parts[2]['name'] = '1'
    with pytest.raises(ValueError, match='unique'):
        compare(g, g)


def test_weighted_pose_and_bad_joint():
    arrays = [np.array([[0., 1., 0.]]), np.array([np.eye(4).ravel()]*2),
              np.array([[0, 1, 0, 0]], dtype='uint16'), np.array([[.25, .75, 0, 0]])]
    glb = SimpleNamespace(gltf=dict(nodes=[{'skin': 0}], skins=[dict(inverseBindMatrices=1, joints=[1, 2])]),
                          read_accessor=arrays.__getitem__)
    world = {1: np.eye(4), 2: np.eye(4)}
    world[2][0, 3] = 2.
    attrs = dict(POSITION=0, JOINTS_0=2, WEIGHTS_0=3)
    assert np.allclose(h._positions(glb, world, 0, attrs), [[1.5, 1., 0.]])
    arrays[2][0, 0] = 2
    with pytest.raises(ValueError, match='joint'):
        h._positions(glb, world, 0, attrs)


def test_report_new_directory_only(tmp_path, monkeypatch):
    monkeypatch.setattr('tools.inspect_hair_geometry.load_geometry', lambda path: sample(1))
    output = tmp_path/'report'
    paths = [tmp_path/'abc.vrm']
    run(paths, output, [0., 4., 4.], 1.)
    render(output)
    assert 'abc.vrm' in (output/'index.html').read_text(encoding='utf8')
    assert len(json.loads((output/'0/sections.json').read_text())) == 25
    with pytest.raises(FileExistsError):
        run(paths, output, [0., 4., 4.], 1.)


def test_inspect_collisions_face_skin_and_region_filter(monkeypatch, tmp_path):
    # Face skin triangle on z=0, hair strand piercing z=0 at x=1, y=0..3, plus base hair piercing at x=2.
    tris = np.array([
        [[0, 0, 0], [4, 0, 0], [0, 4, 0]],
        [[1, -1, -1], [1, 5, -1], [1, 1, 1]],
        [[2, -1, -1], [2, 5, -1], [2, 1, 1]],
    ], float)
    parts = [
        dict(name='Face', primitive=0, material='Face_00_SKIN', role='face_skin', hair=False),
        dict(name='Hair001', primitive=0, material='Hair_00_HAIR', role='hair', hair=True),
        dict(name='Body', primitive=0, material='HairBack_00_HAIR', role='hair_back', hair=True),
    ]
    geom = h.Geometry(tris, np.array([0, 1, 2]), parts, np.array([0., 1400., 0.]), 70., 'abc')
    monkeypatch.setattr(h, 'load_geometry', lambda _path: geom)

    res = h.inspect_collisions(tmp_path / 'sample.vrm', target='face_skin',
                               strand_tips={'Lining.01': [1.0, 1.0, 1.2], 'Unused.01': [90.0, 90.0, 90.0]})
    assert res['segments'] == 1
    assert len(res['colliding_parts']) == 1
    assert res['colliding_parts'][0]['name'] == 'Hair001'
    assert res['colliding_parts'][0]['strand_label'] == 'Lining.01'
    assert res['colliding_parts'][0]['match_error_mm'] == pytest.approx(0.2, abs=1e-3)
    assert res['strand_attribution']['matched_count'] == 1
    assert res['strand_attribution']['unmatched_labels'] == ['Unused.01']

    # Dense same-layer hair triangles do not inflate bipartite hair-vs-skin sweep count.
    dense_hair = np.tile(np.array([[[10.0, 10.0, 10.0], [11.0, 10.0, 10.0], [10.0, 11.0, 10.0]]]), (20000, 1, 1))
    dense_tris = np.concatenate([tris[:2], dense_hair], axis=0)
    dense_layers = np.r_[0, 1, np.ones(20000, dtype=int)]
    pairs, seg = h.crossings(dense_tris, dense_layers)
    assert pairs.shape == (1, 2) and len(seg) == 1

    res_base = h.inspect_collisions(tmp_path / 'sample.vrm', target='face_skin', include_base_hair=True)
    assert res_base['segments'] == 2

    res_filtered = h.inspect_collisions(tmp_path / 'sample.vrm', target='face_skin', y_min_mm=10.0)
    assert res_filtered['segments'] == 0 and res_filtered['colliding_parts'] == []

    with pytest.raises(ValueError, match='INVALID_COLLISION_TARGET'):
        h.inspect_collisions(tmp_path / 'sample.vrm', target='clothing')
    with pytest.raises(ValueError, match='INVALID_COLLISION_REGION'):
        h.inspect_collisions(tmp_path / 'sample.vrm', y_min_mm=10.0, y_max_mm=5.0)
