# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Render a disposable scene of evaluated mesh snapshots. Never save a .blend."""
import argparse
import hashlib
import colorsys
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

VIEWS = dict(front=(0, 0), left=(-90, 0), right=(90, 0), back=(180, 0),
             oblique=(42, 10), rear=(-138, 12), top=(0, 90))


def angles(key):
    if key in VIEWS:
        return VIEWS[key]
    parts = key.split(':')
    if len(parts) != 2 or any(c not in '0123456789+-.: ' for c in key):
        raise ValueError('Use a named view or yaw:pitch in degrees.')
    yaw, pitch = map(float, parts)
    if not math.isfinite(yaw) or not -90 <= pitch <= 90:
        raise ValueError('Invalid angle: ' + key)
    return yaw, pitch


def basis(front, up):
    front = Vector(front).normalized()
    right = Vector(up).cross(front).normalized()
    if not right.length or not all(math.isfinite(x) for x in (*front, *right)):
        raise ValueError('Front and up must be finite, nonzero and nonparallel.')
    return right, front, front.cross(right).normalized()


def snapshot(source, graph, dst, guide):
    evaluated = source.evaluated_get(graph)
    world = evaluated.matrix_world.copy()
    mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=graph)
    if not len(mesh.polygons):
        raise ValueError('No evaluated faces on ' + source.name)
    # A standalone object's location/rotation/scale cannot represent parent shear.
    # Bake the evaluated transform into this disposable mesh, including mirrors.
    mesh.transform(world)
    if world.is_negative:
        mesh.flip_normals()
    mesh.update()
    obj = bpy.data.objects.new('QA ' + source.name, mesh)
    dst.collection.objects.link(obj)
    obj.color = (0.145, 0.145, 0.145, 1) if guide else (0.58, 0.58, 0.58, 1)
    return obj


def shading(scene, style, guide):
    sh = scene.display.shading
    sh.light = 'STUDIO'
    sh.color_type = 'OBJECT' if guide else 'SINGLE'
    sh.single_color = (0.5, 0.5, 0.5)
    sh.show_object_outline = False
    sh.show_shadows = False
    sh.show_cavity = False
    sh.show_specular_highlight = True
    sh.show_backface_culling = False
    if style == 'parts':
        sh.color_type = 'OBJECT'
        sh.light = 'FLAT'
    elif style == 'gloss':
        sh.light = 'MATCAP'
        available = {s.name for s in bpy.context.preferences.studio_lights if s.type == 'MATCAP'}
        choices = ['metal_anisotropic.exr', 'metal_shiny.exr', 'metal_bronze.exr']
        matcap = next((m for m in choices if m in available), None)
        if not matcap:
            raise RuntimeError('No reflective MatCap found. Use a reflective viewport check.')
        sh.studio_light = matcap
    elif style == 'silhouette':
        sh.light = 'FLAT'
        sh.color_type = 'SINGLE'
        sh.single_color = (0.025, 0.025, 0.025)
    elif 'paint.sl' in bpy.context.preferences.studio_lights.keys():
        sh.studio_light = 'paint.sl'
    return sh.studio_light if sh.light != 'FLAT' else 'flat'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--collection', required=True)
    ap.add_argument('--out', type=Path, required=True, help='New output directory')
    ap.add_argument('--style', choices=['clay', 'gloss', 'silhouette', 'parts'], default='clay')
    ap.add_argument('--levels', choices=['viewport','render','cage'], default='viewport',
                    help='Override visible Subsurf levels for diagnostic snapshots only')
    ap.add_argument('--views', nargs='+', default=list(VIEWS))
    ap.add_argument('--guide', help='Add a fitting mesh, even if hidden in the viewport')
    ap.add_argument('--include-hidden', action='store_true',
                    help='Include hidden meshes in the active view layer')
    filt = ap.add_mutually_exclusive_group()
    filt.add_argument('--only', action='append', help='Exact object name, repeatable')
    filt.add_argument('--hide', action='append', help='Exact object name, repeatable')
    filt.add_argument('--study', action='append', metavar='MESH',
                      help='Repeat for a local group. Render context, solos and triangle intersections.')
    ap.add_argument('--flow', type=Path, help='JSON list of labeled control edge chains to project')
    ap.add_argument('--frame-from', type=Path, help='Reuse the previous manifest.json framing')
    ap.add_argument('--front', type=float, nargs=3, help='Vector pointing toward front viewer')
    ap.add_argument('--up', type=float, nargs=3)
    ap.add_argument('--center', type=float, nargs=3)
    ap.add_argument('--scale', type=float)
    ap.add_argument('--size', type=int, help='Pixels per square image')
    a = ap.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if not bpy.app.background:
        raise RuntimeError('Run in a separate background Blender process.')
    if a.out.exists():
        ap.error('--out must be a new directory.')
    if a.frame_from and any(x is not None for x in [a.front, a.up, a.scale, a.center, a.size]):
        ap.error('Use --frame-from by itself for exact framing.')
    if (a.size is not None and a.size < 16) or (a.scale is not None and a.scale <= 0):
        ap.error('Use size >= 16 and a positive scale.')
    views = [(key, *angles(key)) for key in a.views]
    layer = bpy.context.view_layer
    col = bpy.data.collections.get(a.collection)
    if not col:
        ap.error('Missing collection: ' + a.collection)
    guide = layer.objects.get(a.guide) if a.guide else None
    if a.guide and (not guide or guide.type != 'MESH'):
        ap.error('Expected a mesh guide in the active view layer.')
    meshes = [o for o in col.all_objects if o.type == 'MESH' and o != guide]
    available = {o.name for o in meshes if o.name in layer.objects and
                 (a.include_hidden or o.visible_get())}
    if a.study and (a.style != 'clay' or len(a.study) != len(set(a.study))):
        ap.error('--study requires distinct object names and the default clay style.')
    bad = set(a.only or a.hide or a.study or []) - available
    if bad:
        ap.error('Unknown or hidden selection: ' + str(sorted(bad)))
    names = sorted(set(a.only or available) - set(a.hide or []))
    if not names:
        ap.error('No mesh selected in the active view layer. Check visibility or --include-hidden.')
    if a.flow and (a.study or a.style != 'clay'):
        ap.error('--flow uses the default clay style without --study.')
    if guide:
        guide.hide_viewport = False
        guide.hide_set(False)
    for name in names:
        if a.include_hidden:
            layer.objects[name].hide_viewport = False
            layer.objects[name].hide_set(False)
    if a.levels != 'viewport':
        for obj in [layer.objects[k] for k in names] + ([guide] if guide else []):
            for mod in obj.modifiers:
                if mod.type == 'SUBSURF' and mod.show_viewport:
                    if a.levels == 'cage':
                        mod.show_viewport = False
                    else:
                        mod.levels = mod.render_levels
                        if mod.levels != mod.render_levels:
                            raise ValueError('Viewport subdivision limit on ' + obj.name)
    layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    source_frame = bpy.context.scene.frame_current
    if a.study or a.flow:
        import runpy
        helper = runpy.run_path(str(Path(__file__).with_name('study_layers.py')))
    if a.flow:
        paths = helper['control_paths'](a.flow, {k: layer.objects[k] for k in names})
    scene = bpy.data.scenes.new('Hair QA')
    copies = [snapshot(layer.objects[name], graph, scene, False) for name in names]
    by_name = dict(zip(names, copies))
    legend = {}
    if a.style == 'parts':
        # Use object names so isolating a layer does not recolor the other objects.
        for name, ob in zip(names, copies):
            token = hashlib.sha256(name.encode('utf-8')).digest()
            hue = int.from_bytes(token[:4], 'big') / 2**32
            rgb = colorsys.hsv_to_rgb(hue, .52+.28*token[4]/255, .52+.38*token[5]/255)
            legend[name] = '#' + ''.join(f'{round(x*255):02x}' for x in rgb)
            ob.color = tuple((x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4) for x in rgb)+(1,)
    if guide:
        snapshot(guide, graph, scene, True)
    scene.view_layers[0].update()
    if a.frame_from:
        frame = json.loads(a.frame_from.read_text(encoding='utf-8'))['framing']
    else:
        focus = [by_name[k] for k in a.study] if a.study else copies
        corners = [o.matrix_world @ Vector(x) for o in focus for x in o.bound_box]
        lo = Vector(tuple(min(p[i] for p in corners) for i in range(3)))
        hi = Vector(tuple(max(p[i] for p in corners) for i in range(3)))
        center = Vector(a.center) if a.center else (lo+hi)/2
        scale = a.scale or max((p-center).length for p in corners)*2.1
        frame = dict(center=list(center), scale=scale, front=a.front or [0,-1,0],
                     up=a.up or [0,0,1], size=a.size or 720)
    center, scale = Vector(frame['center']), frame['scale']
    if not math.isfinite(scale) or scale <= 0 or not all(math.isfinite(x) for x in center):
        ap.error('Invalid framing.')
    right, front, up = basis(frame['front'], frame['up'])
    camera = bpy.data.objects.new('QA Camera', bpy.data.cameras.new('QA Ortho'))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = scale
    camera.data.clip_start = max(0.000001, scale * 0.001)
    camera.data.clip_end = max(scale * 40, 1)
    scene.world = bpy.data.worlds.new('QA White')
    scene.world.color = (0.94, 0.94, 0.94)
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = frame['size']
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    # Blender otherwise embeds the source .blend path in PNG metadata.
    scene.render.use_stamp_filename = False
    scene.render.use_stamp_hostname = False
    scene.view_settings.view_transform = 'Standard'
    scene.display.render_aa = '8'
    light = shading(scene, a.style, guide)
    metrics = {}
    for name, ob in zip(names, copies):
        mat = ob.matrix_world
        verts = ob.data.vertices
        used = {i for f in ob.data.polygons for i in f.vertices}
        pts = [mat @ verts[i].co-center for i in used]
        metrics[name] = {}
        for label, axis in zip(('right','front','up'),(right,front,up)):
            values = [p.dot(axis) for p in pts]
            metrics[name][label] = [min(values),max(values)]
    bounds = {k: [min(v[k][0] for v in metrics.values()), max(v[k][1] for v in metrics.values())]
              for k in ('right','front','up')}
    meta = dict(collection=a.collection, objects=names, guide=a.guide,
                levels=a.levels, part_colors_srgb=legend, bounds=bounds, object_bounds=metrics,
                omitted=sorted(o.name for o in col.all_objects if o != guide and o.name not in names),
                style=a.style, light=light, source_frame=source_frame, framing=frame, views=[])
    if a.flow:
        meta['control_paths'] = paths
    a.out.mkdir(parents=True, exist_ok=False)

    def camera_at(yaw, pitch):
        t, p = map(math.radians, (yaw, pitch))
        x = right*math.cos(t) - front*math.sin(t)
        z = (front*math.cos(t) + right*math.sin(t))*math.cos(p) + up*math.sin(p)
        y = z.cross(x)
        camera.matrix_world = Matrix((x, y, z)).transposed().to_4x4()
        camera.location = center + z*(scale*5)
        return tuple(x), tuple(y)

    def render(path):
        scene.render.filepath = str(path.resolve())
        result = bpy.ops.render.render(write_still=True, scene=scene.name)
        if 'FINISHED' not in result or not path.is_file():
            raise RuntimeError('Render failed: ' + str(path))

    for i, (key, yaw, pitch) in enumerate(views):
        axes = camera_at(yaw, pitch)
        path = a.out / ('%02d_%s.png' % (i+1, key.replace(':','_')))
        render(path)
        meta['views'].append(dict(id=key, yaw=yaw, pitch=pitch, image=path.name))
        if a.flow:
            marked = a.out / f'{i+1:02d}_flow.png'
            helper['flow_overlay'](path, marked, frame, axes, paths)
            meta['views'][-1]['flow_image'] = marked.name
    if a.study:
        helper['study'](scene, by_name, a.study, a.out, meta, camera_at, render)
        meta['study'] = 'study.json'
    if legend:
        from html import escape
        swatches = ''.join(f'<li style="border-left:24px solid {c};padding:5px 10px;margin:5px">{escape(n)}</li>'
                           for n,c in legend.items())
        (a.out/'legend.html').write_text('<!doctype html><meta charset="utf-8"><title>Parts</title>'
                                         '<ul style="list-style:none;font:16px sans-serif">'+swatches+'</ul>',
                                         encoding='utf-8')
    manifest = a.out / 'manifest.json'
    manifest.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    print('HAIR_VIEWS ' + json.dumps(str(manifest), ensure_ascii=True))


if __name__ == '__main__':
    main()
