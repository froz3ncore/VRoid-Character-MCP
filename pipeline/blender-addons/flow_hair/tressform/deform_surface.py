# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Deterministic local edits of an ordered open quad patch. No implicit scene edits."""
from bisect import bisect_right
from math import isfinite, radians
from mathutils import Vector, Quaternion


def unit(v):
    if v.length == 0 or not all(map(isfinite, v)):
        raise ValueError('Degenerate direction. Check row order and spacing.')
    return v.normalized()


def params(points):
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        distance = (b-a).length
        if not distance or not isfinite(distance):
            raise ValueError('Zero spacing along the patch')
        lengths.append(lengths[-1]+distance)
    return [x/lengths[-1] for x in lengths]


def smooth(x):
    x = min(1.0, max(0.0, x))
    return x*x*x*(10.0 + x*(6.0*x-15.0))


def sample(row, us, u):
    k = min(len(row)-2, max(0, bisect_right(us, u)-1))
    return row[k].lerp(row[k+1], (u-us[k])/(us[k+1]-us[k]))


def frame(points, i):
    if i == 0:
        return unit(points[1]-points[0])
    if i == len(points)-1:
        return unit(points[i]-points[i-1])
    return unit(unit(points[i+1]-points[i])+unit(points[i]-points[i-1]))


def _prepare(op):
    keys = {'window','peak','radii','height','twist','slide','edge','pin_edges'}
    if not isinstance(op, dict) or set(op)-keys:
        raise ValueError('Unknown field in deformation specification')
    window = tuple(op.get('window', (0, .3, .7, 1)))
    if len(window) != 4 or not (0 <= window[0] < window[1] <= window[2] < window[3] <= 1):
        raise ValueError('window = [start, full_start, full_end, end] in 0..1')
    edge = op.get('edge')
    if edge not in (None, 'left','right') or (edge and 'peak' in op):
        raise ValueError('Choose a drifting peak or one edge')
    peak = tuple(op.get('peak', (.5,.5)))
    if edge:
        peak = (0.,0.) if edge == 'left' else (1.,1.)
    radii = tuple(op.get('radii', (.25,.25)))
    if len(peak)!=2 or not all(0 <= x <= 1 for x in peak):
        raise ValueError('peak needs two positions from 0 to 1')
    if len(radii)!=2 or not all(x > 0 and isfinite(x) for x in radii):
        raise ValueError('radii needs two positive falloff distances')
    values = [float(op.get(key, 0)) for key in ('height','slide','twist')]
    if not all(map(isfinite, values)):
        raise ValueError('Nonfinite displacement')
    pin = op.get('pin_edges', not edge)
    if type(pin) is not bool or (edge and pin):
        raise ValueError('Edge release is incompatible with pin_edges')
    return window, peak, radii, values, pin


def _normals(grid):
    for a,b in zip(grid,grid[1:]):
        for j in range(len(a)-1):
            p,q,r,s = a[j],b[j],b[j+1],a[j+1]
            yield (q-p).cross(r-p)
            yield (r-p).cross(s-p)


def deform(rows, operations, *, pins=(), domain=(0.,1.), normal_mode="row", check=True):
    """Return new rows, evaluated from a single immutable baseline in local coordinates."""
    src = [[Vector(p) for p in row] for row in rows]
    if len(src)<2 or len(src[0])<2 or any(len(r)!=len(src[0]) for r in src):
        raise ValueError('Use a rectangular patch. Treat each branch separately.')
    if any(len(p)!=3 or not all(map(isfinite,p)) for r in src for p in r):
        raise ValueError('Expected finite XYZ coordinates')
    lock = set(map(tuple, pins))
    if any(not (0<=i<len(src) and 0<=j<len(src[0])) for i,j in lock):
        raise ValueError('Pin outside patch')
    ops = [_prepare(op) for op in operations]
    U = [params(r) for r in src]
    centers = [sample(row, us, .5) for row,us in zip(src,U)]
    if len(domain)!=2 or not 0 <= domain[0] < domain[1] <= 1:
        raise ValueError('domain needs an increasing subinterval of the complete flow in 0..1')
    if normal_mode not in ('row','surface'):
        raise ValueError('normal_mode must be row or surface')
    T = [domain[0]+t*(domain[1]-domain[0]) for t in params(centers)]
    columns = list(zip(*src)) if normal_mode=='surface' else None
    dst = [[p.copy() for p in row] for row in src]
    for i,(row,us,t) in enumerate(zip(src,U,T)):
        along = frame(centers,i)
        across = unit(row[-1]-row[0])
        normal = unit(along.cross(across))
        lateral = unit(normal.cross(along))
        for (a,b,c,d), (start,end), (left,right), (height,slide,twist), pin in ops:
            if t <= a or t >= d:
                continue
            strength = smooth((t-a)/(b-a))*smooth((d-t)/(d-c))
            peak = start+(end-start)*smooth((t-a)/(d-a))
            pivot = sample(row, us, peak)
            for j,(p,u) in enumerate(zip(row,us)):
                if (i,j) in lock or (pin and j in (0,len(row)-1)):
                    continue
                r = left if u<peak else right
                w = strength*smooth(1-abs(u-peak)/r)
                if w == 0:
                    continue
                if columns is not None:
                    # Use each vertex's own tangent frame on strongly wrapped patches.
                    flow = frame(columns[j], i)
                    n = unit(flow.cross(frame(row,j)))
                    side = unit(n.cross(flow))
                else:
                    n, side = normal, lateral
                shifted = (n*height + side*slide)*w
                if twist:
                    shifted += Quaternion(along,radians(twist*w)) @ (p-pivot) - (p-pivot)
                dst[i][j] += shifted
    if check:
        for i,(old,new) in enumerate(zip(_normals(src),_normals(dst))):
            if not isfinite(old.dot(new)) or old.dot(new)<=0:
                cell = divmod(i//2,len(src[0])-1)
                raise ValueError(f'Collapsed triangle or normal rotated >=90 degrees at cell {cell}')
    return dst


def mesh_rows(obj, indices):
    """Validate the exact ordered patch against existing quad faces. Does not write."""
    if obj.type!='MESH' or obj.mode!='OBJECT':
        raise ValueError('Use an object-mode mesh with explicit control rows')
    rows = [list(row) for row in indices]
    ids = [k for row in rows for k in row]
    if (len(rows)<2 or len(rows[0])<2 or any(len(r)!=len(rows[0]) for r in rows)
            or any(type(k) is not int or not 0<=k<len(obj.data.vertices) for k in ids)
            or len(ids)!=len(set(ids))):
        raise ValueError('Expected a rectangular patch with distinct valid indices')
    faces = {frozenset(f.vertices) for f in obj.data.polygons if len(f.vertices)==4}
    edges = {tuple(sorted(e.vertices)) for e in obj.data.edges}
    for a,b in zip(rows,rows[1:]):
        for j in range(len(a)-1):
            cycle = (a[j],a[j+1],b[j+1],b[j])
            if frozenset(cycle) not in faces or any(
                    tuple(sorted(pair)) not in edges for pair in zip(cycle,cycle[1:]+cycle[:1])):
                raise ValueError('Rows cross an opening, skip an edge or scramble the column order')
    return [[obj.data.vertices[k].co.copy() for k in row] for row in rows]


def apply_patch(obj, indices, operations, *, pins=(), domain=(0.,1.), normal_mode="row"):
    """Explicitly edit a single-user working mesh in memory. No file saves."""
    if obj.type!='MESH' or obj.data.users!=1 or obj.data.shape_keys or obj.library or obj.data.library:
        raise ValueError('Use a local single-user mesh without shape keys or integrate manually')
    indices = [list(row) for row in indices]
    changed = deform(mesh_rows(obj, indices), operations, pins=pins, domain=domain,
                     normal_mode=normal_mode)
    for row, values in zip(indices,changed):
        for k,p in zip(row,values):
            obj.data.vertices[k].co = p
    obj.data.update()
    return changed
