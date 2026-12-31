"""Scale, topology and bind-space regressions for the offline garment workflow."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from vroid_mcp.garments.heel_geometry import (
    enclosed_foot_faces, heel_bone_transforms, inverse_heel_shell, measure_shoe_envelope, protect_before_subsurf,
)
from vroid_mcp.garments.skin_deform import apply_lbs, bake_corrective, skin_matrices

ROOT = Path(__file__).resolve().parents[1]


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hybrid_skirt_keeps_waist_and_follows_both_legs_at_two_scales():
    spring = _load(ROOT / "pipeline/blender-addons/vroid_xwear_direct/spring_templates.py")
    angle = np.linspace(0, 2 * np.pi, 32, endpoint=False)
    points = np.concatenate([np.c_[r * np.sin(angle), np.full(32, height), r * np.cos(angle)]
                             for height, r in ((0.95, 0.15), (0.81, 0.18), (0.62, 0.24))])
    names = ["Hip", "Spine", "LegL", "LegR"]
    roles = {"Hips": "Hip", "UpperChest": "Spine", "LeftUpperLeg": "LegL", "RightUpperLeg": "LegR"}
    landmarks = {"Hips": [0, 0.9, 0], "UpperChest": [0, 1.2, 0],
                 "LeftUpperLeg": [0.08, 0.86, 0], "RightUpperLeg": [-0.08, 0.86, 0],
                 "LeftLowerLeg": [0.08, 0.5, 0], "RightLowerLeg": [-0.08, 0.5, 0]}
    joints = np.zeros((len(points), 4), dtype=np.uint16)
    weights = np.zeros_like(joints, dtype=float)
    weights[:, 0] = 1
    plans = []
    for scale in (1.0, 1.4):
        scaled = {key: np.asarray(point) * scale for key, point in landmarks.items()}
        plan = spring.apply_skirt_ring_springs(
            points * scale, joints, weights, names, scaled, roles, bone_prefix="Skirt",
            per_chain_collider_group_ids={2: ["legs"], 6: ["legs_outer"]},
            per_chain_hit_radius_scale={6: 0.75},
        )
        plans.append(plan)
    first, second = plans
    assert [first["extra_bones"][index * 4]["parent"] for index in (0, 2, 4, 6)] == ["Hip", "LegL", "Hip", "LegR"]
    assert np.array_equal(first["joints"][:32], joints[:32])
    assert np.all(first["joints"][64:, 0] >= len(names))
    assert np.allclose(first["weights"].sum(axis=1), 1)
    assert np.allclose(first["weights"], second["weights"])
    a, b = [np.asarray([item["global_origin"] for item in plan["extra_bones"]]) for plan in plans]
    assert np.allclose(a * 1.4, b)
    assert first["spring_chains"][6]["collider_groups"] == ["legs_outer"]
    assert first["spring_chains"][6]["joints"][0]["hitRadius"] < first["spring_chains"][2]["joints"][0]["hitRadius"]


def test_panel_templates_and_layered_colliders_package_together(tmp_path):
    from test_vrm_packer import _make_template_vrm, _sample_mesh, _write_png
    from vroid_mcp.garments.glb_reader import read_glb
    from vroid_mcp.garments.vrm_packer import pack_multi_prim_vrm

    spring = _load(ROOT / "pipeline/blender-addons/vroid_xwear_direct/spring_templates.py")
    mesh = _sample_mesh()
    mesh["pos_bind"] = np.array([[-.1, .9, .2], [-.1, .6, .2], [.1, .6, .2], [.1, .9, .2]], dtype=float)
    template = _make_template_vrm(tmp_path / "base.vrm")
    texture = _write_png(tmp_path / "base.png", (128, 100, 120, 255))
    names, landmarks = ["Hips", "Spine"], {"Hips": [0, .9, 0], "UpperChest": [0, 1.25, 0]}
    roles = {"Hips": "Hips", "UpperChest": "Spine"}
    args = [mesh["pos_bind"], mesh["joints"], mesh["weights"], names, landmarks, roles]
    groups = spring.layered_capsule_groups("legs", [{"bone": "Hips", "offset": [0, 0, 0],
                                                      "tail": [0, -.4, 0], "radius": .03}])
    scarf = spring.apply_scarf_tail_springs(*args, bone_prefix="Scarf", sections=[0, 0, 1, 1])
    assert scarf["extra_bones"][0]["parent"] == "Spine"
    plan = spring.apply_open_cardigan_hem_springs(
        *args, bone_prefix="Cardigan", sections=[0, 0, 1, 1],
        per_chain_collider_group_ids={0: ["legs"], 1: ["legs_outer"]},
    )
    mesh.update(joints=plan["joints"], weights=plan["weights"])
    path = tmp_path / "cardigan.vrm"
    pack_multi_prim_vrm(template, [{"mesh_data": mesh, "base_png": texture}], path,
                        extra_bones=plan["extra_bones"], spring_chains=plan["spring_chains"], collider_groups=groups)
    extension = read_glb(path).gltf["extensions"]["VRMC_springBone"]
    assert [chain["colliderGroups"] for chain in extension["springs"]] == [[0], [1]]
    capsules = [collider["shape"]["capsule"] for collider in extension["colliders"]]
    assert capsules[0]["tail"] == capsules[1]["tail"]
    assert capsules[0]["radius"] < capsules[1]["radius"]


def test_corrective_forward_error_and_svd_guard():
    points = np.array([[0, 0, 0], [.1, .2, 0], [.1, 0, .1]])
    joints = np.tile([0, 1, 0, 0], (3, 1))
    weights = np.tile([.5, .5, 0, 0], (3, 1))
    matrices = np.repeat(np.eye(4)[None], 2, axis=0)
    matrices[1, :3, 3] = [.01, .02, 0]
    posed = apply_lbs(points, *skin_matrices(joints, weights, matrices))
    delta = np.array([[0, 0, 0], [.003, .002, 0], [0, 0, .004]])
    correct = bake_corrective(points, posed + delta, joints, weights, matrices, rig_scale=.4)
    assert np.allclose(correct["position_delta"], delta)
    assert correct["max_error"] < 1e-8
    matrices[1, 0, 0] = matrices[1, 1, 1] = -1
    guarded = bake_corrective(points, posed + delta + [.1, 0, 0], joints, weights, matrices,
                              preserve_mask=[True, False, False], rig_scale=.4, max_delta_ratio=.03)
    assert guarded["svd_guarded_vertices"] == 3 and guarded["limited_vertices"] > 0
    assert np.array_equal(guarded["position_delta"][0], np.zeros(3))
    assert np.linalg.norm(guarded["position_delta"], axis=1).max() <= .012001


def test_heel_roundtrip_and_shell_envelope():
    matrices = heel_bone_transforms([0, .12, -.1], [0, .10, .06], 30)
    joints = np.tile([0, 1, 0, 0], (3, 1))
    weights = np.array([[1, 0, 0, 0], [.6, .4, 0, 0], [0, 1, 0, 0]])
    points = np.array([[0, .1, -.1], [.03, .07, 0], [0, .06, .09]])
    posed = apply_lbs(points, *skin_matrices(joints, weights, matrices))
    inverse = inverse_heel_shell(posed, joints, weights, matrices)
    assert np.allclose(inverse["pos_bind"], points) and inverse["max_reconstruction_error"] < 1e-12
    assert np.allclose(matrices[1, :3, :3], np.eye(3))
    envelope = protect_before_subsurf(
        points, [[0, 0], [1, 0], [1, 0]], [.01, .01, 0], [[1, 0, 0]] * 3, [True, False, False],
    )
    assert envelope["offsets"][0] == 0
    assert envelope["offsets"][1] == envelope["offsets"][2] > 0
    measured = measure_shoe_envelope(points, [[0, 0], [1, 0], [1, 0]], [[1, 0, 0]] * 3,
                                     [[.035, .07, 0]], [[1, 0]], clearance=.003)
    assert measured["sampled"].tolist() == [False, True, True]
    assert measured["deficit"] == pytest.approx([0, .008, .038])


def test_cavity_mask_is_conservative_and_requires_closure():
    cube = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
    faces = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
             [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
    foot = [[.2, .2, .2], [.8, .2, .2], [.3, .6, .3], [1, .2, .2]]
    foot_faces = [[0, 1, 2], [0, 2, 3], [0, 2, 1]]
    assert enclosed_foot_faces(foot, foot_faces, cube, faces, eligible=[True, True, False]).tolist() == [0]
    with pytest.raises(ValueError, match="closed"):
        enclosed_foot_faces(foot, foot_faces, cube, faces[:-1], eligible=[True, True, False])


def test_hair_subdivision_keeps_endpoints_and_collar_layer_thickness():
    hair = _load(ROOT / "pipeline/tools/normalize_hair_rig.py")
    points = [[0, 1.4, -.10], [0, 1.32, -.14], [0, 1.19, -.22]]
    normalized = hair.subdivide_hair_chain_points(points, .04, 6)
    assert len(normalized) == 6
    assert np.allclose(normalized[[0, -1]], [points[0], points[-1]])
    assert np.linalg.norm(np.diff(normalized, axis=0), axis=1).max() < .051
    layers = np.asarray([[0, 1.24, -.08], [0, 1.24, -.09], [0, 1.24, .09], [0, 1.4, -.08]])
    chest, neck, head = map(np.asarray, ([0, 1.2, 0], [0, 1.30, 0], [0, 1.4, 0]))
    delta = hair.compute_collar_clear_deltas(layers, chest, neck, head)
    assert delta[0, 2] < 0
    assert np.allclose(delta[0], delta[1])
    assert not delta[2:].any()
