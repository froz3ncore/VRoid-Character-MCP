"""Normalize selected VRM 1.0 hair springs while preserving other avatar resources."""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from functools import cache
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vroid_mcp.garments.analyzer import _node_local_matrix
from vroid_mcp.garments.glb_reader import read_glb
from vroid_mcp.garments.vrm_packer import _write_vrm
from vroid_mcp.garments.weight_inpaint import _skin_data


def _ease(value):
    t = np.clip(value, 0, 1)
    return t**3 * (10 - 15 * t + 6 * t**2)


def _segment_plan(points, max_segment, max_joints):
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    if len(points) < 2 or np.any(lengths <= 1e-9) or len(points) > max_joints:
        raise ValueError("Each chain needs 2..max_joints distinct consecutive rest points")
    counts = np.ones(len(lengths), dtype=int)
    remaining = max_joints - len(points)
    while remaining:
        index = int(np.argmax(lengths / counts))
        if lengths[index] / counts[index] <= max_segment:
            break
        counts[index] += 1
        remaining -= 1
    return counts


def subdivide_hair_chain_points(points, max_segment, max_joints=6):
    """Distribute the subdivision budget by longest current segment."""
    points = np.asarray(points, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or
            not np.isfinite(max_segment) or max_segment <= 0 or not 2 <= max_joints <= 32):
        raise ValueError("Expected finite chain points, positive segment length, and 2..32 joints")
    counts = _segment_plan(points, max_segment, max_joints)
    return np.concatenate([
        points[index] + (points[index + 1] - points[index]) * (np.arange(count) / count)[:, None]
        for index, count in enumerate(counts)
    ] + [points[-1:]])


def _projection(points, chain):
    start, edge = chain[:-1], np.diff(chain, axis=0)
    relative = points[:, None, :] - start
    fraction = np.clip(np.einsum("nsi,si->ns", relative, edge) / np.einsum("si,si->s", edge, edge), 0, 1)
    squared = np.sum((relative - fraction[:, :, None] * edge)**2, axis=2)
    slot = squared.argmin(axis=1)
    rows = np.arange(len(points))
    return slot, fraction[rows, slot], np.sqrt(squared[rows, slot])


def _world_matrices(nodes):
    parents = {}
    for parent, node in enumerate(nodes):
        for child in node.get("children", []):
            if child in parents:
                raise ValueError("Template node has more than one parent")
            parents[child] = parent
    visiting = set()

    @cache
    def world(index):
        if index in visiting:
            raise ValueError("Cycle in node hierarchy")
        visiting.add(index)
        local = _node_local_matrix(nodes[index])
        matrix = world(parents[index]) @ local if index in parents else local
        visiting.remove(index)
        return matrix

    return [world(index) for index in range(len(nodes))]


def _collar_profile(chest, neck, head):
    neck_length = float(np.linalg.norm(head - neck))
    if neck_length <= 1e-8 or not chest[1] < neck[1] < head[1]:
        raise ValueError("Expected upright UpperChest, Neck and Head rest landmarks")
    center = (neck + chest) / 2
    radii = [0.80 * neck_length, 0.70 * neck_length]
    return neck_length, center, np.asarray(radii)


def compute_collar_clear_deltas(points, chest, neck, head):
    """Apply a shared angular and vertical offset so stacked hair keeps its radial thickness."""
    length, center, radii = _collar_profile(chest, neck, head)
    relative = points - center
    horizontal = relative[:, [0, 2]]
    radius = np.linalg.norm(horizontal, axis=1)
    direction = np.divide(horizontal, radius[:, None], out=np.zeros_like(horizontal), where=radius[:, None] > 1e-12)
    target_radius = 1 / np.sqrt(np.maximum(np.sum((direction / radii)**2, axis=1), 1e-12))
    # One angular field per height retains the difference between layered radii.
    # Taper toward the front (bangs), above the neck, and below the shoulders.
    mask = _ease((0.28 - direction[:, 1]) / 0.9)
    mask *= _ease((points[:, 1] - (chest[1] - 0.32 * length)) / (0.8 * length))
    mask *= _ease(((neck[1] + 0.08 * length) - points[:, 1]) / (0.55 * length))
    delta = np.zeros_like(points)
    delta[:, [0, 2]] = direction * (0.30 * target_radius * mask)[:, None]
    return delta


def _selected_chains(doc, names, indices):
    springs = doc["extensions"]["VRMC_springBone"]["springs"]
    if set(names) - {spring.get("name") for spring in springs}:
        raise ValueError("Unknown spring name")
    if any(type(index) is not int or not 0 <= index < len(springs) for index in indices):
        raise ValueError("Spring index out of range")
    selected = [spring for index, spring in enumerate(springs) if index in indices or spring.get("name") in names]
    if not selected:
        raise ValueError("Select one or more hair springs by name or index")
    chains = [[joint["node"] for joint in spring["joints"]] for spring in selected]
    flat = [node for chain in chains for node in chain]
    other = {joint["node"] for spring in springs if spring not in selected for joint in spring["joints"]}
    if len(set(flat)) != len(flat) or set(flat) & other:
        raise ValueError("Selected spring chains must be disjoint from other chains")
    return selected, chains, set(flat)


def _insert_chain(nodes, spring, chain, counts, existing_names):
    new_chain = []
    for index, (parent, child, count) in enumerate(zip(chain, chain[1:], counts)):
        if child not in nodes[parent].get("children", []):
            raise ValueError("Selected spring chain must use contiguous parent-child nodes")
        new_chain.append(deepcopy(spring["joints"][index]))
        if count == 1:
            continue
        local = _node_local_matrix(nodes[child])
        step = local[:3, 3] / count
        prior = parent
        child_slot = nodes[parent]["children"].index(child)
        for sub in range(1, count):
            name = f"{nodes[child].get('name') or 'Hair'}_sub{sub}"
            if name in existing_names:
                raise ValueError(f"Subdivision bone name already exists: {name}")
            existing_names.add(name)
            mid = len(nodes)
            nodes.append({"name": name, "translation": step.tolist(), "children": [child]})
            if prior == parent:
                nodes[parent]["children"][child_slot] = mid
            else:
                nodes[prior]["children"][0] = mid
            spec = deepcopy(spring["joints"][index])
            spec["node"] = mid
            new_chain.append(spec)
            prior = mid
        if "matrix" in nodes[child]:
            local[:3, 3] = step
            nodes[child]["matrix"] = local.T.ravel().tolist()
        else:
            nodes[child]["translation"] = step.tolist()
    new_chain.append(deepcopy(spring["joints"][-1]))
    spring["joints"] = new_chain

def _reskin(points, joints, weights, chain_data, upper_chest_slot, neck_y, neck_length, shoulder_follow):
    ownership = np.full(joints.max() + 1, -1, dtype=int)
    for index, (old_slots, _, _) in enumerate(chain_data):
        ownership[np.asarray(old_slots)[np.asarray(old_slots) < len(ownership)]] = index
    owner = ownership[joints]
    affected = np.any((owner >= 0) & (weights > 0), axis=1)
    distances = []
    modified_joints = joints.copy()
    modified_weights = weights.astype(np.float32)
    projected_chains = []
    for index, (_, slots, coordinates) in enumerate(chain_data):
        # Preserve influence of overlapping chains instead of assigning on first slot.
        active = np.flatnonzero(np.any((owner == index) & (weights > 0), axis=1))
        slot, fraction, distance = _projection(points[active], coordinates)
        distances.extend(distance)
        projected_chains.append((active, np.column_stack((np.asarray(slots)[slot], np.asarray(slots)[slot + 1])), fraction))
    projected = {int(index): {} for index in np.flatnonzero(affected)}
    for index, (active, slots, fraction) in enumerate(projected_chains):
        weights_for_chain = np.sum(np.where(owner[active] == index, weights[active], 0), axis=1)
        follow = shoulder_follow * _ease((neck_y - points[active, 1]) / neck_length)
        follow *= _ease((0.25 * neck_length - points[active, 2]) / neck_length)
        for vertex, pair, mix, amount, share in zip(active.tolist(), slots, fraction, weights_for_chain, follow):
            row = projected[vertex]
            for slot, weight in zip(pair, ((1 - mix) * amount * (1 - share), mix * amount * (1 - share))):
                row[int(slot)] = row.get(int(slot), 0) + weight
            row[upper_chest_slot] = row.get(upper_chest_slot, 0) + amount * share
    for vertex in np.flatnonzero(affected):
        row = projected[vertex]
        for slot, amount, label in zip(joints[vertex], weights[vertex], owner[vertex]):
            if label == -1 and amount > 0:
                row[int(slot)] = row.get(int(slot), 0) + amount
        best = sorted(((key, weight) for key, weight in row.items() if weight > 1e-10),
                      key=lambda pair: (-pair[1], pair[0]))[:4]
        ids, values = zip(*best)
        modified_joints[vertex] = modified_weights[vertex] = 0
        modified_joints[vertex, :len(ids)] = ids
        modified_weights[vertex, :len(ids)] = np.asarray(values) / sum(values)
    return modified_joints, modified_weights, affected, distances


def normalize_vrm_hair(source, output, *, spring_names=(), spring_indices=(), collar_clear=False,
                       max_joints=6, max_segment_ratio=0.32, shoulder_follow=0.16):
    """Normalize explicitly selected springs across all skinned meshes that use them."""
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    if (not np.isfinite([max_segment_ratio, shoulder_follow]).all() or max_segment_ratio <= 0 or
            not 0 <= shoulder_follow <= 0.4 or not 2 <= max_joints <= 32):
        raise ValueError("Invalid segment, shoulder weight or joint cap")
    glb = read_glb(source)
    doc = deepcopy(glb.gltf)
    nodes = doc["nodes"]
    selected, chains, chain_nodes = _selected_chains(doc, spring_names, spring_indices)
    animation_targets = [channel.get("target", {}) for animation in doc.get("animations", [])
                         for channel in animation.get("channels", [])]
    if any(target.get("node") in chain_nodes and target.get("path") == "translation" for target in animation_targets):
        raise ValueError("Selected chain contains animated joint translations")
    human = doc["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    if chain_nodes.intersection(bone["node"] for bone in human.values()):
        raise ValueError("Select hair chains, excluding humanoid bones")
    human_ids = [human[role]["node"] for role in ("upperChest", "neck", "head")]
    world = _world_matrices(nodes)
    chest, neck, head = [world[node][:3, 3] for node in human_ids]
    neck_length, collar_center, collar_radii = _collar_profile(chest, neck, head)
    buffer = bytearray(glb.binary[:doc["buffers"][0]["byteLength"]])

    def accessor(array, component, kind, target_type=None, bounds=False):
        buffer.extend(bytes(-len(buffer) % 4))
        payload = array.tobytes()
        view = {"buffer": 0, "byteOffset": len(buffer), "byteLength": len(payload)}
        if target_type is not None:
            view["target"] = target_type
        entry = {"bufferView": len(doc["bufferViews"]), "componentType": component, "count": len(array), "type": kind}
        if bounds:
            entry.update(min=array.min(axis=0).tolist(), max=array.max(axis=0).tolist())
        doc["bufferViews"].append(view)
        doc["accessors"].append(entry)
        buffer.extend(payload)
        return len(doc["accessors"]) - 1

    original_node_count = len(nodes)
    existing_names = {node.get("name") for node in nodes}
    old_lengths, new_lengths, chains_data = [], [], []
    for spring, chain in zip(selected, chains):
        points = np.asarray([world[index][:3, 3] for index in chain])
        counts = _segment_plan(points, neck_length * max_segment_ratio, max_joints)
        new_points = subdivide_hair_chain_points(points, neck_length * max_segment_ratio, max_joints)
        _insert_chain(nodes, spring, chain, counts, existing_names)
        old_lengths.extend(np.linalg.norm(np.diff(points, axis=0), axis=1))
        new_lengths.extend(np.linalg.norm(np.diff(new_points, axis=0), axis=1))
        chains_data.append((chain, [joint["node"] for joint in spring["joints"]], new_points))
    world = _world_matrices(nodes)
    original_skins = deepcopy(doc["skins"])
    mesh_counts = Counter(node["mesh"] for node in nodes if "mesh" in node)
    touched, mesh_count, distances, used, normalized_chains = 0, 0, [], set(), set()
    neck_offset = np.array([0, 0, neck[2]])

    for node_index, node in enumerate(nodes[:original_node_count]):
        if "mesh" not in node or "skin" not in node:
            continue
        skin = deepcopy(original_skins[node["skin"]])
        old_nodes = skin["joints"].copy()
        old_slots = {index: slot for slot, index in enumerate(old_nodes)}
        if not chain_nodes.intersection(old_nodes):
            continue
        mesh = doc["meshes"][node["mesh"]]
        primitive_data = []
        weighted_nodes = set()
        for primitive in mesh["primitives"]:
            attrs = primitive["attributes"]
            if "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
                primitive_data.append(None)
                continue
            joints = glb.read_accessor(attrs["JOINTS_0"])
            raw = glb.read_accessor(attrs["WEIGHTS_0"])
            if raw.dtype.kind in "ui":
                if not doc["accessors"][attrs["WEIGHTS_0"]].get("normalized", False):
                    raise ValueError("Integer skin weights must use normalized accessors")
                raw = raw.astype(float) / np.iinfo(raw.dtype).max
            joints, weights = _skin_data(joints, raw, len(joints), len(old_nodes))
            weighted_nodes.update(old_nodes[slot] for slot in np.unique(joints[weights > 0]))
            primitive_data.append((joints, weights))
        active = [(old, new, points) for old, new, points in chains_data if weighted_nodes.intersection(old)]
        if not active:
            continue
        if mesh_counts[node["mesh"]] != 1:
            raise ValueError("A mesh using selected hair bones is instanced by more than one node")
        if any("JOINTS_1" in p["attributes"] or "WEIGHTS_1" in p["attributes"] for p in mesh["primitives"]):
            raise ValueError("A selected mesh uses more than four skin influences")
        if collar_clear:
            if any(target.get("node") == node_index and target.get("path") == "weights" for target in animation_targets):
                raise ValueError("Cannot append collar_clear to an animated morph channel")
            _prepare_morph(mesh, node)

        if "inverseBindMatrices" in skin:
            raw_bind = glb.read_accessor(skin["inverseBindMatrices"])
            if raw_bind.shape != (len(old_nodes), 16) or not np.isfinite(raw_bind).all():
                raise ValueError("Invalid inverse bind matrices")
            bind = raw_bind.reshape(-1, 4, 4).transpose(0, 2, 1)
        else:
            bind = np.repeat(np.eye(4)[None], len(old_nodes), axis=0)
        weighted_hair = sorted(weighted_nodes & chain_nodes)
        frame = world[weighted_hair[0]] @ bind[old_slots[weighted_hair[0]]]
        required = list(dict.fromkeys(index for _, new, _ in active for index in new))
        if shoulder_follow:
            required.append(human_ids[0])
        if any(not np.allclose(world[index] @ bind[old_slots[index]], frame, atol=1e-5)
               for index in required if index in old_slots):
            raise ValueError(f"Inconsistent bind frames on mesh {node.get('name', node_index)!r}")
        inverse_linear = np.linalg.inv(frame[:3, :3])
        slot_by_node = dict(old_slots)
        appended = []
        for index in required:
            if index not in slot_by_node:
                slot_by_node[index] = len(skin["joints"])
                skin["joints"].append(index)
                appended.append(np.linalg.solve(world[index], frame))
        if len(skin["joints"]) > 65536:
            raise ValueError("Hair subdivision exceeds uint16 skin slots")
        if appended:
            skin["inverseBindMatrices"] = accessor(
                np.concatenate([bind, appended]).transpose(0, 2, 1).reshape(-1, 16).astype("<f4"), 5126, "MAT4",
            )
            node["skin"] = len(doc["skins"])
            doc["skins"].append(skin)
        plan = [([old_slots[index] for index in old if index in old_slots], [slot_by_node[index] for index in new],
                 points - neck_offset) for old, new, points in active]
        normalized_chains.update(old[0] for old, _, _ in active)
        mesh_count += 1

        for primitive, original in zip(mesh["primitives"], primitive_data):
            attrs = primitive["attributes"]
            if original is None and not collar_clear:
                continue
            positions = glb.read_accessor(attrs["POSITION"]).astype(float)
            delta = np.zeros_like(positions, dtype="<f4") if collar_clear else None
            if original is not None:
                points = positions @ frame[:3, :3].T + frame[:3, 3]
                fixed_j, fixed_w, edited, offsets = _reskin(
                    points - neck_offset, *original, plan, slot_by_node.get(human_ids[0], 0), neck[1],
                    neck_length, shoulder_follow,
                )
                if edited.any():
                    attrs["JOINTS_0"] = accessor(fixed_j.astype("<u2"), 5123, "VEC4", 34962)
                    attrs["WEIGHTS_0"] = accessor(fixed_w.astype("<f4"), 5126, "VEC4", 34962)
                    touched += int(edited.sum())
                    distances.extend(offsets)
                    used.update(skin["joints"][slot] for slot in np.unique(fixed_j[fixed_w > 1e-8]))
                    if delta is not None:
                        delta[edited] = compute_collar_clear_deltas(points[edited], chest, neck, head) @ inverse_linear.T
            if delta is not None:
                primitive.setdefault("targets", []).append({"POSITION": accessor(delta, 5126, "VEC3", 34962, True)})
    if not touched or len(normalized_chains) != len(chains):
        raise ValueError("At least one selected spring has no weighted mesh vertices")
    doc["buffers"][0]["byteLength"] = len(buffer)
    audit = _write_vrm(doc, buffer, output)
    roots = np.asarray([points[0] for _, _, points in chains_data])
    radial = (roots[:, [0, 2]] - collar_center[[0, 2]]) / collar_radii
    buried = (np.sum(radial**2, axis=1) < 1) & (roots[:, 1] >= chest[1]) & (roots[:, 1] <= neck[1])
    return {"path": str(output), "added_joints": len(nodes) - original_node_count, "reskinned_vertices": touched,
            "reskinned_meshes": mesh_count, "old_max_segment": max(old_lengths), "new_max_segment": max(new_lengths),
            "unused_chain_joints": sum(node not in used for _, chain, _ in chains_data for node in chain),
            "buried_chain_roots": int(buried.sum()), "vertex_distance_p95": float(np.percentile(distances, 95)),
            "validation": audit}

def _prepare_morph(mesh, target_node):
    counts = {len(primitive.get("targets", [])) for primitive in mesh["primitives"]}
    if len(counts) != 1:
        raise ValueError("Source primitives must share the same morph count")
    count = counts.pop()
    extras = mesh.setdefault("extras", {})
    names = extras.setdefault("targetNames", [f"Target {index}" for index in range(count)])
    if len(names) != count or "collar_clear" in names:
        raise ValueError("Invalid existing targetNames or collar_clear already exists")
    names.append("collar_clear")
    if "weights" in target_node:
        if len(target_node["weights"]) != count:
            raise ValueError("Target node morph defaults do not match its mesh")
        target_node["weights"].append(0.0)
    weights = mesh.setdefault("weights", [0.0] * count)
    if len(weights) != count:
        raise ValueError("Mesh morph defaults do not match its primitives")
    weights.append(0.0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--spring", action="append", default=[], dest="spring_names")
    parser.add_argument("--spring-index", action="append", type=int, default=[], dest="spring_indices")
    parser.add_argument("--max-joints", type=int, default=6)
    parser.add_argument("--collar-clear", action="store_true")
    args = parser.parse_args()
    print(json.dumps(normalize_vrm_hair(**vars(args)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
