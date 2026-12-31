"""Sew and drape arbitrary paper panels in Blender, then project their solved UVs.

Run in a background Blender process with --python-exit-code 1. The JSON contract
and example command are in docs/garments.md. Inputs use a glTF Y-up rest frame.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vroid_mcp.garments.cloth_drape import _points, _triangles, barycentric_project_uv_to_3d


def _to_blender(points):
    return points[:, [0, 2, 1]] * [1, -1, 1]


def _from_blender(points):
    return points[:, [0, 2, 1]] * [1, 1, -1]


def _panel_faces(faces, count):
    for face in faces:
        if (len(face) not in (3, 4) or len(set(face)) != len(face) or
                any(type(vertex) is not int or not 0 <= vertex < count for vertex in face)):
            raise ValueError("Panel faces must be triangles or quads with distinct valid indices")
    if not faces:
        raise ValueError("Every panel needs faces")
    return faces


def _simulate(scene, points, faces, edges, pins, collider, frames, settings):
    mesh = bpy.data.meshes.new("Paper panels")
    cloth = bpy.data.objects.new("Pattern drape", mesh)
    obstacles = []
    try:
        mesh.from_pydata(_to_blender(points).tolist(), edges, faces)
        mesh.update()
        if mesh.validate():
            raise ValueError("Blender found invalid or duplicated panel topology")
        scene.collection.objects.link(cloth)

        if collider is not None:
            body = _points(collider["positions"], "collider.positions")
            triangles = _triangles(collider["faces"], len(body))
            body_mesh = bpy.data.meshes.new("Drape obstacle")
            obstacle = bpy.data.objects.new("Drape obstacle", body_mesh)
            obstacles.append((obstacle, body_mesh))
            body_mesh.from_pydata(_to_blender(body).tolist(), [], triangles.tolist())
            body_mesh.update()
            scene.collection.objects.link(obstacle)
            obstacle.modifiers.new("Collision", "COLLISION")

        pin_group = cloth.vertex_groups.new(name="Pins")
        for index in np.flatnonzero(pins):
            pin_group.add([int(index)], float(pins[index]), "REPLACE")
        modifier = cloth.modifiers.new("Sew and drape", "CLOTH")
        modifier.settings.vertex_group_mass = pin_group.name
        modifier.settings.use_sewing_springs = bool(edges)
        modifier.settings.sewing_force_max = settings.get("sewing_force_max", 6.0)
        modifier.settings.quality = settings.get("quality", 7)
        modifier.settings.mass = settings.get("mass", 0.28)
        modifier.settings.bending_stiffness = settings.get("bending_stiffness", 0.55)
        collision = modifier.collision_settings
        collision.use_collision = collider is not None
        collision.use_self_collision = bool(settings.get("self_collision", False))
        if collider is not None or collision.use_self_collision:
            distance = float(settings["collision_distance"])
            if not np.isfinite(distance) or distance < 0.001:
                raise ValueError("collision_distance must be at least Blender's 0.001 m minimum")
            collision.distance_min = distance
            collision.self_distance_min = distance
            if obstacles:
                obstacles[0][0].collision.thickness_outer = distance

        scene.frame_end = frames
        modifier.point_cache.frame_end = frames
        with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
            for frame in range(1, frames + 1):
                scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            evaluated = cloth.evaluated_get(graph)
            evaluated_mesh = evaluated.to_mesh()
            try:
                if len(evaluated_mesh.vertices) != len(points):
                    raise RuntimeError("Cloth simulation changed the panel vertex count")
                coordinates = np.empty(len(points) * 3, dtype=np.float32)
                evaluated_mesh.vertices.foreach_get("co", coordinates)
            finally:
                evaluated.to_mesh_clear()
        result = _from_blender(coordinates.reshape(-1, 3))
        if not np.isfinite(result).all():
            raise RuntimeError("Cloth simulation produced non-finite coordinates")
        return result
    finally:
        bpy.data.objects.remove(cloth, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        for obstacle, body_mesh in obstacles:
            bpy.data.objects.remove(obstacle, do_unlink=True)
            bpy.data.meshes.remove(body_mesh)


def _close_seams(points, edges, pinned):
    neighbors = {}
    for a, b in edges:
        neighbors.setdefault(a, []).append(b)
        neighbors.setdefault(b, []).append(a)
    remaining = set(neighbors)
    for start in neighbors:
        if start not in remaining:
            continue
        component = [start]
        remaining.remove(start)
        for vertex in component:
            for other in neighbors[vertex]:
                if other in remaining:
                    remaining.remove(other)
                    component.append(other)
        anchors = points[component][pinned[component]]
        if len(anchors) and not np.array_equal(anchors, np.broadcast_to(anchors[0], anchors.shape)):
            raise ValueError("Cannot close a seam between distinct fully pinned positions")
        points[component] = anchors[0] if len(anchors) else points[component].mean(axis=0)


def run_blender_pattern_sew_drape(panels, seams, *, collider=None, frames=30, settings=None, close_seams=False):
    """Return high-density and optional low-density solved positions per input panel."""
    if not panels or type(frames) is not int or frames < 2:
        raise ValueError("Supply at least one panel and at least two simulation frames")
    positions, pins, faces = [], [], []
    offsets = {}
    panel_data = {}
    offset = 0
    for panel in panels:
        name = panel["name"]
        if not isinstance(name, str) or not name.strip() or name in offsets:
            raise ValueError("Panel names must be distinct non-empty strings")
        points = _points(panel["positions"], f"{name}.positions")
        uv = _points(panel["uv"], f"{name}.uv", 2)
        weight = np.asarray(panel.get("pins", np.zeros(len(points))), dtype=float)
        if (len(uv) != len(points) or weight.shape != (len(points),) or
                not np.isfinite(weight).all() or np.any((weight < 0) | (weight > 1))):
            raise ValueError(f"Panel {name!r} requires one UV and pin weight per vertex")
        panel_faces = _panel_faces(panel["faces"], len(points))
        triangles = [[face[0], face[j], face[j + 1]] for face in panel_faces for j in range(1, len(face) - 1)]
        offsets[name] = offset, len(points)
        panel_data[name] = (uv, triangles, panel.get("low_uv"))
        positions.append(points)
        pins.append(weight)
        faces.extend([[offset + vertex for vertex in face] for face in panel_faces])
        offset += len(points)

    def endpoint(pair):
        name, vertex = pair
        if name not in offsets or type(vertex) is not int or not 0 <= vertex < offsets[name][1]:
            raise ValueError(f"Unknown seam endpoint {pair!r}")
        return offsets[name][0] + vertex

    face_edges = {tuple(sorted((face[index - 1], vertex))) for face in faces for index, vertex in enumerate(face)}
    seam_edges = set()
    for a, b in seams:
        edge = tuple(sorted((endpoint(a), endpoint(b))))
        if edge[0] == edge[1] or edge in face_edges or edge in seam_edges:
            raise ValueError(f"Seam must be a distinct loose edge: {a!r}, {b!r}")
        seam_edges.add(edge)
    edges = sorted(seam_edges)

    scene = bpy.data.scenes.new("Pattern drape")
    pin_weights = np.concatenate(pins)
    try:
        solved = _simulate(scene, np.concatenate(positions), faces, edges, pin_weights,
                           collider, frames, settings or {})
    finally:
        bpy.data.scenes.remove(scene)
    max_gap = 0.0
    if edges:
        a, b = np.asarray(edges).T
        max_gap = float(np.linalg.norm(solved[a] - solved[b], axis=1).max())
        if close_seams:
            _close_seams(solved, edges, pin_weights == 1.0)
    result = {}
    for name, (uv, triangles, low_uv) in panel_data.items():
        start, count = offsets[name]
        points = solved[start:start + count]
        result[name] = {"positions": points.tolist(), "uv": uv.tolist(), "faces": triangles}
        if low_uv is not None:
            projected = barycentric_project_uv_to_3d(low_uv, uv, triangles, points)
            result[name]["low_positions"] = projected.tolist()
    return {"panels": result, "frames": frames, "seam_count": len(edges),
            "simulated_max_seam_gap": max_gap, "max_seam_gap": 0.0 if close_seams else max_gap}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if args.output.exists():
        raise FileExistsError(args.output)
    job = json.loads(args.job.read_text(encoding="utf-8"))
    result = run_blender_pattern_sew_drape(**job)
    payload = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    with args.output.open("x", encoding="utf-8") as output:
        output.write(payload)


if __name__ == "__main__":
    main()
