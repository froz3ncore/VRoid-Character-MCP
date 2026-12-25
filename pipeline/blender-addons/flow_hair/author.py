# SPDX-License-Identifier: GPL-3.0-or-later
"""Flow Hair authoring API. Arrays and distances in world millimetres."""
import json
from math import cos, isfinite, pi, sin
import bpy
from mathutils import Vector

from .drape import Supports, drape
from .tressform import deform_surface as deform
from .tressform import inspect_hair, measure_flow, surface

# name: default, minimum, maximum. fork=0 disables the split.
FIELDS = {
    'width': (48., 2, 240), 'ridge': (5., 0, 50), 'roll': (0., -80, 80),
    'wave': (14., 0, 120), 'cycles': (1., .2, 3), 'phase': (0., -180, 180),
    'fork': (.66, 0, .88), 'spread': (24., 0, 120), 'gap': (6., 1, 80),
    'blend': (98., 20, 300), 'rows': (40, 16, 120),
}


def settings(values):
    if not isinstance(values, dict) or set(values)-set(FIELDS)-{'side'}:
        raise ValueError('Unknown setting')
    cfg = {'side': values.get('side', 'BACK')}
    if cfg['side'] not in ('BACK', 'FRONT'):
        raise ValueError('Use BACK or FRONT')
    for k, (default, low, high) in FIELDS.items():
        v = values.get(k, default)
        if type(v) not in (int,float) or not low <= v <= high or (k=='rows' and type(v)!=int):
            raise ValueError('Out of range: ' + k)
        cfg[k] = v
    return cfg


def grid(points, cfg, support):
    if not 2 <= len(points) <= 4096 or any(
        len(p)!=3 or any(type(x) not in (float,int) or not isfinite(x) or abs(x)>1e6 for x in p)
        for p in points
    ):
        raise ValueError('Expected 2–4096 finite XYZ positions in mm')
    pts = [Vector(p) for p in points]
    dist = sum((v-u).length for u,v in zip(pts,pts[1:]))
    if not 10 <= dist <= 3000:
        raise ValueError('Guide length must be 10–3000 mm. Check scene units.')
    us = deform.params(pts)
    n = cfg['rows']
    cut = max(3, min(n-4, round(n*cfg['fork']))) if cfg['fork'] else None
    ts = [i/n for i in range(n+1)]
    sign = 1 if cfg['side']=='BACK' else -1
    centers = [deform.sample(pts, us, t) for t in ts]
    phase = cfg['phase'] * pi/180
    for t,c in zip(ts,centers):
        # Authored undulation is lateral. Shoulder depth is determined by support.
        c.x += cfg['wave']*sin(2*pi*t*cfg['cycles']+phase)*deform.smooth(t/.4)
    rows = []
    side = Vector((-sign,0,0))
    for i,t in enumerate(ts):
        tangent = deform.frame(centers,i)
        side = surface.transport(side, tangent, cfg['roll']/n if i else 0)
        q = deform.smooth((t-.68)/.32)
        w = cfg['width']*.5*(.68+.32*deform.smooth(t/.25))*(1-.975*q)
        bow = min(w*.32,cfg['ridge']*.62)
        rows.append(surface.section(12, centers[i], tangent, side, (w,w), bow))
    # Shift the highlight crest, then prepare two ridges before a shared fork.
    ridge = min(cfg['ridge'], .12*cfg['width'])
    ops = [dict(peak=[.34,.61], height=ridge*.38, radii=[.38,.39])]
    if cut:
        for u in (.24,.76):
            ops.append(dict(peak=[u,u], height=ridge*.36, radii=[.25,.25],
                            window=[max(0,cut/n-.25),cut/n,min(.94,cut/n+.1),1.]))
    rows = deform.deform(rows, ops)
    # Duplicate the seam for sampling only. The saddle is shared in the built mesh.
    if cut:
        for i,row in enumerate(rows):
            row.insert(6,row[6].copy())
            if i<=cut:
                continue
            f=(i-cut)/(n-cut)
            for j,p in enumerate(row):
                strand = (1 if j<7 else -1)*sign
                p.x += strand*cfg['spread']*deform.smooth(f)*(.72+.28*sin(pi*f))
                p.z += strand*min(12, cfg['spread']*.28)*deform.smooth(f)
    contact = drape(rows, support, sign, cfg['gap'], cfg['blend'], seam=6 if cut else None)
    return rows, cut, contact


def loft(rows, cut, mm):
    sheet = None
    uv = []
    traces = []
    def run(part, start, edge=None, start_u=0):
        nonlocal sheet
        track=[]
        for i,row in enumerate(part,start):
            coords=[p/mm for p in row]
            if sheet is None:
                sheet=surface.Sheet(coords)
                edge=sheet.root
            else:
                edge=sheet.advance(edge,coords)
            uv.extend([((start_u+k)/12,i/(len(rows)-1)) for k in range(len(edge))])
            track.append(edge)
        return track
    if cut:
        spine=run([r[:6]+r[7:] for r in rows[:cut+1]],0)
        left,right=sheet.fork(spine[-1],6)
        branches=[]
        for a,b,edge,u in ((0,7,left,0),(7,14,right,6)):
            branch=run([r[a:b] for r in rows[cut+1:]],cut+1,edge,u)
            traces.append([r[u+3] for r in spine]+[r[3] for r in branch])
            branches.append(branch)
    else:
        spine=run(rows,0)
        traces.append([r[6] for r in spine])
        branches=[]
    return sheet, uv, spine, branches, traces


def audit(obj, graph, supports):
    top=inspect_hair.topology(obj,True)
    uv=top['uv_checks'][0]
    if (top['islands']!=1 or top['non_quads'] or top['inconsistent_edges'] or
        top['zero_area'] or top['multi_face_edges'] or uv['zero_area_faces'] or
        uv['partially_collapsed_faces'] or uv['nonfinite_faces']):
        raise ValueError('Invalid control topology or UV')
    shape=inspect_hair.hull(obj,graph,False)
    try:
        if inspect_hair.overlap(shape,shape):
            raise ValueError('Self intersection. Reduce width, wave or roll.')
        for other in supports:
            guide=inspect_hair.hull(other,graph,False)
            try:
                if inspect_hair.overlap(shape,guide):
                    raise ValueError('Contact penetrates '+other.name+'. Increase gap or refine guide.')
            finally:
                guide[1].free()
    finally:
        shape[1].free()
    return top['faces']


def build(context, recipe, supports=(), material=None):
    """Return a new take and report. Never replace existing art or save the file."""
    if context.mode!='OBJECT':
        raise ValueError('Return to Object mode')
    if not isinstance(recipe,dict) or set(recipe)!={'version','guides'} or recipe['version']!=1:
        raise ValueError('Expected version 1 and guides')
    items=recipe['guides']
    if not isinstance(items,list) or not 1<=len(items)<=64:
        raise ValueError('Use 1–64 guides per take')
    support=Supports(context,supports)
    col=bpy.data.collections.new('Flow Hair')
    context.scene.collection.children.link(col)
    report=[]
    try:
        for item in items:
            if not isinstance(item,dict) or set(item)-{'name','points','settings'}:
                raise ValueError('Unexpected guide fields')
            cfg=settings(item.get('settings',{}))
            rows,cut,contact=grid(item['points'],cfg,support)
            sheet,uv,spine,branches,paths=loft(rows,cut,support.mm)
            obj=sheet.build(item.get('name','Flow'),col,2)
            if material:
                obj.data.materials.append(material)
            layer=obj.data.uv_layers.new(name='Flow')
            for loop in obj.data.loops:
                layer.data[loop.index].uv=uv[loop.vertex_index]
            obj.vertex_groups.new(name='Roots').add(list(sheet.root),1,'REPLACE')
            if cut:
                obj.vertex_groups.new(name='Forks').add([spine[-1][6]],1,'REPLACE')
                for i,branch in enumerate(branches):
                    obj.vertex_groups.new(name='Branch '+str(i+1)).add(
                        [v for row in branch for v in row],1,'REPLACE')
            obj['flow_guide']=json.dumps(item,ensure_ascii=False)
            obj['flow_rows']=json.dumps([spine,*branches])
            obj['support_mm']=contact['max_mm']
            edges={tuple(sorted(e.vertices)) for e in obj.data.edges}
            flows=[measure_flow.measure(ids, sheet.points, edges) for ids in paths]
            report.append(dict(name=obj.name,contact=contact,flow=flows))
        context.view_layer.update()
        graph=context.evaluated_depsgraph_get()
        for obj,entry in zip(col.objects,report):
            entry['quads']=audit(obj,graph,support.objects)
        col['flow_recipe']=json.dumps(recipe,ensure_ascii=False)
        col['flow_supports']=json.dumps([o.name for o in support.objects],ensure_ascii=False)
        return col, report
    except Exception:
        for obj in list(col.objects):
            mesh=obj.data
            bpy.data.objects.remove(obj,do_unlink=True)
            if mesh.users==0:
                bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(col)
        raise
