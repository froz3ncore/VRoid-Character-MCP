# SPDX-License-Identifier: GPL-3.0-or-later
"""Flow Hair. Standalone Blender add-on. See NOTICE and COPYING."""

bl_info = {
    "name": "Flow Hair • 头发制作",
    "author": "VRoid Character MCP contributors, using Lynays/tressform",
    "version": (0, 1, 0),
    "blender": (4, 3, 0),
    "location": "3D View > Sidebar > Flow Hair",
    "category": "Object",
}

import json
import math
import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty, PointerProperty
from mathutils import Vector
from mathutils.geometry import interpolate_bezier

from .author import build, settings, FIELDS


def mesh_only(self, obj):
    return obj.type == 'MESH'


def scalar(key, name):
    v, lo, hi = FIELDS[key]
    prop = IntProperty if type(v)==int else FloatProperty
    return prop(name=name, default=v, min=lo, max=hi)


class FlowHairSettings(bpy.types.PropertyGroup):
    body: PointerProperty(name="身体 / 衣物", type=bpy.types.Object, poll=mesh_only)
    clothing: PointerProperty(name="附加支撑集合", type=bpy.types.Collection)
    material: PointerProperty(name="发材质", type=bpy.types.Material)
    image: PointerProperty(name="参考图", type=bpy.types.Image)
    image_height: FloatProperty(name="参考高度 mm", min=1, max=10000, default=750)
    recipe: PointerProperty(name="JSON 配方", type=bpy.types.Text)
    side: EnumProperty(name="走向", items=[('BACK','后背 +Y',''), ('FRONT','胸前 −Y','')])
    width: scalar('width','总宽 mm')
    ridge: scalar('ridge','发脊 mm')
    wave: scalar('wave','横向波幅 mm')
    cycles: scalar('cycles','周期')
    phase: scalar('phase','相位 °')
    roll: scalar('roll','末端扭转 °')
    fork: scalar('fork','分叉位置 · 0 关闭')
    spread: scalar('spread','分叉展开 mm')
    gap: scalar('gap','支撑余量 mm')
    blend: scalar('blend','过渡长度 mm')
    rows: scalar('rows','纵向段数')


def guide_items(obj, cfg, mm):
    for i, spline in enumerate(obj.data.splines):
        if spline.use_cyclic_u or spline.type not in {'BEZIER','POLY'}:
            raise ValueError('Use an open Bezier or Poly spline, ordered root to tip')
        if spline.type=='BEZIER':
            control=spline.bezier_points
            points=[]
            for a,b in zip(control,control[1:]):
                seg=interpolate_bezier(a.co,a.handle_right,b.handle_left,b.co,13)
                points.extend(seg[:-1])
            points.append(control[-1].co)
        else:
            points=[p.co.xyz for p in spline.points]
        yield dict(name=f'{obj.name} · {i+1}',settings=cfg,
                   points=[list((obj.matrix_world @ p)*mm) for p in points])


def inputs(context, p):
    cfg={key:getattr(p,key) for key in (*FIELDS,'side')}
    curves=sorted((o for o in context.selected_objects if o.type=='CURVE'),key=lambda o:o.name)
    mm=context.scene.unit_settings.scale_length*1000
    return dict(version=1,guides=[g for ob in curves for g in guide_items(ob,cfg,mm)])


def generate(context, p, recipe):
    objects=[p.body] if p.body else []
    if p.clothing:
        objects.extend(o for o in p.clothing.all_objects if o.type=='MESH')
    col, report = build(context,recipe,objects,p.material)
    text=bpy.data.texts.new('Flow Hair.json')
    text.write(json.dumps(recipe, ensure_ascii=False, indent=2))
    p.recipe=text
    log=bpy.data.texts.new('Flow Hair report.json')
    log.write(json.dumps(report,ensure_ascii=False,indent=2))
    return col, report


def restore_guide(context, p):
    obj=context.active_object
    if obj is None or 'flow_guide' not in obj:
        raise ValueError('Select one generated Flow Hair sheet')
    item=json.loads(obj['flow_guide'])
    cfg=settings(item.get('settings',{}))
    mm=context.scene.unit_settings.scale_length*1000
    points=[Vector(v)/mm for v in item['points']]
    if not 2<=len(points)<=4096 or any(len(v)!=3 for v in points):
        raise ValueError('Invalid stored guide')
    curve=bpy.data.curves.new('Flow • Restored','CURVE')
    curve.dimensions='3D'
    spline=curve.splines.new('POLY')
    spline.points.add(len(points)-1)
    for bp,point in zip(spline.points,points):
        bp.co=(*point,1)
    guide=bpy.data.objects.new(obj.name+' • Guide',curve)
    context.scene.collection.objects.link(guide)
    guide.show_in_front=True
    for other in context.selected_objects:
        other.select_set(False)
    guide.select_set(True)
    context.view_layer.objects.active=guide
    for key,value in cfg.items():
        setattr(p,key,value)
    p.material=obj.active_material


class FLOWHAIR_OT_action(bpy.types.Operator):
    bl_idname = "flow_hair.action"
    bl_label = "Flow Hair"
    bl_options = {'REGISTER','UNDO'}
    action: EnumProperty(items=[('GUIDE','创建引导线',''),('IMAGE','放置参考图',''),
                                ('BUILD','按曲线生成',''),('RECIPE','按配方生成',''),
                                ('RESTORE','取回原始引导线和参数','')])

    @classmethod
    def poll(cls, context):
        return context.mode=='OBJECT'

    def execute(self, context):
        p=context.scene.flow_hair
        try:
            if self.action=='RESTORE':
                restore_guide(context,p)
                return {'FINISHED'}
            if self.action in {'GUIDE','IMAGE'}:
                mm=context.scene.unit_settings.scale_length*1000
                if self.action=='IMAGE':
                    if not p.image or min(p.image.size)<=0:
                        raise ValueError('Choose a loaded reference image')
                    ob=bpy.data.objects.new('Flow • Reference',None)
                    ob.empty_display_type='IMAGE'
                    ob.data=p.image
                    ob.rotation_euler.x=math.pi/2
                    ob.empty_display_size=p.image_height*max(p.image.size)/p.image.size[1]/mm
                    ob.empty_image_depth='BACK'
                    ob.hide_render=True
                else:
                    curve=bpy.data.curves.new('Flow • Guide','CURVE')
                    curve.dimensions='3D'
                    spline=curve.splines.new('BEZIER')
                    spline.bezier_points.add(4)
                    for i,bp in enumerate(spline.bezier_points):
                        bp.co=(0,0,-100*i/mm)
                        bp.handle_left_type=bp.handle_right_type='AUTO'
                    ob=bpy.data.objects.new('Flow • Guide',curve)
                    ob.show_in_front=True
                context.scene.collection.objects.link(ob)
                ob.location=context.scene.cursor.location
                for other in context.selected_objects:
                    other.select_set(False)
                ob.select_set(True)
                context.view_layer.objects.active=ob
                return {'FINISHED'}
            if self.action=='RECIPE':
                if not p.recipe:
                    raise ValueError('Choose a JSON text block')
                recipe=json.loads(p.recipe.as_string())
            else:
                recipe=inputs(context,p)
                if not recipe['guides']:
                    raise ValueError('Select at least one open guide curve')
            col,report=generate(context,p,recipe)
            peak=max(r['contact']['max_mm'] for r in report)
            self.report({'INFO'},f'{col.name} · {len(report)} 张发片 · 支撑位移 {peak:.1f} mm')
            return {'FINISHED'}
        except (ValueError,TypeError,KeyError,IndexError,RuntimeError,OverflowError) as exc:
            self.report({'ERROR'},str(exc))
            return {'CANCELLED'}


class FLOWHAIR_PT_panel(bpy.types.Panel):
    bl_label="Flow Hair · 发片制作"
    bl_idname="FLOWHAIR_PT_panel"
    bl_space_type='VIEW_3D'
    bl_region_type='UI'
    bl_category='Flow Hair'

    def draw(self,context):
        p=context.scene.flow_hair
        layout=self.layout
        box=layout.box()
        box.template_ID(p,'image',open='image.open')
        box.prop(p,'image_height')
        box.operator('flow_hair.action',text='在游标处放置正视参考图').action='IMAGE'
        layout.operator('flow_hair.action',text='从游标向下创建引导线').action='GUIDE'
        layout.operator('flow_hair.action',text='从发片取回生成时的引导线').action='RESTORE'
        layout.label(text='先编辑曲线，再回到物体模式')
        for key in ('material','side','body','clothing'):
            layout.prop(p,key)
        if not p.body and not p.clothing:
            layout.label(text='未选支撑 · 自由垂落',icon='INFO')
        else:
            layout.prop(p,'gap')
            layout.prop(p,'blend')
        box=layout.box()
        for key in ('width','ridge','wave','cycles','phase','roll','fork','spread','rows'):
            box.prop(p,key)
        layout.operator('flow_hair.action',text='从选中曲线生成新集合',icon='MOD_SUBSURF').action='BUILD'
        layout.template_ID(p,'recipe',open='text.open')
        layout.operator('flow_hair.action',text='按 JSON 配方生成新集合').action='RECIPE'


CLASSES=(FlowHairSettings,FLOWHAIR_OT_action,FLOWHAIR_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.flow_hair=PointerProperty(type=FlowHairSettings)


def unregister():
    del bpy.types.Scene.flow_hair
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
