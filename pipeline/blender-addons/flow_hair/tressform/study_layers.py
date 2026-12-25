# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Local diagnostic for render_views.py. Operates only on disposable snapshots."""
from html import escape
from itertools import combinations_with_replacement
import json
from hashlib import sha256
from colorsys import hsv_to_rgb
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def triangles(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    transform = np.asarray(obj.matrix_world, dtype=np.float64)
    points = np.asarray([v.co[:] for v in mesh.vertices]) @ transform[:3, :3].T + transform[:3, 3]
    tri = np.asarray([tuple(f.vertices) for f in mesh.loop_triangles], dtype=np.int32)
    faces = [f.polygon_index for f in mesh.loop_triangles]
    if not len(tri) or not np.isfinite(points).all():
        raise ValueError('Need finite mesh triangles on ' + obj.name)
    return points, tri, faces


def interval(tri, other, normal, axis, eps):
    """Interval of the triangle on the common line, plus a point to reconstruct it."""
    dist = (tri - other[0]) @ normal
    dist[np.abs(dist) <= eps] = 0
    cuts = []
    for i, x in enumerate(dist):
        y = dist[i - 1]
        if not x:
            cuts.append(tri[i])
        elif x * y < 0:
            cuts.append(tri[i] + (tri[i - 1] - tri[i]) * (x / (x - y)))
    if len(cuts) != 2:
        return None
    u, v = (float(p @ axis) for p in cuts)
    return min(u, v), max(u, v), cuts[0] - u * axis, bool(dist.min() < 0 < dist.max())


def segment(a, b, eps=1e-10):
    """Return a positive-length common segment of nonparallel triangles, if resolvable."""
    normals = []
    for tri in (a, b):
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        length = np.linalg.norm(n)
        if length <= eps ** 2:
            return 'degenerate'
        normals.append(n / length)
    axis = np.cross(*normals)
    mag = np.linalg.norm(axis)
    if mag <= eps:
        return 'parallel'
    axis /= mag
    first = interval(a, b, normals[1], axis, eps)
    second = interval(b, a, normals[0], axis, eps)
    if first is None or second is None:
        return 'unresolved'
    lo, hi = max(first[0], second[0]), min(first[1], second[1])
    if hi - lo <= eps:
        return 'point_or_gap'
    kind = 'cross' if first[3] and second[3] else 'edge'
    return kind, first[2] + lo * axis, first[2] + hi * axis


def analyze(chosen):
    raw = {name: triangles(obj) for name, obj in chosen.items()}
    clouds = [pts[np.unique(tris)] for pts, tris, _ in raw.values()]
    low = np.min([p.min(axis=0) for p in clouds], axis=0)
    high = np.max([p.max(axis=0) for p in clouds], axis=0)
    unit = float(np.linalg.norm(high - low))
    if not 0 < unit < float('inf'):
        raise ValueError('Invalid selection extent.')
    center = (high + low) * .5
    index = {}
    for name, (pts, tris, faces) in raw.items():
        local = (pts - center) / unit
        tree = BVHTree.FromPolygons(local.tolist(), tris.tolist(), all_triangles=True)
        index[name] = tree, local[tris], tris.tolist(), faces
    records = []
    for a, b in combinations_with_replacement(chosen, 2):
        ta, va, ia, fa = index[a]
        tb, vb, ib, fb = index[b]
        skipped = {}
        segments = []
        length = 0.
        for i, j in ta.overlap(tb):
            if a == b and (i >= j or not set(ia[i]).isdisjoint(ib[j])):
                continue
            item = segment(va[i], vb[j])
            if isinstance(item, str):
                skipped[item] = skipped.get(item, 0) + 1
                continue
            kind, start, end = item
            if kind == 'cross':
                length += float(np.linalg.norm(end - start)) * unit
            segments.append(dict(kind=kind, faces=[fa[i], fb[j]],
                                 start=(start * unit + center).tolist(),
                                 end=(end * unit + center).tolist()))
        records.append(dict(objects=[a, b], cross_length=length, segments=segments,
                            skipped_candidates=skipped))
    return records


def swatch(index, label):
    palette = ['#2883c9', '#df7926', '#079f85', '#865ecd', '#d85a8e', '#a29024']
    if index < len(palette):
        color = palette[index]
    else:
        hue = int.from_bytes(sha256(label.encode()).digest()[:4], 'big') / 2**32
        color = '#' + ''.join(f'{round(x*255):02x}' for x in hsv_to_rgb(hue, .6, .8))
    rgb = [int(color[j:j+2], 16)/255 for j in (1, 3, 5)]
    return color, tuple(rgb)


def control_paths(source, objects):
    """Read explicit roots and edge paths on the base mesh. Do not infer topology from IDs."""
    entries = json.loads(source.read_text(encoding='utf-8-sig'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('--flow requires a nonempty JSON list.')
    cache, paths = {}, {}
    for spec in entries:
        label, name, ids = spec['label'], spec['object'], spec['indices']
        if not isinstance(label, str) or not label.strip() or label in paths or name not in objects:
            raise ValueError('Expected a unique nonempty label and a selected mesh: ' + str(label))
        ob = objects[name]
        if name not in cache:
            cache[name] = {tuple(sorted(e.vertices)) for e in ob.data.edges}
        if (not isinstance(ids, list) or len(ids) < 2 or
                any(type(i) is not int or not 0 <= i < len(ob.data.vertices) for i in ids)
                or len(set(ids)) != len(ids)
                or any(tuple(sorted(edge)) not in cache[name] for edge in zip(ids, ids[1:]))):
            raise ValueError('Expected a connected open chain of vertex indices on ' + name)
        pts = [list(ob.matrix_world @ ob.data.vertices[i].co) for i in ids]
        if not np.isfinite(pts).all() or any(a == b for a,b in zip(pts, pts[1:])):
            raise ValueError('Invalid or collapsed path on ' + name)
        color, _ = swatch(len(paths), label)
        paths[label] = dict(object=name, indices=ids, points=pts, color=color)
    return paths


def flow_overlay(path, result, frame, axes, paths):
    strokes, origins = [], []
    for index, (label, item) in enumerate(paths.items()):
        points = item['points']
        _, rgb = swatch(index, label)
        strokes.append((rgb, list(zip(points, points[1:]))))
        origins.append((rgb, points[0]))
    draw_overlay(path, result, frame, axes, strokes, origins)


def overlay(path, result, frame, axes, pairs):
    strokes = []
    for kind, color in [('edge', (1., .37, .01)), ('cross', (1., .002, .05))]:
        lines = [(s['start'], s['end']) for p in pairs for s in p['segments'] if s['kind'] == kind]
        if lines:
            strokes.append((color, lines))
    draw_overlay(path, result, frame, axes, strokes)


def draw_overlay(path, result, frame, axes, strokes, origins=()):
    """Project all segments, including hidden ones, in the same orthographic frame."""
    size = frame['size']
    center = np.asarray(frame['center'], dtype=np.float64)
    basis = np.asarray(axes, dtype=np.float64).T * (size / frame['scale'])
    image = bpy.data.images.load(str(path.resolve()), check_existing=False)
    try:
        pixels = np.empty(size * size * 4, dtype=np.float32)
        if tuple(image.size) != (size, size):
            raise ValueError('Image size disagrees with the study framing.')
        image.pixels.foreach_get(pixels)
        rgba = pixels.reshape(size, size, 4)
        radius = max(1, round(size / 450))
        for color, lines in strokes:
            mask = np.zeros((size, size), dtype=bool)
            for line in lines:
                p, q = (np.asarray(line) - center) @ basis + (size-1)*.5
                d = q - p
                # Clip to the image before sampling, even on extremely tight crops.
                t0, t1 = 0., 1.
                for j in range(2):
                    if abs(d[j]) < 1e-12:
                        if not -radius <= p[j] <= size+radius:
                            t1 = -1.
                    else:
                        left, right = sorted(((-radius-p[j])/d[j], (size+radius-p[j])/d[j]))
                        t0, t1 = max(t0, left), min(t1, right)
                if t0 > t1:
                    continue
                count = int(np.ceil(np.max(np.abs(d))*(t1-t0)*2))+2
                xy = np.rint(p + np.linspace(t0,t1,count)[:, None] * d).astype(int)
                xy = xy[((xy >= 0) & (xy < size)).all(axis=1)]
                mask[xy[:,1], xy[:,0]] = True
            dilated = mask.copy()
            for _ in range(radius):
                old = dilated.copy()
                dilated[1:] |= old[:-1]
                dilated[:-1] |= old[1:]
                dilated[:,1:] |= old[:,:-1]
                dilated[:,:-1] |= old[:,1:]
            rgba[dilated, :3] = color
        for color, start in origins:
            x, y = np.rint((np.asarray(start) - center) @ basis + (size - 1)*.5).astype(int)
            r = radius * 4
            if x+r < 0 or y+r < 0 or x-r >= size or y-r >= size:
                continue
            x0, x1 = max(0, x-r), min(size, x+r+1)
            y0, y1 = max(0, y-r), min(size, y+r+1)
            yy, xx = np.ogrid[y0:y1, x0:x1]
            d = (yy-y)**2+(xx-x)**2
            crop = rgba[y0:y1, x0:x1, :3]
            crop[d <= r*r] = 1.
            crop[d <= (r-1)**2] = color
        image.pixels.foreach_set(pixels)
        image.update()
        image.filepath_raw = str(result.resolve())
        image.file_format = 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)


def study(scene, copies, focus, out, meta, camera_at, render):
    """Reuse the main camera and the same evaluated meshes for all local views."""
    chosen = {name: copies[name] for name in focus}
    pairs = analyze(chosen)
    swatches = {}
    for i, (name, obj) in enumerate(chosen.items()):
        swatches[name], rgb = swatch(i, name)
        obj.color = tuple(x/12.92 if x <= .04045 else ((x+.055)/1.055)**2.4 for x in rgb) + (1.,)
    context = [obj for obj in scene.objects if obj.type == 'MESH' and obj not in chosen.values()]
    sh = scene.display.shading
    sh.color_type = 'OBJECT'
    page = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>发束拆解</title>',
            '<style>body{font:16px/1.65 system-ui;margin:2em;color:#253750}main{display:grid;',
            'grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:14px}',
            'figure{margin:0}img{display:block;width:100%}b{margin-right:16px}</style>',
            '<h1>发束拆解</h1><p>红线为横穿两片三角面内部的交线。橙线沿三角边，需复查。'
            '标记包含被遮挡的线段。仅检测所选网格及其内部。</p>',
            ''.join(f'<b style="border-left:1em solid {c}"> {escape(n)}</b>' for n,c in swatches.items())]
    results = []
    for i, view in enumerate(meta['views'], 1):
        axes = camera_at(view['yaw'], view['pitch'])
        prefix = f'{i:02d}_'
        page.append('<h2>'+escape(view['id'])+'</h2><main>')
        images = {}
        def shot(key, title, save=True):
            name = prefix + key + '.png'
            if save:
                render(out / name)
            images[key] = name
            page.append(f'<figure><img src="{name}"><figcaption>{escape(title)}</figcaption></figure>')
            return out / name
        for obj in context + list(chosen.values()):
            obj.hide_render = False
        sh.color_type = 'OBJECT'
        shot('context', '放回完整选区')
        for obj in context:
            obj.hide_render = True
        shot('group', '仅显示所选路径')
        sh.color_type = 'SINGLE'
        base = shot('gray', '组合灰模')
        overlay(base, shot('lines', '交线透视', False), meta['framing'], axes, pairs)
        sh.color_type = 'OBJECT'
        for k, (name, obj) in enumerate(chosen.items(), 1):
            for o in chosen.values():
                o.hide_render = o != obj
            shot(f'solo_{k:02d}', name)
        page.append('</main>')
        results.append(dict(view=view['id'], images=images))
    data = dict(selection=focus, colors=swatches, views=results, levels=meta['levels'],
                source_frame=meta['source_frame'], framing=meta['framing'], pairs=pairs)
    (out/'study.json').write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    (out/'study.html').write_text(''.join(page)+'</html>', encoding='utf-8')
