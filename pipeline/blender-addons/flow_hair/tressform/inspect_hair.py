# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Inspect a mesh collection in a disposable Blender background session. Never save the blend file."""
import argparse
import json
import sys
from html import escape
from math import isfinite, hypot
from pathlib import Path
import bpy
from mathutils import Vector
import bmesh
from mathutils.bvhtree import BVHTree


def ranges(ids):
    """Compact, inclusive face index runs. Preserve identity across layers."""
    result = []
    for i in sorted(ids):
        if result and result[-1][1] == i-1:
            result[-1][1] = i
        else:
            result.append([i,i])
    return result


def material_graphs(objects):
    """Expose graph wiring as evidence. Do not assume an active layer is sampled."""
    materials, groups, images = {}, {}, {}

    def graph(tree):
        nodes = []
        for n in tree.nodes:
            node = dict(name=n.name, type=n.type, muted=n.mute)
            if n.type == 'UVMAP':
                node.update(uv_map=n.uv_map, from_instancer=n.from_instancer)
            elif n.type == 'ATTRIBUTE':
                node.update(attribute=n.attribute_name, attribute_type=n.attribute_type)
            elif n.type in {'OUTPUT_MATERIAL', 'GROUP_OUTPUT'}:
                node['active_output'] = n.is_active_output
            elif n.type in {'TEX_IMAGE', 'TEX_ENVIRONMENT'}:
                im = n.image
                node['image'] = im.name_full if im else None
                if im and im.name_full not in images:
                    images[im.name_full] = dict(source=im.source, path=im.filepath,
                                               packed=bool(im.packed_file))
            elif n.type == 'GROUP' and n.node_tree:
                key = n.node_tree.name_full
                node['group'] = key
                if key not in groups:
                    groups[key] = None
                    groups[key] = graph(n.node_tree)
            nodes.append(node)
        links = [[l.from_node.name,l.from_socket.identifier,l.to_node.name,l.to_socket.identifier]
                 for l in tree.links if l.is_valid and not l.is_muted]
        return dict(nodes=nodes, links=links)

    for ob in objects:
        for slot in ob.material_slots:
            mat = slot.material
            if not mat or mat.name_full in materials:
                continue
            materials[mat.name_full] = dict(
                display_color=list(mat.diffuse_color),
                tree=graph(mat.node_tree) if mat.node_tree else None)
    return dict(materials=materials, groups=groups, images=images)


def uv_checks(mesh, details=False):
    """Check each UV set on actual triangle corners, independent of winding."""
    mesh.calc_loop_triangles()
    checks = []
    for uv in mesh.uv_layers:
        valid, flat, invalid = set(), set(), set()
        for tri in mesh.loop_triangles:
            if tri.area <= 0:
                continue
            (a, b), (c, d), (e, f) = [uv.data[i].uv for i in tri.loops]
            signed_twice_area = (c-a)*(f-b) - (d-b)*(e-a)
            bucket = invalid if not isfinite(signed_twice_area) else (
                flat if signed_twice_area == 0 else valid)
            bucket.add(tri.polygon_index)
        # A polygon with both nonzero and zero triangles is only partly collapsed.
        zero = flat - valid - invalid
        partial = (flat & valid) - invalid
        checks.append(dict(
            name=uv.name, active=uv.active, active_render=uv.active_render,
            zero_area_faces=len(zero), partially_collapsed_faces=len(partial),
            nonfinite_faces=len(invalid), samples=dict(
                zero=sorted(zero)[:8], partial=sorted(partial)[:8],
                nonfinite=sorted(invalid)[:8])))
        if details:
            checks[-1]['face_ranges'] = dict(zero=ranges(zero), partial=ranges(partial),
                                            nonfinite=ranges(invalid))
    return checks


def topology(ob, details=False):
    bm = bmesh.new()
    try:
        bm.from_mesh(ob.data)
        unseen = set(bm.verts)
        islands = 0
        while unseen:
            islands += 1
            stack = [unseen.pop()]
            while stack:
                v = stack.pop()
                for edge in v.link_edges:
                    w = edge.other_vert(v)
                    if w in unseen:
                        unseen.remove(w)
                        stack.append(w)
        return dict(
            name=ob.name,
            vertices=len(bm.verts), faces=len(bm.faces),
            non_quads=sum(len(f.verts) != 4 for f in bm.faces),
            zero_area=sum(f.calc_area() <= 0 for f in bm.faces),
            loose_vertices=sum(not v.link_faces for v in bm.verts),
            wire_edges=sum(e.is_wire for e in bm.edges),
            boundary_edges=sum(e.is_boundary for e in bm.edges),
            multi_face_edges=sum(len(e.link_faces) > 2 for e in bm.edges),
            inconsistent_edges=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
            islands=islands, uv_layers=len(ob.data.uv_layers),
            uv_checks=uv_checks(ob.data, details),
            material_slots=[s.material.name_full if s.material else None for s in ob.material_slots],
            solidify=[m.name for m in ob.modifiers if m.type == 'SOLIDIFY'],
            subsurf=[dict(view=m.levels, render=m.render_levels, visible=m.show_viewport)
                     for m in ob.modifiers if m.type == 'SUBSURF'])
    finally:
        bm.free()


def hull(ob, graph, raw):
    bm = bmesh.new()
    try:
        if raw:
            bm.from_mesh(ob.data)
        else:
            bm.from_object(ob, graph)
        bm.transform(ob.matrix_world if raw else ob.evaluated_get(graph).matrix_world)
        bm.faces.ensure_lookup_table()
        tree = BVHTree.FromBMesh(bm) if bm.faces else None
        return (ob.name, bm, tree)
    except Exception:
        bm.free()
        raise


def overlap(first, second):
    name, a, ta = first
    name_b, b, tb = second
    if ta is None or tb is None:
        return None
    count, examples = 0, []
    for i, j in ta.overlap(tb):
        if a is b and (i >= j or not set(a.faces[i].verts).isdisjoint(a.faces[j].verts)):
            continue
        count += 1
        if len(examples) < 3:
            p = a.faces[i].calc_center_median()
            examples.append(dict(faces=[i, j], first_face_center=[round(x, 7) for x in p]))
    return dict(objects=[name, name_b], face_pairs=count, samples=examples) if count else None


def spacing(source, target):
    """One-way vertex-to-surface samples. These are not signed or exact face distances."""
    first, bm, _ = source
    second, _, tree = target
    if first == second or tree is None:
        raise ValueError('Spacing needs distinct meshes and a target surface.')
    samples = []
    bm.verts.index_update()
    for v in bm.verts:
        if not v.link_faces:
            continue
        point, _, face, distance = tree.find_nearest(v.co)
        if point is not None:
            samples.append((distance, v.index, face, list(v.co), list(point)))
    if not samples:
        raise ValueError('No surface samples for ' + first)
    samples.sort()

    def sample(q):
        d, i, f, src, dst = samples[round(q*(len(samples)-1))]
        return dict(distance=d, vertex=i, face=f, origin=src, nearest=dst)

    return dict(source=first, target=second, vertex_samples=len(samples),
                minimum=sample(0), median=sample(.5), maximum=sample(1))


def sections(items, extra, opts):
    """Intersect a family of parallel planes with triangles in world space."""
    norm = hypot(*opts.normal)
    n = Vector(tuple(x/norm for x in opts.normal)).normalized()
    ref = Vector((1, 0, 0)) if abs(n.x) < 0.95 else Vector((0, 1, 0))
    u = (ref - n * ref.dot(n)).normalized()
    v = n.cross(u).normalized()
    # Only vertices used by hair faces define the cutting interval.
    lo, hi = float('inf'), -float('inf')
    for _, bm, _ in items:
        for vertex in bm.verts:
            if vertex.link_faces:
                d = n.dot(vertex.co)
                lo, hi = min(lo, d), max(hi, d)
    if not lo < hi:
        raise ValueError('No hair surface extent along the specified normal.')
    if opts.offsets is not None:
        levels = opts.offsets
        fractions = [(d-lo)/(hi-lo) for d in levels]
    else:
        fractions = opts.fractions
        levels = [lo + f*(hi-lo) for f in fractions]
    lines = [{} for _ in levels]
    # Draw the guide first. It never affects the hair interval.
    for name, bm, _ in ([extra] if extra else []) + items:
        bm.verts.index_update()
        points = [(u.dot(p.co), v.dot(p.co), n.dot(p.co)) for p in bm.verts]
        for loops in bm.calc_loop_triangles():
            a, b, c = [points[loop.vert.index] for loop in loops]
            bottom, top = min(a[2], b[2], c[2]), max(a[2], b[2], c[2])
            for i, level in enumerate(levels):
                if not bottom <= level < top:
                    continue
                hits = []
                for p, q in ((a, b), (b, c), (c, a)):
                    if (p[2] <= level) == (q[2] <= level):
                        continue
                    w = (level - p[2]) / (q[2] - p[2])
                    hits.append((p[0]+w*(q[0]-p[0]), p[1]+w*(q[1]-p[1])))
                if len(hits) == 2 and hits[0] != hits[1]:
                    lines[i].setdefault(name, []).append(hits)
    cuts = [dict(fraction=f, plane_offset=d,
                 segments={key: len(val) for key, val in group.items()})
            for f, d, group in zip(fractions, levels, lines)]
    for cut, group in zip(cuts, lines):
        # Give plane-coordinate extents separately for each object and the hair union.
        def spans(paths):
            points = [point for path in paths for line in path for point in line]
            if not points:
                return None
            return {key:[min(values), max(values)] for key,values in zip(('u','v'),zip(*points))}
        cut['object_bounds'] = {name:spans([paths]) for name,paths in group.items()}
        cut['hair_bounds'] = spans([group[name] for name,_,_ in items if name in group])
    meta = dict(mode=opts.section_mode, normal=list(n), axis_u=list(u),
                axis_v=list(v), interval=[lo, hi], placement='offsets' if opts.offsets else 'fractions', cuts=cuts)
    draw_sections(opts.sections_svg, lines, meta, [o[0] for o in items],
                  extra[0] if extra else None)
    return meta


def draw_sections(path, lines, meta, names, guide):
    # Shared origin and scale allow direct comparison across panels.
    points = [p for group in lines for segments in group.values()
              for line in segments for p in line]
    if not points:
        raise ValueError('No cut segments. Adjust the normal or fractions.')
    xs, ys = zip(*points)
    cx, cy = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    scale = 380 / max(max(xs)-min(xs), max(ys)-min(ys))
    cols = min(3, len(lines))
    rows = (len(lines)+cols-1)//cols
    colors = {name: f'hsl({(i*137+202)%360},65%,39%)' for i, name in enumerate(names)}
    if guide:
        colors = {guide: '#909ba9', **colors}
    visible = [k for k in colors if any(k in g for g in lines)]
    width = max(900, cols*460, 96+max(len(s) for s in visible)*15)
    bottom = 86 + rows*472
    height = bottom + 44 + len(visible)*24
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" font-family="sans-serif" fill="#203046">',
           '<rect width="100%" height="100%" fill="#f3f5f8"/>',
           f'<text x="26" y="34" font-size="21">Hair sections / {meta["mode"]}</text>']
    def vector(key):
        return '(' + ', '.join(f'{x:.4g}' for x in meta[key]) + ')'
    svg.append(f'<text x="26" y="61" font-size="14">World normal {vector("normal")}   '
               f'right {vector("axis_u")}   up {vector("axis_v")}   '
               f'{scale:.5g} px / unit</text>')
    for i, group in enumerate(lines):
        x = (width-cols*460)/2 + (i%cols)*460
        y = 80 + (i//cols)*472
        cut = meta["cuts"][i]
        svg.extend([f'<g transform="translate({x} {y})">',
                    '<rect x="9" y="0" width="442" height="450" rx="12" fill="white"/>',
                    f'<text x="28" y="29" font-size="16">{cut["fraction"]:.2%}  /  '
                    f'n · P = {cut["plane_offset"]:.6g}</text>'])
        for name, segments in group.items():
            coords = ''.join(f'M{220+(a-cx)*scale:.3f} {240-(b-cy)*scale:.3f}'
                             f'L{220+(c-cx)*scale:.3f} {240-(d-cy)*scale:.3f}'
                             for ((a, b), (c, d)) in segments)
            svg.append(f'<path fill="none" stroke="{colors[name]}" stroke-width="1.8" '
                       f'stroke-linecap="round" d="{coords}"><title>{escape(name)}</title></path>')
        if not group:
            svg.append('<text x="145" y="232">No intersections</text>')
        svg.append('</g>')
    for i, name in enumerate(visible):
        y = bottom + 24*i
        label = ('[guide] ' if name == guide else '') + name
        svg.extend([f'<path d="M28 {y}h28" stroke="{colors[name]}" stroke-width="4"/>',
                    f'<text x="68" y="{y+5}" font-size="15">{escape(label)}</text>'])
    svg.append('</svg>')
    with path.open('x', encoding='utf-8') as output:
        output.write('\n'.join(svg))


def sample(objects, label, opts, guide):
    pairs = opts.pairs
    extra = None
    saved = []
    items = []
    result = dict(mode=label, self_candidates=[], between_candidates=[] if pairs else None)
    try:
        if label == 'render-levels':
            for ob in objects + ([guide] if guide else []):
                for m in ob.modifiers:
                    if m.type == 'SUBSURF' and m.show_viewport:
                        saved.append((m, m.levels))
                        m.levels = m.render_levels
                        if m.levels != m.render_levels:
                            raise RuntimeError('Viewport subdivision limit on ' + ob.name)
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        for ob in objects:
            item = hull(ob, graph, label == 'cage')
            items.append(item)
            own = overlap(item, item)
            if own:
                result['self_candidates'].append(own)
            if pairs:
                for other in items[:-1]:
                    hit = overlap(item, other)
                    if hit:
                        result['between_candidates'].append(hit)
        result['guide_candidates'] = None
        if guide:
            extra = hull(guide, graph, label == 'cage')
            if extra[2] is None:
                raise ValueError('No faces on the guide in mode ' + label)
            result['guide_candidates'] = []
            for item in items:
                hit = overlap(item, extra)
                if hit:
                    result['guide_candidates'].append(hit)
        if opts.distance:
            sources = {item[0]:item for item in items}
            if extra:
                sources[extra[0]] = extra
            result['spacing'] = [spacing(sources[a], sources[b]) for a,b in opts.distance]
        if opts.sections_svg and label == opts.section_mode:
            result['sections'] = sections(items, extra, opts)
        return result
    finally:
        if extra:
            extra[1].free()
        for _, bm, _ in items:
            bm.free()
        for modifier, value in saved:
            modifier.levels = value
        if saved:
            bpy.context.view_layer.update()


def inventory():
    scene = bpy.context.scene
    layer = bpy.context.view_layer
    spaces = []
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                sh = area.spaces.active.shading
                spaces.append(dict(screen=screen.name, mode=sh.type, colors=sh.color_type,
                                   solid_color=list(sh.single_color)))
    return dict(scene=scene.name, camera=scene.camera.name if scene.camera else None,
                frame=scene.frame_current, view_layer=layer.name, spaces=spaces,
                collections=[dict(name=c.name, meshes=sum(o.type == 'MESH' for o in c.all_objects))
                             for c in bpy.data.collections],
                objects=[dict(name=o.name, type=o.type, collections=[c.name for c in o.users_collection],
                              visible=o.visible_get(), render_enabled=not o.hide_render,
                              in_layer=o.name in layer.objects, color=list(o.color))
                         for o in scene.objects])


def emit(data, path):
    encoded = json.dumps(data, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    if path:
        with path.open('x', encoding='utf-8') as file:
            file.write(encoded + '\n')
    print('HAIR_REPORT ' + encoded)


def main():
    parser = argparse.ArgumentParser()
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument('--collection')
    task.add_argument('--inventory', action='store_true')
    parser.add_argument('--report', type=Path, help='New JSON output, never overwritten')
    parser.add_argument('--pairs', action='store_true')
    parser.add_argument('--include-hidden', action='store_true',
                        help='Include hidden meshes in the active view layer')
    parser.add_argument('--distance', action='append', nargs=2, metavar=('FROM', 'TO'),
                        help='Vertex to nearest surface distances, repeatable by mesh pair')
    parser.add_argument('--materials', action='store_true',
                        help='Include shader graph wiring and UV problem face ranges')
    parser.add_argument('--modes', nargs='+', choices=['cage', 'viewport', 'render-levels'],
                        default=['cage', 'viewport'])
    parser.add_argument('--guide', help='Exact name of an optional fitting mesh')
    parser.add_argument('--sections-svg', type=Path, help='New SVG path, never overwritten')
    parser.add_argument('--section-mode', choices=['cage', 'viewport', 'render-levels'])
    parser.add_argument('--normal', nargs=3, type=float, metavar=('X', 'Y', 'Z'))
    placement = parser.add_mutually_exclusive_group()
    placement.add_argument('--fractions', nargs='+', type=float)
    placement.add_argument('--offsets', nargs='+', type=float,
                           help='Fixed plane positions along the unit world normal')
    opts = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if not bpy.app.background:
        raise RuntimeError('Run with blender --background in a separate process.')
    if opts.report and (opts.report.suffix.lower() != '.json' or opts.report.exists()):
        parser.error('Choose a new .json file for --report.')
    if opts.inventory:
        if any([opts.include_hidden, opts.sections_svg, opts.distance, opts.materials, opts.pairs, opts.guide, opts.fractions, opts.normal,
                opts.offsets, opts.section_mode]):
            parser.error('Inspection options require --collection.')
        emit(inventory(), opts.report)
        return
    if len(set(opts.modes)) != len(opts.modes):
        parser.error('Use each mode only once.')
    if opts.sections_svg:
        if opts.sections_svg.suffix.lower() != '.svg' or opts.sections_svg.exists():
            parser.error('Choose a new .svg file. Existing files are never overwritten.')
        opts.section_mode = opts.section_mode or (
            'viewport' if 'viewport' in opts.modes else opts.modes[0])
        if opts.section_mode not in opts.modes:
            parser.error('The section mode must also be present in --modes.')
        opts.normal = opts.normal or (0, 0, 1)
        if not isfinite(hypot(*opts.normal)) or not any(opts.normal):
            parser.error('Use a finite, nonzero normal.')
        if opts.offsets is not None:
            if not all(map(isfinite, opts.offsets)):
                parser.error('Use finite offsets in world coordinates.')
        else:
            opts.fractions = opts.fractions or [0.25, 0.5, 0.75]
            if not all(0 < x < 1 for x in opts.fractions):
                parser.error('Fractions must be strictly between zero and one.')
    elif opts.section_mode or opts.normal or opts.fractions or opts.offsets:
        parser.error('Section options require --sections-svg.')
    col = bpy.data.collections.get(opts.collection)
    if col is None:
        raise ValueError('Collection not found: ' + opts.collection)
    layer = bpy.context.view_layer
    guide = layer.objects.get(opts.guide) if opts.guide else None
    if opts.guide and (not guide or guide.type != 'MESH'):
        raise ValueError('Expected guide mesh in active view layer: ' + opts.guide)
    # Match render_views.py before revealing an explicitly requested guide.
    objects = sorted((o for o in col.all_objects
                      if o.type == 'MESH' and o != guide and o.name in layer.objects
                      and (opts.include_hidden or o.visible_get())), key=lambda o: o.name)
    if not objects:
        parser.error('No mesh selected in the active view layer. Check visibility or --include-hidden.')
    names = {o.name for o in objects}
    if guide:
        names.add(guide.name)
    for a,b in opts.distance or []:
        if a == b or a not in names or b not in names:
            parser.error('--distance needs two distinct selected meshes. Check --guide or --include-hidden.')
    # Only the disposable background session is affected.
    if guide:
        guide.hide_viewport = False
        guide.hide_set(False)
    if opts.include_hidden:
        for ob in objects:
            ob.hide_viewport = False
            ob.hide_set(False)
    if guide or opts.include_hidden:
        layer.update()
    data = [topology(o, opts.materials) for o in objects]
    report = dict(collection=col.name, meshes=len(objects), guide=opts.guide,
                  objects=[o.name for o in objects],
                  omitted=sorted(o.name for o in col.all_objects if o.name not in names),
                  faces=sum(d['faces'] for d in data),
                  skipped=[o.name for o in col.all_objects if o.type != 'MESH'],
                  topology=data, checks=[sample(objects, mode, opts, guide) for mode in opts.modes])
    if opts.materials:
        report['shading'] = material_graphs(objects)
    emit(report, opts.report)


if __name__ == '__main__':
    main()
