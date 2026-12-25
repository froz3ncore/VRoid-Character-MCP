# SPDX-License-Identifier: GPL-3.0-or-later
# See COPYING in this directory. Distributed without warranty.

"""Locate repeated geometrical features. No aesthetic verdict. Blender background only."""
import argparse
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import combinations
from math import isfinite, sqrt, degrees
from pathlib import Path
import runpy
import sys
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

mesh_rows = runpy.run_path(str(Path(__file__).with_name('deform_surface.py')))['mesh_rows']


def get(name):
    ob = bpy.context.view_layer.objects.get(name)
    if ob is None or ob.type != 'MESH':
        raise ValueError('Mesh missing from active view layer: ' + name)
    return ob


def sample_points(name, mode, graph):
    ob = get(name)
    if mode == 'viewport':
        ob = ob.evaluated_get(graph)
    return [ob.matrix_world @ p.co for p in ob.data.vertices], ob.data.polygons


def spread(values):
    if not values:
        return None
    mean = sum(values)/len(values)
    return dict(count=len(values), minimum=min(values), maximum=max(values), mean=mean,
                span=max(values)-min(values), sd=sqrt(sum((x-mean)**2 for x in values)/len(values)))


def series(points, axis, across):
    points = sorted(points,key=lambda p:p[1].dot(across))
    offsets = [p.dot(across) for _,p in points]
    return dict(points=[dict(vertex=k,xyz=list(p),along=p.dot(axis),across=p.dot(across))
                        for k,p in points],
                along=spread([p.dot(axis) for _,p in points]),
                projected_pitch=spread([b-a for a,b in zip(offsets,offsets[1:])]))


def extrema(name, mode, graph, axis, across, band, flat):
    points, faces = sample_points(name, mode, graph)
    degree = Counter(e for f in faces for e in f.edge_keys)
    adj = defaultdict(list)
    for (a,b),n in degree.items():
        if n==1:
            adj[a].append(b)
            adj[b].append(a)
    if not adj:
        return dict(object=name,status='no_open_boundary')
    values = {i:points[i].dot(axis) for i in adj}
    lower,upper = min(values.values()),max(values.values())
    if lower==upper:
        return dict(object=name,status='no_span_along_axis')
    groups = {1:[], -1:[]}
    ambiguous = 0
    plateaus = {}
    visited = set()
    # A finite-width tip may occupy a whole run of level boundary edges.
    # Never merge nonadjacent runs just because their projections coincide.
    for index in sorted(adj):
        if index in visited:
            continue
        plateau, todo = set(), [index]
        while todo:
            i = todo.pop()
            if i in plateau:
                continue
            plateau.add(i)
            todo.extend(j for j in adj[i] if j not in plateau and abs(values[i]-values[j])<=flat)
        visited.update(plateau)
        near = [j for i in plateau for j in adj[i] if j not in plateau]
        if (len(near)!=2 or any(len(adj[i])!=2 for i in plateau)
                or max(values[i] for i in plateau)-min(values[i] for i in plateau)>flat):
            ambiguous += len(plateau)
            continue
        center = sum((points[i] for i in plateau),Vector())/len(plateau)
        representative = min(plateau,key=lambda i:((points[i]-center).length_squared,i))
        v = values[representative]
        if not band[0] <= (v-lower)/(upper-lower) <= band[1]:
            continue
        for sign in groups:
            if all(sign*(v-values[j])>flat for j in near):
                groups[sign].append((representative,points[representative]))
                if len(plateau)>1:
                    plateaus[str(representative)]=sorted(plateau)
    return dict(object=name, interval=[lower,upper], unclassified=ambiguous, flat_runs=plateaus,
                tips=series(groups[1],axis,across), notches=series(groups[-1],axis,across))


def angle(a,b):
    if a.length==0 or b.length==0:
        raise ValueError('Zero path or row width. Check row order.')
    return degrees(a.angle(b))


def track(spec, trees):
    obj = get(spec['object'])
    points = [[obj.matrix_world @ p for p in row] for row in mesh_rows(obj,spec['rows'])]
    centers = [(row[0]+row[-1])/2 for row in points]
    dist = [0.]
    for a,b in zip(centers, centers[1:]):
        if not (b-a).length:
            raise ValueError('Coincident row centers')
        dist.append(dist[-1]+(b-a).length)
    length = dist[-1]
    widths, bows, turns, gaps = [], [], [], []
    target = spec.get('support')
    if target:
        if target == obj.name:
            raise ValueError('Support must be a separate mesh')
        if target not in trees:
            vs,fs = sample_points(target,'cage',None)
            if not len(fs):
                raise ValueError('Support has no faces')
            trees[target] = BVHTree.FromPolygons(vs,[list(f.vertices) for f in fs])
    for k,row in enumerate(points):
        chord=row[-1]-row[0]
        if not chord.length:
            raise ValueError('Zero row width')
        widths.append(chord.length)
        bows.append(max((p-row[0]).cross(chord).length/chord.length for p in row))
        turn = 0.
        if 0<k<len(points)-1:
            turn = angle(centers[k]-centers[k-1],centers[k+1]-centers[k])
        turns.append(turn)
        if target:
            gaps.append(min(trees[target].find_nearest(p)[3] for p in row))
    fractions = [d/length for d in dist]
    def peak_at(seq):
        return [fractions[i] for i,v in enumerate(seq) if v==max(seq)]
    result = dict(label=spec['label'], object=obj.name, root=list(centers[0]), tip=list(centers[-1]),
                  length=length, s=fractions, width=widths, bow=bows, turn_deg=turns,
                  width_peaks=peak_at(widths), bow_peaks=peak_at(bows),
                  turn_peaks=peak_at(turns) if max(turns)>0 else [])
    if gaps:
        result.update(support=target, min_vertex_gaps=gaps)
    return result


def profile(a, values, normalize):
    # Re-sample along normalized arc length, not by row number.
    s=a['s']
    divisor = max(values) if normalize and max(values)>0 else 1.
    out=[]
    for i in range(33):
        f=i/32
        k=min(len(s)-2,bisect_right(s,f)-1)
        t=(f-s[k])/(s[k+1]-s[k])
        out.append(((1-t)*values[k]+t*values[k+1])/divisor)
    return out


def compare(a,b,mirror,origin):
    out=dict(labels=[a['label'],b['label']])
    for key in ('width','bow','turn_deg','min_vertex_gaps'):
        if key not in a or key not in b:
            continue
        x=profile(a,a[key],key!='turn_deg')
        y=profile(b,b[key],key!='turn_deg')
        out[key+'_rms']=sqrt(sum((i-j)**2 for i,j in zip(x,y))/len(x))
        if key=='width':
            out['tail_width_rms']=sqrt(sum((i-j)**2 for i,j in zip(x[-9:],y[-9:]))/9)
    if mirror is not None:
        for key in ('root','tip'):
            p=Vector(a[key])
            reflected=p-2*(p-origin).dot(mirror)*mirror
            out['mirror_'+key+'_distance']=(reflected-Vector(b[key])).length
    return out


def direction(values):
    v=Vector(values)
    if not all(map(isfinite,v)) or not v.length:
        raise ValueError('Choose a finite nonzero axis')
    return v.normalized()


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--object',action='append',help='Boundary candidate mesh, repeatable')
    ap.add_argument('--mode',choices=['cage','viewport'],default='viewport')
    ap.add_argument('--axis',type=float,nargs=3,default=(0,0,-1),help='Root toward tip')
    ap.add_argument('--across',type=float,nargs=3,default=(1,0,0))
    ap.add_argument('--flat-epsilon',type=float,default=0.0,
                    help='World-unit tolerance to group connected level boundary runs')
    ap.add_argument('--band',type=float,nargs=2,default=(0,1))
    ap.add_argument('--tracks',type=Path,help='JSON array of labelled cage row grids')
    ap.add_argument('--mirror',type=float,nargs=3,help='Normal of optional world mirror plane')
    ap.add_argument('--origin',type=float,nargs=3,default=(0,0,0))
    ap.add_argument('--report',type=Path,required=True)
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if not bpy.app.background or not (args.object or args.tracks):
        ap.error('Run in background with --object or --tracks.')
    if args.report.suffix.lower()!='.json' or args.report.exists():
        ap.error('Specify a new .json path.')
    if not isfinite(args.flat_epsilon) or args.flat_epsilon<0 or not all(map(isfinite,args.origin)):
        ap.error('Use a finite origin and finite nonnegative tolerance.')
    if not 0<=args.band[0]<args.band[1]<=1:
        ap.error('Use 0 <= start < end <= 1.')
    axis=direction(args.axis)
    across=direction(args.across)
    if axis.cross(across).length<1e-6:
        ap.error('Use an across direction distinct from the flow axis.')
    across=direction(across-axis*axis.dot(across))
    mirror=direction(args.mirror) if args.mirror else None
    graph=bpy.context.evaluated_depsgraph_get()
    bounds=[extrema(name,args.mode,graph,axis,across,args.band,args.flat_epsilon) for name in args.object or []]
    tracks=[]
    if args.tracks:
        specs=json.loads(args.tracks.read_text(encoding='utf-8-sig'))
        if not isinstance(specs,list) or not specs or len({t['label'] for t in specs})!=len(specs):
            ap.error('Pass a nonempty array of uniquely labelled tracks')
        trees={}
        tracks=[track(spec,trees) for spec in specs]
    pairs=[compare(a,b,mirror,Vector(args.origin)) for a,b in combinations(tracks,2)]
    result=dict(axis=list(axis),across=list(across),band=args.band,flat_epsilon=args.flat_epsilon,boundary_mode=args.mode,
                boundaries=bounds,track_mode='cage',tracks=tracks,comparisons=pairs,
                roots=series([(i,Vector(t['root'])) for i,t in enumerate(tracks)],axis,across)
                      if tracks else None,mirror_normal=args.mirror,mirror_origin=args.origin)
    if tracks:
        for point in result['roots']['points']:
            point['label']=tracks[point.pop('vertex')]['label']
    with args.report.open('x',encoding='utf-8') as file:
        json.dump(result,file,ensure_ascii=False,allow_nan=False,indent=2)
    print('HAIR_PATTERNS',len(bounds),'boundaries',len(tracks),'tracks',len(pairs),'pairs')


if __name__=='__main__':
    main()
