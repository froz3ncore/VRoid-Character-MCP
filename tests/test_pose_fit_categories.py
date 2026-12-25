"""Tests for FB-05 pose_fit category extensions, self-intersection and sub-semantics."""

from __future__ import annotations

from copy import deepcopy
import json

import pytest

from vroid_mcp.garments.extractor import classify_sub_semantic
from vroid_mcp.garments.pose_fit import CATEGORIES, analyze


def _mat(x=0.0, y=0.0, z=0.0):
    return [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]]


def _ref(frame: int, garment_name: str, points, tris, weight_indices, *, extra_bases=None):
    landmarks = {
        "C_Hips": (0.0, 0.9),
        "C_Spine": (0.0, 1.0),
        "C_Neck": (0.0, 1.3),
        "C_Head": (0.0, 1.45),
        "L_UpperLeg": (-0.09, 0.85),
        "R_UpperLeg": (0.09, 0.85),
        "L_Foot": (-0.09, 0.08),
        "R_Foot": (0.09, 0.08),
        "L_UpperArm": (-0.12, 1.25),
        "R_UpperArm": (0.12, 1.25),
    }
    bones = [
        {"name": "J_Bip_" + k, "id": i, "world_matrix": _mat(*p)}
        for i, (k, p) in enumerate(landmarks.items())
    ]

    def mesh(name, pts, faces, j_idx=0):
        n = len(pts)
        return {
            "name": name,
            "world_matrix": _mat(),
            "positions": pts,
            "source_positions": deepcopy(pts),
            "triangles": faces,
            "normals": [[0, 0, 1]] * n,
            "uv0": [[i / max(n, 1), 0.0] for i in range(n)],
            "weights": [{"indices": [j_idx, 0, 0, 0], "weights": [1.0, 0.0, 0.0, 0.0]} for _ in pts],
            "bone_ids": list(range(len(bones))),
            "bindposes": [_mat() for _ in bones],
        }

    garment = mesh(garment_name, points, tris, weight_indices[0])
    for i, bi in enumerate(weight_indices):
        garment["weights"][i] = {"indices": [bi, 0, 0, 0], "weights": [1.0, 0.0, 0.0, 0.0]}

    body = mesh("Body", [[-1, 0, 0], [1, 0, 0], [1, 2, 0], [-1, 2, 0]], [0, 1, 2, 0, 2, 3])
    bases = [body] + (extra_bases or [])
    return {
        "schema": "vroid-wear-reference-v1",
        "wear_token": "tok",
        "item_id": "item",
        "frame": frame,
        "bones": bones,
        "pose_source": "native_edit" if frame == 1 else "native_preview",
        "selected_preview_clip": None if frame == 1 else {"id": "clip", "name": "walk"},
        "base_body_occlusion": {"hidden_vertex_count": 0, "hidden_original_vertex_indices": []},
        "body": body,
        "base_meshes": bases,
        "garments": [garment],
    }


def _save(lab, refs):
    saves = lab / "saves"
    saves.mkdir(exist_ok=True)
    names = []
    for i, payload in enumerate(refs):
        name = f"r{i}.json"
        (saves / name).write_text(json.dumps(payload), encoding="utf8")
        names.append(name)
    return names


def test_sub_semantic_hints():
    assert classify_sub_semantic("N00_000_00_Socks_00_CLOTH", "inner") == "hosiery"
    assert classify_sub_semantic("InnerTop_00_CLOTH", "inner") == "inner_top"
    assert classify_sub_semantic("Accessory_Bag_00_CLOTH", "accessory") == "bag"
    assert classify_sub_semantic("Accessory_Scarf_00_CLOTH", "accessory") == "scarf"
    assert classify_sub_semantic("Accessory_Earclip_00_CLOTH", "accessory") == "earclip"
    assert classify_sub_semantic("Accessory_Headset_00_CLOTH", "accessory") == "headset"
    assert classify_sub_semantic("Shoes_00_Sock_CLOTH", "shoes") == "shoe_with_sock"
    assert classify_sub_semantic("Shoes_00_CLOTH", "shoes") == "footwear"
    assert classify_sub_semantic("Tops_00_CLOTH", "tops") is None


def test_head_accessory_checks_single_bone_and_extra_targets(tmp_path):
    pts = [[0.0, 1.45, 0.02], [0.05, 1.45, 0.02], [0.0, 1.50, 0.02]]
    face = {
        "name": "Face",
        "world_matrix": _mat(),
        "positions": [[-0.2, 1.3, 0.01], [0.2, 1.3, 0.01], [0.0, 1.7, 0.01]],
        "source_positions": [[-0.2, 1.3, 0.01], [0.2, 1.3, 0.01], [0.0, 1.7, 0.01]],
        "triangles": [0, 1, 2],
        "normals": [[0, 0, 1]] * 3,
        "uv0": [[0, 0], [1, 0], [0, 1]],
        "weights": [{"indices": [3, 0, 0, 0], "weights": [1.0, 0.0, 0.0, 0.0]}] * 3,
        "bone_ids": list(range(10)),
        "bindposes": [_mat() for _ in range(10)],
    }
    # Index 3 is C_Head -> clean rigid binding.
    refs_ok = _save(tmp_path, [
        _ref(1, "Headset", pts, [0, 1, 2], [3, 3, 3], extra_bases=[face]),
        _ref(2, "Headset", pts, [0, 1, 2], [3, 3, 3], extra_bases=[face]),
    ])
    res_ok = analyze(
        tmp_path, refs_ok, ["Headset"],
        category="accessory_head", extra_targets=["Face"],
    )
    assert set(res_ok["regions"]) == set(CATEGORIES["accessory_head"])
    assert res_ok["regions"]["head_mount"]["single_head_bone_only"] is True
    assert "non_head_weight_on_head_accessory" not in res_ok["regions"]["head_mount"]["review"]
    assert "Face" in res_ok["regions"]["head_mount"]["poses"][0]

    # Index 2 is C_Neck -> triggers non_head_weight_on_head_accessory.
    tmp_bad = tmp_path / "bad"
    tmp_bad.mkdir()
    refs_bad = _save(tmp_bad, [
        _ref(1, "Headset", pts, [0, 1, 2], [2, 3, 3]),
        _ref(2, "Headset", pts, [0, 1, 2], [2, 3, 3]),
    ])
    res_bad = analyze(tmp_bad, refs_bad, ["Headset"], category="accessory_head")
    assert "non_head_weight_on_head_accessory" in res_bad["regions"]["head_mount"]["review"]


def test_torso_accessory_and_skirt_categories_and_self_intersection(tmp_path):
    # Two crossing non-adjacent triangles (forming an X through z=0) + one UV-seam-sharing adjacent triangle.
    pts = [
        [0.0, 0.95, 0.05], [0.2, 0.95, 0.05], [0.1, 1.25, 0.05],     # tri 0
        [0.1, 1.05, -0.05], [0.1, 1.05, 0.15], [0.1, 1.30, 0.05],    # tri 1 (crosses tri 0!)
        [0.0, 0.95, 0.05], [0.2, 0.95, 0.05], [0.1, 0.70, 0.05],     # tri 2 (shares UV seam coords with tri 0)
    ]
    tris = [0, 1, 2, 3, 4, 5, 6, 7, 8]
    # Weight vertex 0 to R_UpperArm (index 9) to trigger torso accessory arm check.
    refs = _save(tmp_path, [
        _ref(1, "Bag", pts, tris, [9, 1, 1, 1, 1, 1, 1, 1, 1]),
        _ref(2, "Bag", pts, tris, [9, 1, 1, 1, 1, 1, 1, 1, 1]),
    ])
    res = analyze(
        tmp_path, refs, ["Bag"],
        category="accessory_torso", check_self_intersection=True,
    )
    assert set(res["regions"]) == set(CATEGORIES["accessory_torso"])
    assert any("arm_weight_on_torso_accessory" in row.get("review", []) for row in res["regions"].values())
    assert res["self_intersections"][0]["count"] == 1
    assert res["self_intersections"][0]["examples"][0]["triangles"] == [0, 1]

    # Skirt & shoes categories partition cleanly without errors.
    tmp_skirt = tmp_path / "skirt"
    tmp_skirt.mkdir()
    skirt_pts = [
        [-0.12, 0.92, 0.08], [0.12, 0.92, 0.08], [0.0, 0.75, 0.10],
        [-0.18, 0.50, 0.12], [0.18, 0.50, -0.12], [0.0, 0.50, 0.14],
    ]
    r_skirt = _save(tmp_skirt, [
        _ref(1, "Skirt", skirt_pts, [0, 1, 2, 3, 4, 5], [0] * 6),
        _ref(2, "Skirt", skirt_pts, [0, 1, 2, 3, 4, 5], [0] * 6),
    ])
    out_skirt = analyze(tmp_skirt, r_skirt, ["Skirt"], category="skirt")
    assert set(out_skirt["regions"]) == set(CATEGORIES["skirt"])

    tmp_shoes = tmp_path / "shoes"
    tmp_shoes.mkdir()
    shoe_pts = [
        [-0.10, 0.02, 0.05], [-0.08, 0.02, 0.15], [-0.10, 0.25, 0.05],
        [0.10, 0.02, 0.05], [0.08, 0.02, 0.15], [0.10, 0.25, 0.05],
    ]
    r_shoes = _save(tmp_shoes, [
        _ref(1, "Shoes", shoe_pts, [0, 1, 2, 3, 4, 5], [0] * 6),
        _ref(2, "Shoes", shoe_pts, [0, 1, 2, 3, 4, 5], [0] * 6),
    ])
    out_shoes = analyze(tmp_shoes, r_shoes, ["Shoes"], category="shoes")
    assert set(out_shoes["regions"]) == set(CATEGORIES["shoes"])
    assert all(row["status"] == "measured" for row in out_shoes["regions"].values())
