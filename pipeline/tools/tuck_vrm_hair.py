"""Connected-component ear-tuck deformation for VRM 1.0 hair meshes.

Pure Python + NumPy post-processor that infers the ear zone from the avatar's
own head/face geometry (or explicit ratios) and moves ear-occluding hair strands
behind the ears as whole connected components, keeping the crown, bangs and
cheek-framing side locks intact. Preserves spring bones and GLB alignment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
from typing import Any
import uuid

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vroid_mcp.garments.glb_reader import GlbData, read_glb  # noqa: E402
from vroid_mcp.vrm_export import validate_vrm  # noqa: E402


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    denom = (edge1 - edge0) if abs(edge1 - edge0) > 1e-9 else 1e-9
    t = np.clip((x - edge0) / denom, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _node_world_positions(glb: GlbData) -> dict[int, np.ndarray]:
    nodes = glb.gltf.get("nodes", [])
    parent: dict[int, int] = {}
    for p_idx, node in enumerate(nodes):
        for c_idx in node.get("children", []):
            parent[int(c_idx)] = p_idx

    def local_mat(node: dict[str, Any]) -> np.ndarray:
        if "matrix" in node:
            return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
        mat = np.eye(4, dtype=np.float64)
        sx, sy, sz = (float(v) for v in node.get("scale", (1.0, 1.0, 1.0)))
        qx, qy, qz, qw = (float(v) for v in node.get("rotation", (0.0, 0.0, 0.0, 1.0)))
        xx, yy, zz = qx * qx, qy * qy, qz * qz
        xy, xz, yz = qx * qy, qx * qz, qy * qz
        wx, wy, wz = qw * qx, qw * qy, qw * qz
        rot = np.array([
            [1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy)],
            [2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx)],
            [2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy)],
        ], dtype=np.float64)
        mat[:3, :3] = rot * np.array([sx, sy, sz], dtype=np.float64)
        mat[:3, 3] = np.asarray(node.get("translation", (0.0, 0.0, 0.0)), dtype=np.float64)
        return mat

    cache: dict[int, np.ndarray] = {}

    def world_mat(idx: int) -> np.ndarray:
        if idx in cache:
            return cache[idx]
        mat = local_mat(nodes[idx])
        if idx in parent:
            mat = world_mat(parent[idx]) @ mat
        cache[idx] = mat
        return mat

    return {i: world_mat(i)[:3, 3] for i in range(len(nodes))}


def infer_ear_zone(
    glb: GlbData,
    *,
    ear_y_range: tuple[float, float] | None = None,
    ear_x_min: float | None = None,
    ear_back_z: float | None = None,
    cheek_front_z: float | None = None,
) -> dict[str, float]:
    """Infer ear tuck coordinates from Head bone and optional Face_00_SKIN mesh."""
    vrm = glb.gltf.get("extensions", {}).get("VRMC_vrm", {})
    human = vrm.get("humanoid", {}).get("humanBones", {})
    if "head" not in human:
        raise ValueError("Template VRM missing humanoid head bone")
    head_idx = int(human["head"]["node"])
    world_pos = _node_world_positions(glb)
    head_pos = world_pos[head_idx]
    center_x = float(head_pos[0])

    # Estimate head scale from face vertices when present, else neck->head distance.
    face_pts = []
    materials = glb.gltf.get("materials", [])
    for mesh in glb.gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            m_idx = prim.get("material")
            m_name = str(materials[int(m_idx)].get("name", "")) if isinstance(m_idx, int) and 0 <= m_idx < len(materials) else ""
            if "face" in m_name.lower() and "skin" in m_name.lower():
                pos_idx = prim.get("attributes", {}).get("POSITION")
                if isinstance(pos_idx, int):
                    face_pts.append(glb.read_accessor(pos_idx).astype(np.float64))

    if face_pts:
        all_face = np.concatenate(face_pts, axis=0)
        head_width = max(float(np.ptp(all_face[:, 0])), 0.08)
        face_y_min = float(all_face[:, 1].min())
        face_y_max = float(all_face[:, 1].max())
        face_h = max(face_y_max - face_y_min, 0.08)
        default_y_lo = face_y_min + 0.28 * face_h
        default_y_hi = face_y_min + 0.68 * face_h
        default_x_min = 0.29 * head_width
        mid_z = 0.5 * (float(all_face[:, 2].min()) + float(all_face[:, 2].max()))
        default_back_z = mid_z - 0.30 * head_width
        default_cheek_z = mid_z + 0.12 * head_width
    else:
        neck_dist = float(np.linalg.norm(head_pos - world_pos[int(human["neck"]["node"])])) if "neck" in human else 0.12
        head_width = max(neck_dist * 1.9, 0.08)
        default_y_lo = float(head_pos[1]) - 0.05 * head_width
        default_y_hi = float(head_pos[1]) + 0.42 * head_width
        default_x_min = 0.30 * head_width
        default_back_z = float(head_pos[2]) - 0.25 * head_width
        default_cheek_z = float(head_pos[2]) + 0.12 * head_width

    y_lo, y_hi = ear_y_range if ear_y_range is not None else (default_y_lo, default_y_hi)
    if y_hi <= y_lo:
        raise ValueError("ear_y_range must satisfy max > min")
    return {
        "center_x": center_x,
        "head_width": head_width,
        "ear_y_min": float(y_lo),
        "ear_y_max": float(y_hi),
        "ear_x_min": float(ear_x_min if ear_x_min is not None else default_x_min),
        "ear_back_z": float(ear_back_z if ear_back_z is not None else default_back_z),
        "cheek_front_z": float(cheek_front_z if cheek_front_z is not None else default_cheek_z),
    }


def _accessor_slice(doc: dict[str, Any], bin_offset: int, acc_idx: int) -> tuple[np.dtype, int, int, int]:
    acc = doc["accessors"][acc_idx]
    if "sparse" in acc or "bufferView" not in acc:
        raise ValueError(f"Unsupported sparse or bufferless accessor[{acc_idx}]")
    bv = doc["bufferViews"][acc["bufferView"]]
    ct_map = {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    nc_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    if acc["componentType"] not in ct_map or acc["type"] not in nc_map:
        raise ValueError(f"Unsupported accessor format: {acc['componentType']}, {acc['type']}")
    dt = np.dtype(ct_map[acc["componentType"]])
    nc = nc_map[acc["type"]]
    stride = int(bv.get("byteStride", dt.itemsize * nc))
    if stride != dt.itemsize * nc:
        raise ValueError("Interleaved hair vertex buffers are unsupported")
    offset = bin_offset + int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    nbytes = int(acc["count"]) * nc * dt.itemsize
    return dt, nc, offset, nbytes


def _connected_components(pos: np.ndarray, tris: np.ndarray, weld_tol: float) -> tuple[np.ndarray, np.ndarray, int]:
    quantized = np.round(pos / weld_tol).astype(np.int64)
    _, inv = np.unique(quantized, axis=0, return_inverse=True)
    n_u = int(inv.max()) + 1
    parent = np.arange(n_u, dtype=np.int32)

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = int(parent[a])
        return int(a)

    for a, b, c in inv[tris].tolist():
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
        ra, rc = find(a), find(c)
        if ra != rc:
            parent[rc] = ra

    roots = np.array([find(i) for i in range(n_u)], dtype=np.int32)
    return roots[inv], inv, n_u


def _chunk(tag: bytes, payload: bytes, pad_byte: bytes) -> bytes:
    pad = (-len(payload)) % 4
    if pad:
        payload = payload + pad_byte * pad
    return struct.pack("<I4s", len(payload), tag) + payload


def tuck_vrm_hair(
    src_vrm: str | Path,
    dst_vrm: str | Path,
    *,
    side: str = "both",
    ear_y_range: tuple[float, float] | None = None,
    ear_x_min: float | None = None,
    ear_back_z: float | None = None,
    cheek_front_z: float | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Tuck ear-occluding hair strands behind the ears while preserving cheek locks."""
    if side not in ("both", "left", "right"):
        raise ValueError("side must be 'both', 'left', or 'right'")
    src = Path(src_vrm)
    dst = Path(dst_vrm)
    if not dry_run:
        if dst.suffix.lower() != ".vrm":
            raise ValueError("Expected a .vrm output path")
        if dst.exists():
            raise FileExistsError(f"Refusing to overwrite existing VRM: {dst}")

    glb = read_glb(src)
    raw = bytearray(src.read_bytes())
    json_len = struct.unpack_from("<I", raw, 12)[0]
    bin_off = 28 + json_len
    doc = glb.gltf
    zone = infer_ear_zone(
        glb,
        ear_y_range=ear_y_range,
        ear_x_min=ear_x_min,
        ear_back_z=ear_back_z,
        cheek_front_z=cheek_front_z,
    )
    cx = zone["center_x"]
    hw = zone["head_width"]
    y_lo, y_hi = zone["ear_y_min"], zone["ear_y_max"]
    x_min = zone["ear_x_min"]
    z_back = zone["ear_back_z"]
    z_cheek = zone["cheek_front_z"]
    weld_tol = max(hw * 5e-4, 1e-4)

    materials = doc.get("materials", [])
    total_moved = 0
    mesh_reports = []
    for mesh in doc.get("meshes", []):
        m_name = str(mesh.get("name", ""))
        for p_idx, prim in enumerate(mesh.get("primitives", [])):
            mat_idx = prim.get("material")
            mat_name = str(materials[int(mat_idx)].get("name", "")) if isinstance(mat_idx, int) and 0 <= mat_idx < len(materials) else ""
            if "hair" not in m_name.lower() and "hair" not in mat_name.lower():
                continue
            # HairBack is the scalp base shell attached to Body, not movable ear-occluding strands.
            if "hairback" in mat_name.lower() or "hairback" in m_name.lower():
                continue
            if prim.get("mode", 4) != 4 or "indices" not in prim or "POSITION" not in prim.get("attributes", {}):
                continue

            pos_idx = int(prim["attributes"]["POSITION"])
            nrm_idx = prim["attributes"].get("NORMAL")
            idx_idx = int(prim["indices"])
            pos_dt, pos_nc, pos_off, pos_nb = _accessor_slice(doc, bin_off, pos_idx)
            idx_dt, _, idx_off, idx_nb = _accessor_slice(doc, bin_off, idx_idx)
            if pos_nc != 3:
                raise ValueError("Hair POSITION accessor must be VEC3")
            pos = np.frombuffer(raw, dtype=pos_dt, count=pos_nb // pos_dt.itemsize, offset=pos_off).reshape(-1, 3).copy()
            tris = np.frombuffer(raw, dtype=idx_dt, count=idx_nb // idx_dt.itemsize, offset=idx_off).reshape(-1, 3).astype(np.int64)
            if not len(pos) or not len(tris):
                continue

            vert_comp, inv, n_u = _connected_components(pos.astype(np.float64), tris, weld_tol)
            new_pos = pos.copy()
            tucked_strands = 0
            kept_cheek = 0
            moved_verts = 0

            for cid in np.unique(vert_comp):
                vm = vert_comp == cid
                cp = pos[vm]
                ear_band = cp[(cp[:, 1] >= y_lo) & (cp[:, 1] <= y_hi)]
                if len(ear_band) == 0:
                    continue
                dx = ear_band[:, 0] - cx
                if side == "left" and not np.any(dx > x_min):
                    continue
                if side == "right" and not np.any(dx < -x_min):
                    continue
                if side == "both" and float(np.abs(dx).max()) < x_min:
                    continue

                mean_z = float(ear_band[:, 2].mean())
                min_z = float(ear_band[:, 2].min())
                max_z = float(ear_band[:, 2].max())
                fade_hi = y_hi + 0.14 * hw
                fade_lo = y_hi - 0.05 * hw

                if mean_z > z_cheek:
                    kept_cheek += 1
                    front_floor = z_cheek - 0.06 * hw
                    if min_z < front_floor:
                        wy = _smoothstep(fade_hi, fade_lo, cp[:, 1])
                        cp2 = cp.copy()
                        cp2[:, 2] += wy * (front_floor - min_z)
                        new_pos[vm] = cp2
                        moved_verts += int(vm.sum())
                    continue

                if max_z > z_back:
                    tucked_strands += 1
                    cp2 = cp.copy()
                    wy = _smoothstep(fade_hi, fade_lo, cp2[:, 1])
                    radial_t = _smoothstep(x_min, x_min + 0.18 * hw, np.abs(cp2[:, 0] - cx))
                    target_z = z_back - 0.025 * hw * radial_t
                    need_z = np.minimum(0.0, target_z - cp2[:, 2])
                    cp2[:, 2] += wy * need_z
                    new_pos[vm] = cp2
                    moved_verts += int(vm.sum())

            total_moved += moved_verts
            mesh_reports.append({
                "mesh": m_name,
                "primitive": p_idx,
                "material": mat_name,
                "strands": int(len(np.unique(vert_comp))),
                "tucked_strands": tucked_strands,
                "kept_cheek_strands": kept_cheek,
                "moved_vertices": moved_verts,
            })

            if not dry_run and moved_verts > 0:
                raw[pos_off:pos_off + pos_nb] = new_pos.astype("<f4").tobytes()
                doc["accessors"][pos_idx]["min"] = new_pos.min(axis=0).tolist()
                doc["accessors"][pos_idx]["max"] = new_pos.max(axis=0).tolist()
                if isinstance(nrm_idx, int):
                    nrm_dt, nrm_nc, nrm_off, nrm_nb = _accessor_slice(doc, bin_off, nrm_idx)
                    if nrm_nc == 3 and nrm_dt == np.dtype("<f4"):
                        p64 = new_pos.astype(np.float64)
                        acc = np.zeros((n_u, 3), dtype=np.float64)
                        fn = np.cross(p64[tris[:, 1]] - p64[tris[:, 0]], p64[tris[:, 2]] - p64[tris[:, 0]])
                        for k in range(3):
                            np.add.at(acc, inv[tris[:, k]], fn)
                        lengths = np.linalg.norm(acc, axis=1, keepdims=True)
                        valid = lengths[:, 0] > 1e-12
                        acc[valid] /= lengths[valid]
                        acc[~valid] = np.array([0.0, 1.0, 0.0], dtype=np.float64)
                        raw[nrm_off:nrm_off + nrm_nb] = acc[inv].astype("<f4").tobytes()

    result: dict[str, Any] = {
        "source": str(src),
        "output": None if dry_run else str(dst),
        "dry_run": bool(dry_run),
        "side": side,
        "zone": zone,
        "moved_vertices": total_moved,
        "meshes": mesh_reports,
    }
    if dry_run:
        return result

    json_bytes = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = _chunk(b"JSON", json_bytes, b" ") + _chunk(b"BIN\x00", bytes(raw[bin_off:]), b"\x00")
    payload = struct.pack("<4sII", b"glTF", 2, len(body) + 12) + body
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f"{dst.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(payload)
        if dst.exists():
            raise FileExistsError(f"Refusing to overwrite existing VRM: {dst}")
        os.rename(tmp, dst)
    finally:
        if tmp.exists():
            tmp.unlink()
    result["sha256"] = hashlib.sha256(payload).hexdigest()
    result["validation"] = validate_vrm(dst, vrm_version=1)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", type=Path, required=True, help="Input VRM 1.0 file")
    parser.add_argument("--out", type=Path, required=True, help="New output VRM 1.0 file")
    parser.add_argument("--side", choices=("both", "left", "right"), default="both")
    parser.add_argument("--ear-y-range", type=float, nargs=2, metavar=("Y_MIN", "Y_MAX"))
    parser.add_argument("--ear-x-min", type=float)
    parser.add_argument("--ear-back-z", type=float)
    parser.add_argument("--cheek-front-z", type=float)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", type=Path, help="Optional new JSON report path")
    args = parser.parse_args(argv)
    if args.json and args.json.exists():
        parser.error("Report path already exists")
    report = tuck_vrm_hair(
        args.src,
        args.out,
        side=args.side,
        ear_y_range=tuple(args.ear_y_range) if args.ear_y_range else None,
        ear_x_min=args.ear_x_min,
        ear_back_z=args.ear_back_z,
        cheek_front_z=args.cheek_front_z,
        dry_run=args.dry_run,
    )
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json:
        with args.json.open("x", encoding="utf8") as stream:
            stream.write(encoded + "\n")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
