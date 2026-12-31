"""Bake checked rest-space corrective shape keys from in-order NumPy mesh arrays.

Use regular Python with supplied posed targets, or Blender with --drape-frames.
The NPZ contract is documented in docs/garments.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from vroid_mcp.garments.cloth_drape import preserve_edge_lengths, taubin_smooth
from vroid_mcp.garments.skin_deform import apply_lbs, bake_corrective, skin_matrices
from vroid_mcp.garments.weight_inpaint import inpaint_garment_weights


def _simulate(posed, faces, pins, frames, collider):
    from blender_pattern_drape import run_blender_pattern_sew_drape

    panel = {"name": "garment", "positions": posed.tolist(), "faces": faces.tolist(),
             "uv": np.zeros((len(posed), 2)).tolist(), "pins": pins.astype(float)}
    sample = run_blender_pattern_sew_drape(
        [panel], [], collider=collider, frames=frames,
        settings={"collision_distance": collider["distance"]} if collider else {},
    )
    solved = np.asarray(sample["panels"]["garment"]["positions"], dtype=float)
    smooth = taubin_smooth(solved, faces, pin_mask=pins)
    return preserve_edge_lengths(smooth, posed, faces, pin_mask=pins)


def run_job(source, *, drape_frames=0, max_error_ratio=0.01):
    rest = source["pos_bind"]
    joints, weights = source["joints"], source["weights"]
    scale = float(source["rig_scale"])
    names = source["target_names"]
    bind = np.asarray(source["inverse_bind_matrices"], dtype=float)
    poses = np.asarray(source["pose_world_matrices"], dtype=float)
    if (names.ndim != 1 or names.dtype.kind != "U" or not len(names) or
            len(set(names.tolist())) != len(names) or any(not name.strip() for name in names)):
        raise ValueError("target_names must contain unique non-empty Unicode names")
    if (bind.ndim != 3 or bind.shape[1:] != (4, 4) or
            poses.shape != (len(names), *bind.shape) or not np.isfinite(poses).all()):
        raise ValueError("Pose matrices must have shape (targets, skin slots, 4, 4)")
    if not np.isfinite([scale, max_error_ratio]).all() or min(scale, max_error_ratio) <= 0:
        raise ValueError("Use positive rig_scale and max_error_ratio")
    pins = np.asarray(source.get("preserve_mask", np.zeros(len(rest), dtype=bool)))
    if pins.shape != (len(rest),) or pins.dtype.kind != "b":
        raise ValueError("preserve_mask must be one boolean per vertex")
    if "inpaint_mask" in source:
        repaired = inpaint_garment_weights(
            rest, source["faces"], joints, weights, len(bind), rig_scale=scale,
            inpaint_mask=source["inpaint_mask"], preserve_mask=pins,
        )
        if repaired["unanchored_vertices"]:
            raise ValueError("Corrective weight repair found unanchored garment regions")
        joints, weights = repaired["joints"], repaired["weights"]

    if drape_frames:
        has_collider = "collider_posed_positions" in source
        if has_collider:
            collider_positions = source["collider_posed_positions"]
            if collider_positions.ndim != 3 or len(collider_positions) != len(names):
                raise ValueError("Provide one collider vertex array per pose")
        targets = None
    else:
        targets = source["target_positions"]
        if targets.shape != (len(names), len(rest), 3):
            raise ValueError("target_positions must have shape (targets, vertices, 3)")

    checks, deltas = {}, []
    for index, name in enumerate(names.tolist()):
        matrices = poses[index] @ bind
        if targets is None:
            posed = apply_lbs(rest, *skin_matrices(joints, weights, matrices))
            collider = None
            if has_collider:
                collider = {"positions": collider_positions[index], "faces": source["collider_faces"],
                            "distance": float(source["collision_distance"])}
            target = _simulate(posed, source["faces"], pins, drape_frames, collider)
        else:
            target = targets[index]
        result = bake_corrective(rest, target, joints, weights, matrices, rig_scale=scale, preserve_mask=pins)
        if result["max_error"] > max_error_ratio * scale:
            raise ValueError(f"{name}: forward reconstruction error {result['max_error']:.6g} exceeds limit")
        deltas.append(result.pop("position_delta"))
        checks[name] = result
    return {"joints": joints, "weights": weights, "target_names": names,
            "position_deltas": np.asarray(deltas), "checks": np.asarray(json.dumps(checks))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--drape-frames", type=int, default=0)
    parser.add_argument("--max-error-ratio", type=float, default=0.01)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else None)
    if args.output.exists():
        raise FileExistsError(args.output)
    if args.output.suffix.lower() != ".npz":
        raise ValueError("Output must have a .npz extension")
    with np.load(args.input, allow_pickle=False) as source:
        result = run_job(source, drape_frames=args.drape_frames, max_error_ratio=args.max_error_ratio)
    with args.output.open("xb") as stream:
        np.savez_compressed(stream, **result)
    print(result["checks"])


if __name__ == "__main__":
    main()
