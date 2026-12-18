"""合成编辑态和预览参考，除数学量外还核对失败路径与预览恢复。"""
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from vroid_mcp.garments.pose_capture import Pose, capture
from vroid_mcp.garments.pose_fit import analyze, REGIONS
from vroid_mcp.server import create_server
from vroid_mcp.wear_fit import Surface


def matrix(x=0, y=0, z=0):
    return [[1,0,0,x], [0,1,0,y], [0,0,1,z], [0,0,0,1]]


def reference(frame=1):
    landmarks = {'C_Hips': (0,1), 'C_Spine': (0,1.06), 'C_Neck': (0,1.4)}
    for side, sign in [('L',-1),('R',1)]:
        for joint, x in [('UpperArm',.12), ('LowerArm',.32), ('Hand',.54)]:
            landmarks[side+'_'+joint] = (x*sign,1.35)
    bones = [dict(name='J_Bip_'+name, id=i, world_matrix=matrix(*p))
             for i, (name,p) in enumerate(landmarks.items())]

    def mesh(name, points, triangles):
        n = len(points)
        return dict(name=name, world_matrix=matrix(), positions=points,
                    source_positions=deepcopy(points), triangles=triangles,
                    normals=[[0,0,1]]*n, uv0=[[i/n,0] for i in range(n)],
                    weights=[dict(indices=[0,0,0,0], weights=[1,0,0,0]) for _ in points],
                    bone_ids=list(range(len(bones))), bindposes=[matrix() for _ in bones])

    def plane(name, z):
        return mesh(name, [[-1,0,z],[1,0,z],[1,2,z],[-1,2,z]], [0,1,2,0,2,3])

    points = []
    for x,y in [(-.13,1.38),(-.13,1.30),(-.52,1.35),(.13,1.38),(.13,1.30),(.52,1.35),
                (.09,1.09),(.09,.91)]:
        points.extend([[x,y,.01],[x+.004,y,.01],[x,y+.004,.01]])
    top = mesh('top',points,list(range(len(points))))
    top['weights'][-1]['indices'][0] = 3
    if frame > 1:
        # 抬袖后同一顶点移至另一高度。被跟踪的顶点编号保持不变。
        top['positions'][6] = [-.1,1.5,-.004]
        top['positions'][-1][-1] = .002
    return dict(schema='vroid-wear-reference-v1', wear_token='session', item_id='item',
                frame=frame, bones=bones, pose_source='native_edit' if frame==1 else 'native_preview',
                selected_preview_clip=None if frame==1 else dict(id='0x1',name='walk'),
                base_body_occlusion=dict(hidden_vertex_count=0,hidden_original_vertex_indices=[]),
                body=plane('Body',0), base_meshes=[plane('Body',0)], garments=[top,plane('pants',.005)])


def save(lab, refs):
    folder = lab/'saves'
    folder.mkdir(exist_ok=True)
    names = []
    for i,data in enumerate(refs):
        name = str(i)+'.json'
        (folder/name).write_text(json.dumps(data),encoding='utf8')
        names.append(name)
    return names


def test_measurements_contacts_and_native_indices(tmp_path):
    a, b = reference(), reference(2)
    b['garments'].reverse()
    refs = save(tmp_path,[a,b])
    result = analyze(tmp_path,refs,['top'],'pants')
    assert not result['collision_free_certified'] and not result['model_modified']
    regions = result['regions']
    assert set(regions)==set(REGIONS)
    assert all(row['candidates']==3 for row in regions.values())
    cuff = regions['cuff_L']
    assert cuff['worst_pose']['Body']==1
    assert cuff['profiles'][1]['axis']=='wrist_toward_hand'
    assert cuff['profiles'][1]['radius_p95_mm_delta']>100
    assert regions['waist']['profiles'][1]['axial_median_mm_delta']==0
    assert cuff['poses'][0]['Body']['min_mm']==10
    after = cuff['poses'][1]['Body']
    assert after['crossing_edges']==after['crossing_delta']==2
    assert len(after['crossings'])==2
    assert all(x['world_m'][2]==0 and x['target_triangle'] in (0,1) for x in after['crossings'])
    assert after['inward_candidates']==1 and after['worst_inward']['projection_mm']==-4
    assert after['closest']['vertex']==6 and after['min_mm']==4
    assert regions['cuff_R']['poses'][1]['Body']['crossing_edges']==0
    hem = regions['hem']
    assert 'arm_weight_on_torso' in hem['review']
    assert hem['poses'][1]['Body']['near_samples']==1
    assert hem['poses'][1]['pants']['crossing_edges']==2
    assert hem['poses'][1]['Body']['crossing_edges']==0
    assert 'pants' not in cuff['poses'][1]


def test_transform_and_missing_coverage(tmp_path):
    a,b = reference(),reference(2)
    for d in (a,b):
        for mesh in [*d['base_meshes'],d['body'],*d['garments']]:
            mesh['world_matrix'] = matrix(3,4,5)
        for bone in d['bones']:
            m=bone['world_matrix']
            bone['world_matrix'] = matrix(3+m[0][3],4+m[1][3],5)
        d['garments'][0]['triangles']=[6,7,8]
    data=analyze(tmp_path,save(tmp_path,[a,b]),['top'])
    assert data['regions']['hem']['status']=='not_sampled'
    assert data['regions']['cuff_L']['poses'][1]['Body']['min_mm']==4


@pytest.mark.parametrize('change',[
    lambda d:d.update(item_id='another'),
    lambda d:d.update(wear_token='stale'),
    lambda d:d.update(pose_source='native_edit'),
    lambda d:d.update(frame=1),
    lambda d:d.update(base_meshes=[]),
    lambda d:d['base_body_occlusion'].update(hidden_vertex_count=5),
    lambda d:d['garments'][0]['triangles'].reverse(),
    lambda d:d['garments'][0]['uv0'].reverse(),
    lambda d:d['garments'][0]['source_positions'][0].reverse(),
    lambda d:d['garments'][0]['weights'][0].update(indices=[1,0,0,0]),
    lambda d:d['garments'][0]['positions'][0].__setitem__(0,float('nan')),
    lambda d:d['base_meshes'][0].update(triangles=[0,0,0]),
])
def test_reject_mismatched_references(tmp_path,change):
    refs=[reference(),reference(2),reference(3)]
    change(refs[-1])
    with pytest.raises(ValueError):
        analyze(tmp_path,save(tmp_path,refs),['top'])


def test_mcp_offline_and_confinement(tmp_path):
    refs=save(tmp_path,[reference(),reference(2)])
    async def exercise():
        server=create_server(tmp_path,'F00')
        args=dict(references=refs,mesh_names=['top'],sample_limit=16)
        response=await server.call_tool('analyze_wear_pose_fit',args)
        data=json.loads(response[0].text)
        path=Path(data['report_path'])
        assert path.parent==tmp_path/'saves'
        assert hashlib.sha256(path.read_bytes()).hexdigest()==data['report_sha256']
        assert data['regions']['cuff_L']['worst']['Body']['crossing_edges']==2
        with pytest.raises(Exception, match='BATCH_TOOL_UNAVAILABLE'):
            await server.call_tool('run_batch',dict(operations=[dict(tool='capture_wear_pose_fit',args={})]))
    asyncio.run(exercise())
    for bad in (['../1.json','2.json'],refs[::-1],refs[:1],refs[:1]*2):
        with pytest.raises(ValueError):
            analyze(tmp_path,bad,['top'])
    with pytest.raises(ValueError):
        analyze(tmp_path,refs,['top'],'top')


def test_nearest_retains_original_distance():
    tree=Surface([[(0,0,10),(1,0,10),(0,1,10)],[(0,0,1),(1,0,1),(0,1,1)]])
    p=(.25,.25,2.)
    distance,face,point=tree.nearest(p)
    assert distance==tree.distance(p)==1 and face==1 and point==(.25,.25,1.)


class Copy:
    mode='copy'
    dead=uncertain=False
    def __init__(self,lab,fail=None):
        self.lab,self.fail=lab,fail
        self.playing,self.clip=False,None
        self.calls=[]

    async def wear_status(self):
        return dict(wear_token='session',active=True,animation_playing=self.playing,
                    selected_preview_clip=self.clip)

    async def wear_preview_clips(self,token):
        return dict(clips=[dict(id='0x1',duration_seconds=1)])

    async def wear_edit(self,op,kw):
        self.playing=kw['playing']
        self.calls.append(self.playing)
        return await self.wear_status()

    async def select_wear_preview_clip(self,token,clip):
        self.clip=clip
        self.calls.append(clip)

    async def hold_wear_preview_pose(self,token,clip,seconds):
        return dict(clip_id=clip,clip_time=seconds)

    async def capture_wear_reference(self,token,item,names,preview,include,base):
        assert include and base==['Body']
        if preview and self.fail:
            self.uncertain=self.fail=='timeout'
            raise RuntimeError(self.fail)
        frame=1+int(preview)
        path=self.lab/'saves'/f'{frame-1}.json'
        return dict(path=str(path),frame=frame,sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def perform(runtime,seconds=.5):
    return asyncio.run(capture(runtime,runtime.lab,'session','item',['top'],
                               [Pose(clip_id='0x1',seconds=seconds)],None,16,3.))


def test_capture_and_cleanup(tmp_path,monkeypatch):
    monkeypatch.setattr(asyncio,'sleep',AsyncMock())
    save(tmp_path,[reference(),reference(2)])
    runtime=Copy(tmp_path)
    assert perform(runtime)['preview_restored']
    assert runtime.calls==[True,False,'0x1',True,False,None]
    for failure in ('invalid','timeout'):
        runtime=Copy(tmp_path,failure)
        with pytest.raises(RuntimeError,match=failure):
            perform(runtime)
        assert runtime.calls==([True,False,'0x1',True] if runtime.uncertain else [True,False,'0x1',True,False,None])


def test_reject_unsafe_capture(tmp_path):
    runtime=Copy(tmp_path)
    with pytest.raises(ValueError):
        perform(runtime,1.1)
    runtime.playing=True
    with pytest.raises(ValueError):
        perform(runtime)
    runtime.mode='attached'
    with pytest.raises(ValueError):
        perform(runtime)
    assert not runtime.calls
