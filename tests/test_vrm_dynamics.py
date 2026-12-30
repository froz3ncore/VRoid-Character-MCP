"""Unit tests for offline pure-NumPy VRM 1.0 VRMC_springBone dynamics inspection."""
from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from vroid_mcp import vrm_dynamics
from vroid_mcp.server import create_server


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data + (b'\x00' * ((4 - rem) % 4))


def _make_synthetic_vrm(
    path: Path,
    *,
    hair_z_m: float = 0.09,
    stiffness: float = 0.35,
    drag: float = 0.2,
    collider_radius: float = 0.0,
    include_springs: bool = True,
    second_layer: bool = False,
) -> Path:
    """Build a minimal valid skinned VRM 1.0 GLB with neck->head->hair_root->hair_tip."""
    # Nodes:
    # 0: Root [0, 0, 0]
    # 1: Neck [0, 1.35, 0] (child of 0)
    # 2: Head [0, 0.10, 0] (child of 1 -> world [0, 1.45, 0])
    # 3: LeftEye [0.03, 0.07, 0.08] (child of 2)
    # 4: RightEye [-0.03, 0.07, 0.08] (child of 2)
    # 5: HairRoot [0.06, 0.08, hair_z_m] (child of 2)
    # 6: HairTip  [0.0, -0.14, 0.0] (child of 5 -> hangs down 140 mm along -Y)
    # 7: Hair001 mesh node (child of 0, skinned to HairRoot=5)
    # 8: Face mesh node (child of 0, skinned to Head=2)
    head_y = 1.45
    hair_root_w = np.array([0.06, head_y + 0.08, hair_z_m], dtype=np.float32)

    # Hair strand: vertical thin ribbon hanging from hair_root_w down 140 mm.
    # Vertices are in world/mesh rest coords; IBM brings them into joint local space.
    h_pos = np.array([
        [hair_root_w[0] - 0.008, hair_root_w[1], hair_root_w[2]],
        [hair_root_w[0] + 0.008, hair_root_w[1], hair_root_w[2]],
        [hair_root_w[0] - 0.008, hair_root_w[1] - 0.14, hair_root_w[2]],
        [hair_root_w[0] + 0.008, hair_root_w[1] - 0.14, hair_root_w[2]],
    ], dtype=np.float32)
    h_idx = np.array([0, 2, 1, 1, 2, 3], dtype=np.uint16)
    # Top 2 vertices rigid to head (skin joint 0 -> node 2), bottom 2 weighted to hair root (skin joint 1 -> node 5).
    h_joints = np.array([[0, 0, 0, 0], [0, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]], dtype=np.uint8)
    h_weights = np.array([[1, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0]], dtype=np.float32)

    # Face skin patch: vertical cheek plane at x = 0.055, spanning y = head_y-0.08..head_y+0.06, z = 0.04..0.12.
    # When hair_z_m is close to the cheek (e.g. x=0.06 vs cheek x=0.055), swaying hair sweeps through it.
    f_pos = np.array([
        [0.048, head_y - 0.08, 0.02],
        [0.048, head_y + 0.06, 0.02],
        [0.048, head_y - 0.08, 0.12],
        [0.048, head_y + 0.06, 0.12],
    ], dtype=np.float32)
    f_idx = np.array([0, 1, 2, 2, 1, 3], dtype=np.uint16)
    f_joints = np.zeros((4, 4), dtype=np.uint8)
    f_weights = np.array([[1, 0, 0, 0]] * 4, dtype=np.float32)

    def inv_trans(pos):
        m = np.eye(4, dtype=np.float32)
        m[:3, 3] = -np.asarray(pos, dtype=np.float32)
        return m.T  # glTF column-major flat order

    ibm_hair = np.stack([inv_trans([0.0, head_y, 0.0]), inv_trans(hair_root_w)], axis=0)
    ibm_face = np.stack([inv_trans([0.0, head_y, 0.0])], axis=0)

    bin_chunks = []
    views = []
    accessors = []

    def add_buf(arr: np.ndarray, comp_type: int, acc_type: str):
        raw = arr.tobytes()
        off = sum(len(c) for c in bin_chunks)
        bin_chunks.append(_pad4(raw))
        vi = len(views)
        views.append({'buffer': 0, 'byteOffset': off, 'byteLength': len(raw)})
        ai = len(accessors)
        accessors.append({'bufferView': vi, 'componentType': comp_type, 'count': len(arr), 'type': acc_type})
        return ai

    h_pos_a = add_buf(h_pos, 5126, 'VEC3')
    h_idx_a = add_buf(h_idx, 5123, 'SCALAR')
    h_j_a = add_buf(h_joints, 5121, 'VEC4')
    h_w_a = add_buf(h_weights, 5126, 'VEC4')
    f_pos_a = add_buf(f_pos, 5126, 'VEC3')
    f_idx_a = add_buf(f_idx, 5123, 'SCALAR')
    f_j_a = add_buf(f_joints, 5121, 'VEC4')
    f_w_a = add_buf(f_weights, 5126, 'VEC4')
    ibm_h_a = add_buf(ibm_hair, 5126, 'MAT4')
    ibm_f_a = add_buf(ibm_face, 5126, 'MAT4')

    if second_layer:
        # A second strand slants through the middle of the first. Share the
        # indices and skinning attributes to check copy-on-write behavior.
        tilted = h_pos.copy()
        tilted[:, 2] += [-.005, .005, -.005, .005]
        tilted_a = add_buf(tilted, 5126, 'VEC3')
    bin_blob = b''.join(bin_chunks)
    nodes = [
        {'name': 'Root', 'children': [1, 7, 8]},
        {'name': 'Neck', 'translation': [0.0, 1.35, 0.0], 'children': [2]},
        {'name': 'Head', 'translation': [0.0, 0.10, 0.0], 'children': [3, 4, 5]},
        {'name': 'LeftEye', 'translation': [0.03, 0.07, 0.08]},
        {'name': 'RightEye', 'translation': [-0.03, 0.07, 0.08]},
        {'name': 'HairRoot', 'translation': [0.06, 0.08, hair_z_m], 'children': [6]},
        {'name': 'HairTip', 'translation': [0.0, -0.14, 0.0]},
        {'name': 'Hair001', 'mesh': 0, 'skin': 0},
        {'name': 'Face', 'mesh': 1, 'skin': 1},
    ]
    extensions = {
        'VRMC_vrm': {
            'specVersion': '1.0',
            'meta': {'name': 'Synth', 'authors': ['Test']},
            'humanoid': {
                'humanBones': {
                    'hips': {'node': 0}, 'neck': {'node': 1}, 'head': {'node': 2},
                    'leftEye': {'node': 3}, 'rightEye': {'node': 4},
                }
            },
        },
    }
    if include_springs:
        colliders = []
        cgroups = []
        if collider_radius > 0:
            colliders.append({'node': 2, 'shape': {'sphere': {'offset': [0.0, 0.0, 0.0], 'radius': collider_radius}}})
            colliders.append({'node': 1, 'shape': {'capsule': {'offset': [0.0, 0.0, 0.0], 'tail': [0.0, 0.08, 0.0], 'radius': 0.04}}})
            cgroups.append({'colliders': [0, 1]})
        extensions['VRMC_springBone'] = {
            'colliders': colliders,
            'colliderGroups': cgroups,
            'springs': [{
                'name': 'Hair',
                'center': 0,
                'colliderGroups': [0] if cgroups else [],
                'joints': [
                    {'node': 5, 'hitRadius': 0.002, 'stiffness': stiffness,
                     'gravityPower': 0.0, 'gravityDir': [0.0, -1.0, 0.0], 'dragForce': drag},
                    {'node': 6},
                ],
            }],
        }

    doc = {
        'asset': {'version': '2.0'},
        'scene': 0,
        'scenes': [{'nodes': [0]}],
        'nodes': nodes,
        'skins': [
            {'joints': [2, 5], 'inverseBindMatrices': ibm_h_a},
            {'joints': [2], 'inverseBindMatrices': ibm_f_a},
        ],
        'materials': [
            {'name': 'N00_000_Hair_00_HAIR'},
            {'name': 'N00_000_00_Face_00_SKIN'},
        ],
        'meshes': [
            {'name': 'Hair001', 'primitives': [{'indices': h_idx_a, 'material': 0,
                'attributes': {'POSITION': h_pos_a, 'JOINTS_0': h_j_a, 'WEIGHTS_0': h_w_a}}]},
            {'name': 'Face', 'primitives': [{'indices': f_idx_a, 'material': 1,
                'attributes': {'POSITION': f_pos_a, 'JOINTS_0': f_j_a, 'WEIGHTS_0': f_w_a}}]},
        ],
        'buffers': [{'byteLength': len(bin_blob)}],
        'bufferViews': views,
        'accessors': accessors,
        'extensions': extensions,
    }
    if second_layer:
        nodes[0]['children'].append(len(nodes))
        nodes.append({'name': 'Hair002', 'mesh': 2, 'skin': 0})
        doc['meshes'].append({'name': 'Hair002', 'primitives': [
            {'indices': h_idx_a, 'material': 0, 'attributes': {
                'POSITION': tilted_a, 'JOINTS_0': h_j_a, 'WEIGHTS_0': h_w_a}}]})
    j_bytes = json.dumps(doc).encode('utf-8')
    j_bytes += b' ' * ((4 - len(j_bytes) % 4) % 4)
    chunks = struct.pack('<I4s', len(j_bytes), b'JSON') + j_bytes + struct.pack('<I4s', len(bin_blob), b'BIN\x00') + bin_blob
    path.write_bytes(struct.pack('<4sII', b'glTF', 2, 12 + len(chunks)) + chunks)
    return path


def test_dynamic_collision_catches_swaying_strand_and_attributes_label(tmp_path):
    vrm = _make_synthetic_vrm(tmp_path / 'hit.vrm', hair_z_m=0.07, stiffness=0.25, drag=0.15)
    # Strand sits 4 mm outside the cheek at rest (x=0.052..0.068 vs cheek x=0.048),
    # so rest pose has 0 collisions, but a fast yaw turn swings it through the cheek plane!
    tips = {'Cover.04': [68.0, -60.0, 70.0]}
    keys = [[0.0, 0.0, 0.0, 0.0], [0.25, -45.0, 0.0, 0.0], [0.55, 45.0, 0.0, 0.0], [1.2, 0.0, 0.0, 0.0]]
    res = vrm_dynamics.inspect_hair_dynamics(
        vrm, motion='custom', keyframes=keys, fps=30, substeps_per_frame=2,
        strand_tips=tips, tip_match_mm=2.0, include_frame_series=True,
    )
    assert res['schema'] == 'vroid-hair-dynamics-v1'
    assert res['frame_count'] == 36
    assert res['peak_mm'] > 10.0
    assert res['peak_strand'] == 'Cover.04'
    assert res['segments'] > 0 and res['hit_frame_count'] > 0
    assert res['colliding_strands'][0]['strand_label'] == 'Cover.04'
    assert 'Cover' in res['group_motion']
    assert len(res['frames']) == 36
    assert res['spring_summary']['by_name']['Hair']['chains'] == 1


def test_stiff_cleared_strand_and_collider_pushout(tmp_path):
    # Collider radius 0.12 pushes hair tip outward at rest/motion while keeping it clear of cheek.
    vrm = _make_synthetic_vrm(tmp_path / 'clear.vrm', hair_z_m=0.16, stiffness=0.95, drag=0.5, collider_radius=0.12)
    keys = [[0.0, 0.0, 0.0, 0.0], [0.3, -35.0, -15.0, 0.0], [0.8, 0.0, 0.0, 0.0]]
    res = vrm_dynamics.inspect_hair_dynamics(
        vrm, motion='custom', keyframes=keys, fps=20, substeps_per_frame=2,
        exposed_views=['front'], exposed_size=128,
    )
    assert res['segments'] == 0 and res['hit_frame_count'] == 0
    assert res['peak_mm'] > 0.0
    assert res['spring_summary']['collider_summary']['sphere'] == 1
    assert res['spring_summary']['collider_summary']['capsule'] == 1
    assert 'dynamic_exposed_crossings' in res and '0' in res['dynamic_exposed_crossings']


def test_dynamics_validation_and_offline_tool(tmp_path):
    saves = tmp_path / 'saves'
    saves.mkdir()
    no_spring = _make_synthetic_vrm(saves / 'nospring.vrm', include_springs=False)
    with pytest.raises(ValueError, match='NO_SPRING_BONES'):
        vrm_dynamics.inspect_hair_dynamics(no_spring)
    vrm = _make_synthetic_vrm(saves / 'ok.vrm', hair_z_m=0.16, stiffness=0.9)
    with pytest.raises(ValueError, match='INVALID_MOTION'):
        vrm_dynamics.inspect_hair_dynamics(vrm, motion='unknown')
    with pytest.raises(ValueError, match='INVALID_KEYFRAMES'):
        vrm_dynamics.inspect_hair_dynamics(vrm, motion='custom', keyframes=[[0.5, 0, 0, 0], [1.0, 10, 0, 0]])
    with pytest.raises(ValueError, match='INVALID_KEYFRAMES'):
        vrm_dynamics.inspect_hair_dynamics(vrm, motion='custom', keyframes=[[0.0, 0, 0, 0], [0.0, 10, 0, 0]])

    # Offline MCP tool runs without starting VRoid Studio.
    server = create_server(tmp_path, 'F00', profile='hair')
    res = asyncio.run(server.call_tool('inspect_vrm_hair_dynamics', {
        'filename': 'ok.vrm', 'motion': 'custom',
        'keyframes': [[0.0, 0.0, 0.0, 0.0], [0.4, -30.0, 0.0, 0.0], [0.8, 0.0, 0.0, 0.0]],
        'fps': 20, 'check_stride': 2,
    }))
    payload = res[0] if isinstance(res, tuple) else res
    out = json.loads(payload[0].text)
    assert out['schema'] == 'vroid-hair-dynamics-v1'
    assert out['segments'] == 0 and out['peak_mm'] > 0.0


def test_separate_layers_mcp_preview_save_and_dynamic_recheck(tmp_path):
    from vroid_mcp.hair_geometry import load_geometry
    from vroid_mcp.hair_clearance import separate_layers

    saves = tmp_path / 'saves'
    saves.mkdir()
    source = _make_synthetic_vrm(saves / 'two.vrm', second_layer=True)
    original = source.read_bytes()
    server = create_server(tmp_path, 'F00', profile='hair')
    layers = [['Hair001'], ['Hair002']]

    def call(tool, **kw):
        res = asyncio.run(server.call_tool(tool, kw))
        payload = res[0] if isinstance(res, tuple) else res
        return json.loads(payload[0].text)

    args = dict(filename=source.name, outer=layers[0], inner=layers[1],
                direction=[0., 0., 2.], inner_share=.5)
    tool = 'separate_vrm_hair_layers'
    preview = call(tool, **args)
    assert preview['before']['layers']['segments'] > 0
    assert preview['after']['layers']['segments'] == 0
    assert not preview['written'] and list(saves.iterdir()) == [source]
    limited = call(tool, **args, max_move_mm=1., output='blocked.vrm')
    assert 'insufficient_clearance' in limited['blockers']
    assert not limited['written'] and not (saves/'blocked.vrm').exists()
    result = call(tool, **args, output='fixed.vrm')
    assert result['written'] and result['after'] == preview['after']
    fixed = saves/'fixed.vrm'
    g = load_geometry(fixed)
    assert result['sha256'] == g.digest
    assert source.read_bytes() == original
    for i, part in enumerate(g.parts):
        z = g.triangles[g.labels == i, :, 2]
        if part['name'] == 'Hair001':
            assert z.min() == pytest.approx(93.5, abs=.001)
        if part['name'] == 'Hair002':
            assert z.max() == pytest.approx(91.5, abs=.001)
    with pytest.raises(FileExistsError):
        separate_layers(source, *layers, [0, 0, 1], output=fixed)
    motion = dict(motion='custom', keyframes=[[0., 0., 0., 0.], [.2, 0., 0., 0.]], layer_pair=layers)
    before = call('inspect_vrm_hair_dynamics', filename=source.name, **motion)
    after = call('inspect_vrm_hair_dynamics', filename=fixed.name, **motion)
    assert before['layer_crossings']['hit_frame_count'] == 6
    assert after['layer_crossings']['hit_frame_count'] == 0
    assert after['layer_crossings']['checked_frame_count'] == 6


def test_clearance_edge_contacts_and_validation():
    from vroid_mcp.hair_clearance import _contacts, select_layers, separate_layers

    # Crossing strips with no corner inside the opposite triangle.
    a = np.array([[[-8., -1., 0.], [8., -1., 0.], [6., 1., 0.]]])
    b = np.array([[[-1., -8., 2.], [-1., 8., 2.], [1., 6., 2.]]])
    hits = list(_contacts(a, b, np.array([0., 0., 1.]), 1.))
    assert len(hits) == 1 and np.allclose(hits[0][1], 3.)
    with pytest.raises(ValueError, match='disjoint'):
        select_layers([], ['a'], ['a'])
    with pytest.raises(ValueError, match='ambiguous'):
        select_layers([dict(role='hair', name='a')]*2, ['a'], ['b'])
    with pytest.raises(ValueError, match='direction'):
        separate_layers(None, ['a'], ['b'], [0, 0, 0])
