# SPDX-License-Identifier: GPL-3.0-or-later
"""One-sided, quasi-static support for descending, open sheet guides in world mm."""
from math import ceil, isfinite
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .tressform.deform_surface import smooth


class Supports:
    """Freeze evaluated surfaces at the current frame. Back is +Y, front is -Y."""

    def __init__(self, context, objects):
        self.objects = list(dict.fromkeys(objects))
        graph = context.evaluated_depsgraph_get()
        self.trees = []
        self.mm = context.scene.unit_settings.scale_length * 1000
        for obj in self.objects:
            if obj.type != 'MESH':
                raise ValueError('Support must be a mesh')
            evaluated = obj.evaluated_get(graph)
            mesh = evaluated.to_mesh()
            try:
                mesh.calc_loop_triangles()
                verts = [(evaluated.matrix_world @ v.co) * self.mm for v in mesh.vertices]
                if not mesh.loop_triangles or not all(isfinite(x) for v in verts for x in v):
                    raise ValueError('Empty or invalid support: ' + obj.name)
                y = [v.y for v in verts]
                tree = BVHTree.FromPolygons(verts, [t.vertices[:] for t in mesh.loop_triangles],
                                            all_triangles=True)
                self.trees.append((obj.name, tree, min(y) - 1, max(y) + 1))
            finally:
                evaluated.to_mesh_clear()

    def contact(self, p, sign, gap):
        best = 0.
        source = None
        for name, tree, low, high in self.trees:
            start = Vector((p.x, high if sign > 0 else low, p.z))
            hit, _, _, _ = tree.ray_cast(start, (0, -sign, 0), high - low)
            if hit is not None:
                needed = gap + sign * (hit.y - p.y)
                if needed > best:
                    # Do not leap across an unrelated mesh on the far side of free air.
                    start.y = low if sign > 0 else high
                    inner, _, _, _ = tree.ray_cast(start, (0, sign, 0), high-low)
                    if inner is not None and sign * (inner.y-p.y) > gap:
                        continue
                    best = needed
                    source = (name, list(hit))
        return best, source


def drape(rows, support, sign, gap, blend, seam=None):
    """Move complete rows, never a single ridge. The tail inherits the bearing offset.

    Sample across the width and between stations to catch shallow shoulder ledges.
    Each positive clearance deficit contributes a C2 ramp upstream. Its plateau
    continues downstream, so release does not snap the hair back into the neck.
    No fixed shoulder height, resting angle or depth is built into the guide.
    """
    centers = [sum(row, Vector((0,0,0))) / len(row) for row in rows]
    along = [0.]
    for a, b in zip(centers, centers[1:]):
        along.append(along[-1] + (a-b).length)
    shifts = [0.] * len(rows)
    contacts = []
    if support.trees:
        for i, (a, b) in enumerate(zip(rows, rows[1:])):
            steps = max(1, ceil(max((u-v).length for u, v in zip(a, b))/4))
            for j in range(steps + int(i == len(rows)-2)):
                t = j / steps
                row = [u.lerp(v, t) for u, v in zip(a, b)]
                samples = row + [u.lerp(v, .5) for k,(u,v) in enumerate(zip(row,row[1:])) if k!=seam]
                need, cause = max((support.contact(p, sign, gap) for p in samples),
                                  key=lambda x: x[0])
                if need <= 0:
                    continue
                if i == 0 and j == 0:
                    raise ValueError('Root inside support or clearance. Move the guide root outward.')
                if need > 220:
                    raise ValueError('Support correction exceeds 220 mm. Check units and front/back.')
                # Start the plateau one station early to clear interpolated ledges.
                at = along[max(1, i)]
                span = min(at, max(blend, 2*need))
                for k, d in enumerate(along):
                    shifts[k] = max(shifts[k], need*smooth(1-(at-d)/span))
                contacts.append(dict(row=i, mesh=cause[0], surface_mm=cause[1],
                                     demand_mm=need))
    for row, amount in zip(rows, shifts):
        for p in row:
            p.y += sign * amount
    return dict(displacement_mm=shifts, max_mm=max(shifts),
                first=contacts[0] if contacts else None,
                bearing=max(contacts, key=lambda c: c['demand_mm'], default=None))
