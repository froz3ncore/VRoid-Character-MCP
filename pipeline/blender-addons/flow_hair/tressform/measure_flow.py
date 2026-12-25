# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Measure explicitly ordered control edges in world space. No inferred pass/fail."""
import argparse
import json
from math import atan2, degrees
from pathlib import Path
import sys

import bpy


def measure(indices, vertices, edges):
    if len(indices) < 3 or len(set(indices)) != len(indices):
        raise ValueError('Use at least three different indices on one open path.')
    if any(i < 0 or i >= len(vertices) for i in indices):
        raise ValueError('Vertex index outside the control mesh.')
    distances = []
    directions = []
    for a, b in zip(indices, indices[1:]):
        if tuple(sorted((a,b))) not in edges:
            raise ValueError(f'No control edge from {a} to {b}. Trace one branch at a time.')
        delta = vertices[b]-vertices[a]
        if not delta.length:
            raise ValueError(f'Zero-length edge {a}, {b}')
        distances.append(delta.length)
        directions.append(delta.normalized())
    rows = []
    curvature = None
    for i in range(1,len(indices)-1):
        prev, nxt = directions[i-1:i+1]
        angle = atan2(prev.cross(nxt).length, prev.dot(nxt))
        step = (distances[i-1]+distances[i])/2
        current = (nxt-prev)/step
        rate = None if curvature is None else (current-curvature).length/distances[i-1]
        rows.append(dict(vertex=indices[i], location=list(vertices[indices[i]]),
                         before=distances[i-1], after=distances[i], turn_degrees=degrees(angle),
                         curvature=current.length, change_per_unit=rate))
        curvature = current
    return dict(indices=indices, length=sum(distances), samples=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--object', required=True)
    parser.add_argument('--path', action='append', nargs='+', type=int, required=True)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if not bpy.app.background:
        parser.error('Run in background Blender.')
    obj = bpy.context.view_layer.objects.get(args.object)
    if not obj or obj.type != 'MESH':
        parser.error('Choose a mesh in the active view layer.')
    points = [obj.matrix_world @ p.co for p in obj.data.vertices]
    edges = {tuple(sorted(e.vertices)) for e in obj.data.edges}
    data = dict(object=obj.name, mode='cage', paths=[measure(ids, points, edges) for ids in args.path])
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':'))
    if args.report:
        if args.report.suffix.lower() != '.json':
            parser.error('Use a new .json file.')
        with args.report.open('x', encoding='utf-8') as out:
            out.write(encoded + '\n')
    print('HAIR_FLOW ' + encoded)


if __name__ == '__main__':
    main()
