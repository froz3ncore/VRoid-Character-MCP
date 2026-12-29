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


def test_divide_conquer_multi_layer_and_exposed_crossing_filter():
    # Two front hair parts (0 & 1) cross along x=0, y=60..100, z=90 (visible from front +Z).
    # Two rear hair parts (2 & 3) cross along x=0, y=60..100, z=30 (occluded behind a large blocker part 4 at z=60).
    t0 = [[[-30, 60, 80], [30, 60, 100], [-30, 100, 80]], [[30, 60, 100], [30, 100, 100], [-30, 100, 80]]]
    t1 = [[[-30, 60, 100], [30, 60, 80], [-30, 100, 100]], [[30, 60, 80], [30, 100, 80], [-30, 100, 100]]]
    t2 = [[[-30, 60, 20], [30, 60, 40], [-30, 100, 20]], [[30, 60, 40], [30, 100, 40], [-30, 100, 20]]]
    t3 = [[[-30, 60, 40], [30, 60, 20], [-30, 100, 40]], [[30, 60, 20], [30, 100, 20], [-30, 100, 40]]]
    blocker = [[[-60, 40, 60], [60, 40, 60], [-60, 120, 60]], [[60, 40, 60], [60, 120, 60], [-60, 120, 60]]]
    tris = np.array(t0 + t1 + t2 + t3 + blocker, float)
    labels = np.array([0, 0, 1, 1, 2, 2, 3, 3, 4, 4])
    parts = [dict(name=f'Hair00{i+1}', primitive=0, material='Hair', role='hair', hair=True) for i in range(5)]
    geom = h.Geometry(tris, labels, parts, np.zeros(3), 70.0, 'exp')

    pairs, seg = h.crossings(tris, labels)
    pair_parts = np.sort(labels[pairs], axis=1)
    unique_pairs = {tuple(row) for row in pair_parts.tolist()}
    assert (0, 1) in unique_pairs and (2, 3) in unique_pairs

    matched = {
        'Hair001': {'label': 'CurtainL.01', 'error_mm': 0.1},
        'Hair002': {'label': 'Lining.01', 'error_mm': 0.1},
        'Hair003': {'label': 'HiddenA.01', 'error_mm': 0.1},
        'Hair004': {'label': 'HiddenB.01', 'error_mm': 0.1},
        'Hair005': {'label': 'Cover.01', 'error_mm': 0.1},
    }
    res = h.analyze_exposed_crossings(
        geom, pair_parts, seg, matched=matched, views=['front'], size=256, min_px=1.0, intergroup_only=True)
    exposed_labels = [tuple(row['strand_labels']) for row in res['pairs']]
    assert ('CurtainL.01', 'Lining.01') in exposed_labels
    assert ('HiddenA.01', 'HiddenB.01') not in exposed_labels


def test_coverage_openings_attributed_in_inspect_collisions(monkeypatch, tmp_path):
    geom = sample(1)
    monkeypatch.setattr(h, 'load_geometry', lambda _path: geom)
    tips = {'Flip.04': [-1.0, 0.0, -3.0], 'Nape.03': [4.0, 0.0, -5.0]}
    res = h.inspect_collisions(tmp_path / 'gap.vrm', target='body_skin',
                               include_coverage=True, focus_mm=[0.0, 4.0, 4.0], strand_tips=tips)
    cov = res['coverage']
    assert cov['opening_count'] >= 1 and cov['openings']
    first = cov['openings'][0]
    assert first['width_mm'] == 2.0
    assert first['minus_x_strand'] == 'Flip.04'
    assert first['plus_x_strand'] == 'Nape.03'


def test_silhouette_gaps_detects_oblique_opening_and_flanking_strands(monkeypatch, tmp_path):
    # Two vertical hair panels on the front plane separated by a 20 mm horizontal gap,
    # with an empty background strip between them (x in [-10, 10]).
    def rect(x0, y0, x1, y1, z):
        return np.array([
            [[x0, y0, z], [x1, y0, z], [x1, y1, z]],
            [[x0, y0, z], [x1, y1, z], [x0, y1, z]],
        ], dtype=float)
    left_panel = rect(-80, 40, -10, 120, 40)
    right_panel = rect(10, 40, 80, 120, 40)
    skin_panel = rect(-12, -40, 12, 0, -20)
    tris = np.concatenate([left_panel, right_panel, skin_panel])
    labels = np.array([0, 0, 1, 1, 2, 2])
    parts = [
        dict(name='Hair001', primitive=0, material='Hair', role='hair', hair=True),
        dict(name='Hair002', primitive=0, material='Hair', role='hair', hair=True),
        dict(name='Face', primitive=0, material='Face_SKIN', role='face_skin', hair=False),
    ]
    geom = h.Geometry(tris, labels, parts, np.zeros(3), 70.0, 'sil')
    monkeypatch.setattr(h, 'load_geometry', lambda _path: geom)
    tips = {'Petal.07': left_panel.reshape(-1, 3)[-1].tolist(),
            'Petal.08': right_panel.reshape(-1, 3)[-1].tolist()}
    res = h.inspect_collisions(
        tmp_path / 'sil.vrm', target='face_skin', strand_tips=tips,
        silhouette_gap_views=['front'], silhouette_gap_size=256,
    )
    sg = res['silhouette_gaps']
    assert sg['total_gap_pixels'] > 0 and sg['max_width_px'] >= 5
    front = sg['views']['front']
    assert front['gap_pixels'] == sg['total_gap_pixels']
    assert front['spans']
    top = front['spans'][0]
    assert top['minus_x_strand'] == 'Petal.07' and top['plus_x_strand'] == 'Petal.08'
    # Restricting box to the gap strip matches a subset, and invalid box is rejected.
    boxed = h.analyze_silhouette_gaps(geom, views=['front'], size=256, box=[100, 90, 156, 170])
    assert boxed['box'] == [100, 90, 156, 170] and boxed['total_gap_pixels'] > 0
    with pytest.raises(ValueError, match='INVALID_SILHOUETTE_GAP_BOX'):
        h.analyze_silhouette_gaps(geom, views=['front'], size=256, box=[200, 0, 100, 50])
    assert h.proper_segments is h._proper_segments
