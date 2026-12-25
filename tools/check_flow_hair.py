# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender background integration tests. Run with a disposable --factory-startup."""
import json
import sys
from pathlib import Path
import bpy

assert bpy.app.background and not bpy.data.filepath, 'Use an empty factory session'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pipeline/blender-addons'))
import flow_hair as fh

fh.register()
ctx=bpy.context
bpy.ops.mesh.primitive_uv_sphere_add(segments=48,ring_count=32,radius=.05)
shoulder=ctx.object
shoulder.name='Shoulder'
shoulder.scale=(2,1.4,1)
guide=dict(points=[[0,18,250],[0,18,-150]],settings={'wave':0,'fork':.8,'rows':40})
recipe=dict(version=1,guides=[guide])
def result(targets):
    col,report=fh.build(ctx,recipe,targets)
    return col.objects[0],report[0]['contact']

free,off=result([])
assert max(off['displacement_mm'])==0
first,base=result([shoulder])
assert 55<base['max_mm']<60 and first.vertex_groups.get('Forks') is not None
assert list(base['displacement_mm'])==sorted(base['displacement_mm'])
assert len(first.modifiers)==1 and first.modifiers[0].levels==2
shoulder.location.z=.06
ctx.view_layer.update()
shifted,raised=result([shoulder])
def onset(r):
    return next(i for i,v in enumerate(r['displacement_mm']) if v>1.)
assert onset(base)-onset(raised)==6
assert base['bearing']['row']-raised['bearing']['row']==6
assert abs(raised['first']['surface_mm'][2]-base['first']['surface_mm'][2]-60)<.1
guide['points']=[[0,-18,250],[0,-18,-150]]
guide['settings']['side']='FRONT'
_,front=result([shoulder])
assert abs(front['max_mm']-raised['max_mm'])<.01
shoulder.location.y=.6
ctx.view_layer.update()
assert result([shoulder])[1]['max_mm']==0
shoulder.location.y=0
ctx.view_layer.update()
# Edge of a wide sheet can meet a ledge while the centre misses.
guide['points']=[[110,18,180],[110,18,-220]]
guide['settings'].update(width=60,side='BACK')
assert result([shoulder])[1]['max_mm']>5
guide['settings'].update(width=5)
assert result([shoulder])[1]['max_mm']==0
for bad in (dict(points=[[0,0,60],[0,0,-200]]),dict(points=[[0,0,0]]),
            dict(points=[[0,0,0],[0,0,40]],settings={'rows':2000}),
            dict(points=[[0,0,0],[0,0,float('nan')]])):
    before=(len(bpy.data.meshes),len(bpy.data.collections),len(bpy.data.objects))
    try:
        fh.build(ctx,dict(version=1,guides=[guide,bad]),[shoulder])
    except ValueError: pass
    else: raise AssertionError(bad)
    assert before==(len(bpy.data.meshes),len(bpy.data.collections),len(bpy.data.objects))
assert bpy.ops.flow_hair.action(action='GUIDE')=={'FINISHED'}
source=ctx.object
assert bpy.ops.flow_hair.action(action='BUILD')=={'FINISHED'}
p=ctx.scene.flow_hair
spec=json.loads(p.recipe.as_string())
assert bpy.ops.flow_hair.action(action='RECIPE')=={'FINISHED'}
assert spec==json.loads(p.recipe.as_string()) and source.type=='CURVE'
p.image=bpy.data.images.new('Reference',width=64,height=32)
assert bpy.ops.flow_hair.action(action='IMAGE')=={'FINISHED'}
assert ctx.object.type=='EMPTY' and ctx.object.hide_render and ctx.object.data==p.image
sample=json.loads((Path(fh.__file__).parent/'example.json').read_text(encoding='utf8'))
take, report=fh.build(ctx,sample)
assert len(report)==3
ctx.view_layer.objects.active=take.objects[0]
assert bpy.ops.flow_hair.action(action='RESTORE')=={'FINISHED'}
assert ctx.object.type=='CURVE' and p.width==sample['guides'][0]['settings']['width']
assert bpy.ops.flow_hair.action(action='BUILD')=={'FINISHED'}
assert len(json.loads(p.recipe.as_string())['guides'])==1
fh.unregister()
assert not hasattr(ctx.scene,'flow_hair')
print('PASS: free, contact, +60 mm, front/back, miss, edge, rollback, guide, recipe, reference, example')
print('Measured bearing points:', base['bearing'], raised['bearing'])
