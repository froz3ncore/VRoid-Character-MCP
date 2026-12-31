"""Synthetic tests for single-primitive VRM 1.0 packing and audit helpers."""

from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from vroid_mcp.garments.glb_reader import read_glb
from vroid_mcp.garments.vrm_packer import (
    audit_packed_vrm,
    compute_welded_smooth_normals,
    pack_multi_prim_vrm,
    pack_single_prim_vrm,
)
from vroid_mcp.vrm_export import validate_vrm


def _write_png(path: Path, color: tuple[int, int, int, int]) -> Path:
    buf = io.BytesIO()
    Image.new("RGBA", (4, 4), color).save(buf, "PNG")
    path.write_bytes(buf.getvalue())
    return path


def _make_template_vrm(path: Path, *, ibm_first: bool = True, multi_mesh: bool = False,
                       rotated_spine: bool = False) -> Path:
    views: list[dict] = []
    accessors: list[dict] = []
    blob = bytearray()

    def add_view(raw: bytes) -> int:
        blob.extend(bytes(-len(blob) % 4))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)})
        blob.extend(raw)
        return len(views) - 1

    def add_acc(values: np.ndarray, comp_type: int, acc_type: str) -> int:
        accessors.append({
            "bufferView": add_view(values.tobytes()),
            "componentType": comp_type,
            "count": int(len(values)),
            "type": acc_type,
        })
        return len(accessors) - 1

    ibm = np.stack([np.eye(4, dtype="<f4"), np.eye(4, dtype="<f4")], axis=0)
    if rotated_spine:
        spine_world = np.array([[0, -1, 0, 2], [1, 0, 0, 3], [0, 0, 1, 4], [0, 0, 0, 1]])
        ibm[1] = np.linalg.inv(spine_world).T
    pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype="<f4")
    uv = np.array([[0, 0], [1, 0], [0, 1]], dtype="<f4")
    jnt = np.array([[0, 0, 0, 0]] * 3, dtype="<u2")
    wgt = np.array([[1, 0, 0, 0]] * 3, dtype="<f4")
    idx = np.array([0, 1, 2], dtype="<u2")

    if ibm_first:
        a_ibm = add_acc(ibm, 5126, "MAT4")
        a_pos = add_acc(pos, 5126, "VEC3")
    else:
        a_pos = add_acc(pos, 5126, "VEC3")
        a_ibm = add_acc(ibm, 5126, "MAT4")
    a_uv = add_acc(uv, 5126, "VEC2")
    a_jnt = add_acc(jnt, 5123, "VEC4")
    a_wgt = add_acc(wgt, 5126, "VEC4")
    a_idx = add_acc(idx, 5123, "SCALAR")

    img_buf = io.BytesIO()
    Image.new("RGBA", (2, 2), (200, 180, 160, 255)).save(img_buf, "PNG")
    v_img = add_view(img_buf.getvalue())

    nodes = [
        {"name": "Hips", "children": [1]},
        {"name": "Spine"},
        {"name": "Body", "mesh": 0, "skin": 0},
    ]
    if rotated_spine:
        nodes[1].update(rotation=[0, 0, 2**-0.5, 2**-0.5], translation=[2, 3, 4])
    meshes = [{
        "name": "Body",
        "primitives": [{
            "attributes": {"POSITION": a_pos, "TEXCOORD_0": a_uv, "JOINTS_0": a_jnt, "WEIGHTS_0": a_wgt},
            "indices": a_idx,
            "material": 0,
        }],
    }]
    if multi_mesh:
        nodes.append({"name": "Extra", "mesh": 1, "skin": 0})
        meshes.append({
            "name": "Extra",
            "primitives": [{
                "attributes": {"POSITION": a_pos, "TEXCOORD_0": a_uv, "JOINTS_0": a_jnt, "WEIGHTS_0": a_wgt},
                "indices": a_idx,
                "material": 0,
            }],
        })

    doc = {
        "asset": {"version": "2.0", "generator": "SyntheticTemplate"},
        "scene": 0,
        "scenes": [{"nodes": [0, 2] + ([3] if multi_mesh else [])}],
        "nodes": nodes,
        "skins": [{"joints": [0, 1], "inverseBindMatrices": a_ibm}],
        "meshes": meshes,
        "materials": [{
            "name": "Body_00_SKIN",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
        }],
        "textures": [{"source": 0}],
        "images": [{"bufferView": v_img, "mimeType": "image/png"}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
        "extensionsUsed": ["VRMC_vrm"],
        "extensions": {
            "VRMC_vrm": {
                "specVersion": "1.0",
                "meta": {
                    "name": "Template",
                    "version": "1.0",
                    "authors": ["Tester"],
                    "thumbnailImage": 0,
                },
                "humanoid": {"humanBones": {"hips": {"node": 0}, "spine": {"node": 1}}},
                "firstPerson": {"meshAnnotations": [{"node": 2, "type": "both"}]},
                "expressions": {
                    "preset": {
                        "happy": {
                            "materialColorBinds": [{"material": 0, "type": "color", "targetValue": [1, 1, 1, 1]}],
                        }
                    }
                },
            }
        },
    }
    raw_json = json.dumps(doc).encode("utf-8")
    raw_json += b" " * (-len(raw_json) % 4)
    blob.extend(bytes(-len(blob) % 4))
    chunks = struct.pack("<I4s", len(raw_json), b"JSON") + raw_json + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)
    return path


def _sample_mesh(vertex_count: int = 4) -> dict[str, np.ndarray]:
    if vertex_count == 4:
        pos = np.array([[0, 0, 0], [0.2, 0, 0], [0.2, 0.3, 0], [0, 0.3, 0]], dtype=np.float32)
        faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    else:
        pos = np.zeros((vertex_count, 3), dtype=np.float32)
        pos[:, 0] = np.linspace(0.0, 1.0, vertex_count, dtype=np.float32)
        pos[1::3, 1] = 0.01
        faces = np.array([[0, 1, 2]], dtype=np.int32)
    uv = np.zeros((vertex_count, 2), dtype=np.float32)
    joints = np.zeros((vertex_count, 4), dtype=np.int32)
    joints[:, 1] = 1
    weights = np.zeros((vertex_count, 4), dtype=np.float32)
    weights[:, 0] = 0.7
    weights[:, 1] = 0.3
    return {"pos_bind": pos, "uv": uv, "joints": joints, "weights": weights, "faces": faces}


def test_compute_welded_smooth_normals_welds_uv_seams_and_handles_degenerate():
    pos = np.array([
        [0, 0, 0], [1, 0, 0], [0, 1, 0],
        [0, 0, 0], [0, 0, 1], [1, 0, 0],
        [2, 2, 2], [2, 2, 2], [2, 2, 2],
    ], dtype=np.float32)
    faces = np.array([[0, 1, 2], [3, 5, 4], [6, 7, 8]], dtype=np.int32)
    normals = compute_welded_smooth_normals(pos, faces)
    assert normals.shape == pos.shape
    assert np.isfinite(normals).all()
    assert np.allclose(normals[0], normals[3], atol=1e-6)
    assert np.allclose(normals[1], normals[5], atol=1e-6)
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-5)


def test_pack_single_prim_vrm_dual_outline_and_roundtrip_audit(tmp_path):
    template = _make_template_vrm(tmp_path / "template.vrm", ibm_first=False, multi_mesh=True)
    base_png = _write_png(tmp_path / "base.png", (240, 220, 200, 255))
    shift_png = _write_png(tmp_path / "shift.png", (180, 180, 180, 255))
    nrm_png = _write_png(tmp_path / "nrm.png", (128, 128, 255, 255))
    mesh = _sample_mesh(4)

    out_ink = tmp_path / "garment_ink.vrm"
    out_clean = tmp_path / "garment_no_outline.vrm"
    res_ink = pack_single_prim_vrm(
        template, mesh, base_png, out_ink,
        shift_png=shift_png, nrm_png=nrm_png,
        material_name="Tops_00_CLOTH", mesh_name="Top",
        target_mesh_name="Body", disable_outline=False,
        meta_name="TestTop", meta_authors=["UnitTest"],
    )
    res_clean = pack_single_prim_vrm(
        template, mesh, base_png, out_clean,
        material_name="Tops_00_CLOTH", mesh_name="Top",
        disable_outline=True, meta_name="TestTop",
    )

    assert res_ink["index_component_type"] == 5123
    assert res_ink["outline_mode"] == "worldCoordinates"
    assert res_ink["has_shift_texture"] is True and res_ink["has_normal_texture"] is True
    assert res_clean["outline_mode"] == "none"
    assert res_clean["has_shift_texture"] is False and res_clean["has_normal_texture"] is False

    parsed_ink = read_glb(out_ink)
    mtoon_ink = parsed_ink.gltf["materials"][0]["extensions"]["VRMC_materials_mtoon"]
    assert mtoon_ink["outlineWidthMode"] == "worldCoordinates"
    assert mtoon_ink["shadingShiftTexture"]["index"] == 1
    assert parsed_ink.gltf["materials"][0]["normalTexture"]["index"] == 2
    assert "thumbnailImage" not in parsed_ink.gltf["extensions"]["VRMC_vrm"]["meta"]
    assert "expressions" not in parsed_ink.gltf["extensions"]["VRMC_vrm"]
    assert "mesh" not in parsed_ink.gltf["nodes"][3]

    parsed_clean = read_glb(out_clean)
    mtoon_clean = parsed_clean.gltf["materials"][0]["extensions"]["VRMC_materials_mtoon"]
    assert mtoon_clean["outlineWidthMode"] == "none"
    assert mtoon_clean["outlineWidthFactor"] == 0.0
    assert validate_vrm(out_clean, vrm_version=1)["materials"] == 1

    audit = audit_packed_vrm(out_ink, base_vrm=template, slot="tops")
    assert audit["ok"] is True
    assert audit["groups"] == ["tops"]
    assert audit["has_errors"] is False
    assert audit["has_skeleton_conflicts"] is False

    tools_dir = Path(__file__).resolve().parents[1] / "tools"
    sys.path.insert(0, str(tools_dir))
    try:
        import vrm_inspect
        inspected = vrm_inspect.inspect(
            out_ink,
            allow_no_expressions=True,
            allow_no_springs=True,
        )
        assert inspected["vrm_version"] == "1.0"
        assert inspected["materials"] == 1
        assert all(f.startswith("humanoid is missing required bones:") for f in inspected["findings"])
    finally:
        sys.path.remove(str(tools_dir))


def test_pack_single_prim_vrm_switches_to_uint32_above_65534(tmp_path):
    template = _make_template_vrm(tmp_path / "template.vrm")
    base_png = _write_png(tmp_path / "base.png", (100, 120, 140, 255))
    mesh = _sample_mesh(65535)
    out = tmp_path / "large.vrm"
    result = pack_single_prim_vrm(template, mesh, base_png, out)
    assert result["index_component_type"] == 5125
    assert read_glb(out).gltf["accessors"][6]["componentType"] == 5125


def test_pack_single_prim_vrm_rejects_overwrite_and_invalid_inputs(tmp_path):
    template = _make_template_vrm(tmp_path / "template.vrm")
    base_png = _write_png(tmp_path / "base.png", (100, 120, 140, 255))
    not_png = tmp_path / "bad.png"
    not_png.write_bytes(b"not-a-png")
    existing = tmp_path / "exists.vrm"
    existing.write_bytes(b"keep")
    mesh = _sample_mesh(4)

    with pytest.raises(FileExistsError):
        pack_single_prim_vrm(template, mesh, base_png, existing)
    assert existing.read_bytes() == b"keep"

    with pytest.raises(ValueError, match=r"\.vrm"):
        pack_single_prim_vrm(template, mesh, base_png, tmp_path / "wrong.glb")

    with pytest.raises(ValueError, match="PNG"):
        pack_single_prim_vrm(template, mesh, not_png, tmp_path / "bad_png.vrm")

    bad_joint = dict(mesh, joints=np.full((4, 4), 9, dtype=np.int32))
    with pytest.raises(ValueError, match="joints"):
        pack_single_prim_vrm(template, bad_joint, base_png, tmp_path / "bad_joint.vrm")

    bad_weight = dict(mesh, weights=np.zeros((4, 4), dtype=np.float32))
    with pytest.raises(ValueError, match="weight"):
        pack_single_prim_vrm(template, bad_weight, base_png, tmp_path / "bad_weight.vrm")


def test_multi_surface_morph_skin_and_spring_roundtrip(tmp_path):
    template = _make_template_vrm(tmp_path / "template.vrm")
    texture = _write_png(tmp_path / "base.png", (80, 100, 140, 120))
    opaque = _sample_mesh()
    opaque["joints"][:, 1] = 2
    lace = _sample_mesh()
    lace["joints"][:, 1] = 3
    lift = np.array([[0, 0, 0.01]] * len(opaque["pos_bind"]), dtype=np.float32)
    flip = -lift
    path = tmp_path / "layered.vrm"
    result = pack_multi_prim_vrm(
        template,
        [
            {"mesh_data": opaque, "base_png": texture, "material_name": "Tops_00_CLOTH",
             "morph_targets": {"Lift": lift}, "shading_toony": 0.49},
            {"mesh_data": lace, "base_png": texture, "material_name": "Tops_01_LACE",
             "morph_targets": {"Flip": flip}, "alpha_mode": "MASK", "alpha_cutoff": 0.26},
            {"mesh_data": lace, "base_png": texture, "material_name": "Tops_02_VEIL",
             "alpha_mode": "BLEND", "shift_png": texture, "nrm_png": texture},
        ],
        path,
        extra_bones=[
            {"name": "Tip", "parent": "Hem", "global_origin": (0.1, 0.8, 0.4)},
            {"name": "Hem", "parent": "Spine", "global_origin": (0, 1, 0.3)},
        ],
        spring_chains=[{"name": "Hem swing", "joints": [{"bone": "Hem", "hitRadius": 0.01}, {"bone": "Tip"}]}],
    )
    packed = read_glb(path)
    doc = packed.gltf
    mesh = doc["meshes"][0]
    skin = doc["skins"][0]
    assert result["vertex_count"] == 12 and result["bone_count"] == 4
    assert result["validation"]["materials"] == 3 and result["validation"]["springs"] == 1
    assert mesh["extras"]["targetNames"] == ["Lift", "Flip"]
    assert mesh["weights"] == [0.0, 0.0]
    assert [doc["nodes"][i]["name"] for i in skin["joints"]] == ["Hips", "Spine", "Tip", "Hem"]
    hem, tip = doc["nodes"][4], doc["nodes"][3]
    assert hem["children"] == [3] and doc["nodes"][1]["children"] == [4]
    assert tip["translation"] == pytest.approx([0.1, -0.2, 0.1])
    assert hem["translation"] == pytest.approx([0, 1, 0.3])
    bind = packed.read_accessor(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    assert np.array_equal(bind[:2], np.repeat(np.eye(4)[None], 2, axis=0))
    assert np.allclose(bind[2:, :3, 3], [[-0.1, -0.8, -0.4], [0, -1, -0.3]])
    expected = [(lift, np.zeros_like(lift)), (np.zeros_like(flip), flip), (lift * 0, flip * 0)]
    for primitive, pair in zip(mesh["primitives"], expected):
        for target, delta in zip(primitive["targets"], pair):
            accessor = target["POSITION"]
            assert np.array_equal(packed.read_accessor(accessor), delta)
            assert np.allclose(doc["accessors"][accessor]["min"], delta.min(axis=0))
            assert np.allclose(doc["accessors"][accessor]["max"], delta.max(axis=0))
    materials = doc["materials"]
    assert [material["alphaMode"] for material in materials] == ["OPAQUE", "MASK", "BLEND"]
    assert materials[1]["alphaCutoff"] == 0.26
    veil = materials[2]["extensions"]["VRMC_materials_mtoon"]
    assert veil["shadeMultiplyTexture"]["index"] == 2
    assert veil["shadingShiftTexture"]["index"] == 3
    assert materials[2]["normalTexture"]["index"] == 4
    mapping = {"by_material": {"Tops_01_LACE": "tops", "Tops_02_VEIL": "tops"}}
    audit = audit_packed_vrm(path, base_vrm=template, slot="tops", mapping=mapping)
    assert audit["ok"], audit["diagnostics"]


def test_single_surface_rejects_invalid_new_payload_without_publishing(tmp_path):
    template = _make_template_vrm(tmp_path / "template.vrm")
    texture = _write_png(tmp_path / "base.png", (1, 2, 3, 4))
    mesh = _sample_mesh()
    out = tmp_path / "packed.vrm"
    with pytest.raises(ValueError, match="Cycle"):
        pack_single_prim_vrm(
            template, mesh, texture, out,
            extra_bones=[{"name": "Loop", "parent": "Loop", "global_origin": [0, 0, 0]}],
        )
    with pytest.raises(ValueError, match="position deltas"):
        pack_single_prim_vrm(template, mesh, texture, out, morph_targets={"Bad": np.zeros((1, 3))})
    with pytest.raises(ValueError, match="alpha_mode"):
        pack_single_prim_vrm(template, mesh, texture, out, alpha_mode="TRANSLUCENT")
    assert not out.exists()


def test_new_joint_preserves_bind_transform_under_rotated_parent(tmp_path):
    template = _make_template_vrm(tmp_path / "rotated.vrm", rotated_spine=True)
    texture = _write_png(tmp_path / "base.png", (1, 2, 3, 4))
    mesh = _sample_mesh()
    mesh["joints"][:, 1] = 2
    path = tmp_path / "aux.vrm"
    pack_single_prim_vrm(template, mesh, texture, path,
                         extra_bones=[{"name": "Sleeve", "parent": "Spine", "global_origin": [3, 3, 5]}])
    packed = read_glb(path)
    skin = packed.gltf["skins"][0]
    local = packed.gltf["nodes"][skin["joints"][2]]["translation"]
    assert local == pytest.approx([0, -1, 1])
    world = np.array([[0, -1, 0, 3], [1, 0, 0, 3], [0, 0, 1, 5], [0, 0, 0, 1]])
    inverse_bind = packed.read_accessor(skin["inverseBindMatrices"])[2].reshape(4, 4).T
    assert np.allclose(world @ inverse_bind, np.eye(4))
