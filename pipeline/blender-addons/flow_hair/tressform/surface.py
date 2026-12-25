# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Optional Blender control mesh primitives. No scene clearing, saving or render changes."""
from math import isfinite, radians
from mathutils import Quaternion, Vector
from mathutils.geometry import area_tri
import bpy


def unit(value):
    v = Vector(value)
    if len(v) != 3 or not all(isfinite(x) for x in v) or v.length == 0:
        raise ValueError('Expected a finite nonzero 3D direction')
    return v.normalized()


def transport(side, tangent, roll=0.0):
    """Project the previous lateral vector onto a new row, then apply incremental roll."""
    t, s = unit(tangent), unit(side)
    projected = s - t * s.dot(t)
    if projected.length < 1e-6:
        raise ValueError('Lateral axis parallel to flow. Supply an explicit row orientation.')
    return Quaternion(t, radians(roll)) @ projected.normalized()


def section(columns, center, tangent, side, spans, bow=0.0, offset=None):
    """Sample one row. spans are positive distances left and right of the flow guide."""
    if not isinstance(columns, int) or columns < 1 or len(spans) != 2:
        raise ValueError('Use a positive column count and two spans.')
    left, right = spans
    if min(left, right) <= 0:
        raise ValueError('Give even the last row a nonzero width.')
    t = unit(tangent)
    b = transport(side, t)
    n = t.cross(b)
    result = []
    for j in range(columns+1):
        u = j/columns
        shift = offset(u) if offset else 0.0
        result.append(Vector(center) + b*((left+right)*u-left) + n*(bow*4*u*(1-u)+shift))
    return result


def row_points(points):
    values = [Vector(p) for p in points]
    if len(values) < 2 or any(len(p) != 3 or not all(map(isfinite,p)) for p in values):
        raise ValueError('A row needs two or more finite 3D positions.')
    if any(a == b for a,b in zip(values, values[1:])):
        raise ValueError('Consecutive vertices coincide. Keep a finite tip row.')
    return values


class Sheet:
    """Extrude borders or partition one border into branches sharing upstream indices."""
    def __init__(self, points):
        self.points = row_points(points)
        self.root = tuple(range(len(self.points)))
        self._active = {self.root}
        self.faces = []

    def _check(self, edge):
        if edge not in self._active:
            raise ValueError('This edge was consumed. Fork an active edge before advancing.')

    def advance(self, edge, points):
        self._check(edge)
        row = row_points(points)
        if len(row) != len(edge):
            raise ValueError('Match the previous edge vertex count, including both endpoints.')
        old = [self.points[k] for k in edge]
        for a,b,c,d in zip(old, row, row[1:], old[1:]):
            if area_tri(a,b,c) == 0 or area_tri(a,c,d) == 0:
                raise ValueError('Collapsed quad. Check section width and row positions.')
        start = len(self.points)
        new = tuple(range(start, start+len(row)))
        self.points.extend(row)
        self.faces.extend((edge[i],new[i],new[i+1],edge[i+1]) for i in range(len(edge)-1))
        self._active.remove(edge)
        self._active.add(new)
        return new

    def fork(self, edge, *cuts):
        self._check(edge)
        if not cuts or any(not isinstance(k, int) for k in cuts):
            raise ValueError('Use one or more internal vertex positions.')
        bounds = (0, *cuts, len(edge)-1)
        if any(a >= b for a,b in zip(bounds,bounds[1:])):
            raise ValueError('Cuts must be ordered, unique and interior to the edge.')
        parts = tuple(edge[a:b+1] for a,b in zip(bounds,bounds[1:]))
        self._active.remove(edge)
        self._active.update(parts)
        return parts

    def build(self, name, collection, levels=1):
        if not self.faces:
            raise ValueError('Add at least one row after the root.')
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.points, [], self.faces)
        mesh.update()
        if mesh.validate():
            bpy.data.meshes.remove(mesh)
            raise ValueError('Mesh validation changed the grid. Check control rows.')
        for p in mesh.polygons:
            p.use_smooth = True
        obj = bpy.data.objects.new(name, mesh)
        collection.objects.link(obj)
        obj.color = (0.5, 0.5, 0.5, 1)
        if levels:
            mod = obj.modifiers.new('Editable smooth surface', 'SUBSURF')
            mod.levels = mod.render_levels = levels
        return obj
