"""Tests for FB-06 connected-component ear-tuck and skin neck-seam helpers."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import struct

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tuck = _load("tuck_vrm_hair_test", "pipeline/tools/tuck_vrm_hair.py")
seam = _load("match_skin_neck_seam_test", "pipeline/tools/match_skin_neck_seam.py")


def _make_hair_vrm(path: Path) -> Path:
    views, accessors, blob = [], [], bytearray()

    def add_view(raw: bytes) -> int:
        blob.extend(bytes(-len(blob) % 4))
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)})
        blob.extend(raw)
        return len(views) - 1

    def add_acc(arr: np.ndarray, comp_type: int, acc_type: str) -> int:
        accessors.append({
            "bufferView": add_view(arr.tobytes()),
            "componentType": comp_type,
            "count": int(len(arr)),
            "type": acc_type,
        })
        return len(accessors) - 1

    # Face spans x in [-0.10, 0.10], y in [1.30, 1.55], z in [-0.08, 0.08]
    face_pos = np.array([
        [-0.10, 1.30, -0.08], [0.10, 1.30, 0.08], [0.0, 1.55, 0.08],
    ], dtype="<f4")
    face_idx = np.array([0, 1, 2], dtype="<u2")

    # Three distinct hair strand components:
    # 0) bangs (|x| <= 0.02): must stay untouched
    # 1) cheek lock (x ~ 0.08, z in [0.04, 0.07]): kept in front of ear
    # 2) ear-occluding strand (x ~ 0.09, y from 1.54 down to 1.36, z ~ -0.01): tucked behind ear
    hair_pos = np.array([
        [0.0, 1.50, 0.09], [0.02, 1.44, 0.09], [-0.02, 1.44, 0.09],       # bangs (0,1,2)
        [0.08, 1.52, 0.05], [0.09, 1.42, 0.06], [0.07, 1.42, 0.04],       # cheek lock (3,4,5)
        [0.09, 1.54, -0.01], [0.10, 1.42, -0.01], [0.08, 1.36, -0.01],    # ear-occluding (6,7,8)
    ], dtype="<f4")
    hair_nrm = np.tile(np.array([[0.0, 0.0, 1.0]], dtype="<f4"), (len(hair_pos), 1))
    hair_idx = np.array([0, 1, 2, 3, 4, 5, 6, 7, 8], dtype="<u2")

    a_fpos = add_acc(face_pos, 5126, "VEC3")
    a_fidx = add_acc(face_idx, 5123, "SCALAR")
    a_hpos = add_acc(hair_pos, 5126, "VEC3")
    a_hnrm = add_acc(hair_nrm, 5126, "VEC3")
    a_hidx = add_acc(hair_idx, 5123, "SCALAR")

    doc = {
        "asset": {"version": "2.0", "generator": "HairTest"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1, 2]}],
        "nodes": [
            {"name": "Head", "translation": [0.0, 1.40, 0.0]},
            {"name": "Face", "mesh": 0, "skin": 0},
            {"name": "Hair", "mesh": 1, "skin": 0},
        ],
        "skins": [{"joints": [0]}],
        "meshes": [
            {"name": "Face", "primitives": [{"attributes": {"POSITION": a_fpos}, "indices": a_fidx, "material": 0}]},
            {"name": "Hair", "primitives": [
                {"attributes": {"POSITION": a_hpos, "NORMAL": a_hnrm}, "indices": a_hidx, "material": 1},
                {"attributes": {"POSITION": a_hpos, "NORMAL": a_hnrm}, "indices": a_hidx, "material": 2},
            ]},
        ],
        "materials": [{"name": "Face_00_SKIN"}, {"name": "Hair_00_HAIR"}, {"name": "HairBack_00_HAIR"}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
        "extensionsUsed": ["VRMC_vrm"],
        "extensions": {
            "VRMC_vrm": {
                "specVersion": "1.0",
                "meta": {"name": "HairTest", "authors": ["Tester"]},
                "humanoid": {"humanBones": {"head": {"node": 0}}},
            }
        },
    }
    raw_json = json.dumps(doc).encode("utf-8")
    raw_json += b" " * (-len(raw_json) % 4)
    blob.extend(bytes(-len(blob) % 4))
    chunks = struct.pack("<I4s", len(raw_json), b"JSON") + raw_json + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)
    return path


def test_tuck_vrm_hair_preserves_bangs_and_cheek_locks(tmp_path):
    src = _make_hair_vrm(tmp_path / "src.vrm")
    dry = tuck.tuck_vrm_hair(src, tmp_path / "unused.vrm", dry_run=True)
    assert dry["dry_run"] is True and not (tmp_path / "unused.vrm").exists()
    assert len(dry["meshes"]) == 1  # HairBack skipped
    assert dry["meshes"][0]["tucked_strands"] == 1
    assert dry["meshes"][0]["kept_cheek_strands"] == 1

    dst = tmp_path / "tucked.vrm"
    report = tuck.tuck_vrm_hair(src, dst)
    assert report["validation"]["meshes"] == 2

    from vroid_mcp.garments.glb_reader import read_glb
    before = read_glb(src).read_accessor(2)
    after = read_glb(dst).read_accessor(2)
    # Bangs untouched
    assert np.allclose(after[0:3], before[0:3], atol=1e-6)
    # Cheek lock stays in front of ear
    assert np.all(after[3:6, 2] >= 0.04 - 1e-6)
    # Ear-occluding strand crown stays pinned, ear & lower verts tuck backward
    assert abs(after[6, 2] - before[6, 2]) < 1e-4
    assert after[7, 2] <= report["zone"]["ear_back_z"] + 1e-4

    with pytest.raises(FileExistsError):
        tuck.tuck_vrm_hair(src, dst)


def test_match_body_neck_to_face_converges_and_preserves_alpha(tmp_path):
    face = np.zeros((32, 32, 4), dtype=np.float32)
    face[:, :, :3] = [240.0, 210.0, 195.0]
    face[:, :, 3] = 255.0

    body = np.zeros((64, 32, 4), dtype=np.float32)
    body[:, :, :3] = [200.0, 180.0, 170.0]
    body[:, :, 3] = 255.0
    body[0:2, 0:2, 3] = 0.0  # transparent corner untouched

    out_png = tmp_path / "matched.png"
    res = seam.match_body_neck_to_face(face, body, out_png)
    assert res["seam_delta_after"] < 1.5
    out_arr = seam._load_rgba(out_png)
    assert out_arr[0, 0, 3] == 0.0
    assert np.allclose(out_arr[0, 0, :3], body[0, 0, :3])
    # Lower body outside blend range stays unchanged.
    assert np.allclose(out_arr[-1, -1, :3], body[-1, -1, :3], atol=1.0)
    with pytest.raises(FileExistsError):
        seam.match_body_neck_to_face(face, body, out_png)
