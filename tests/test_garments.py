"""仅用合成数据回归，无需启动 Studio 或携带角色资产。"""
import hashlib
import asyncio
import io
import json
import struct

import pytest
from PIL import Image
from pydantic import ValidationError

from vroid_mcp.server import create_server
from vroid_mcp.garments.analyzer import analyze_skeleton_diff
from vroid_mcp.garments.extractor import extract_vrm_report
from vroid_mcp.garments.glb_export import extract
from vroid_mcp.garments.mask_analyzer import analyze_skin_mask
from vroid_mcp.garments.reversibility import compose_visible_triangles
from vroid_mcp.garments.outfits import Outfit, plan, run


def model(garment=False, shift=0, reverse=False, cycle=False):
    views, accessors, data = [], [], bytearray()

    def view(raw):
        data.extend(bytes(-len(data) % 4))
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(raw)))
        data.extend(raw)
        return len(views)-1

    def acc(values, dim, byte=False):
        payload = bytes(values) if byte else struct.pack('<'+'f'*len(values), *values)
        accessors.append(dict(bufferView=view(payload), componentType=5121 if byte else 5126,
                              count=len(values)//dim, type='SCALAR' if dim == 1 else 'VEC'+str(dim)))
        return len(accessors)-1

    pos = acc([0,1,0, 1,1,0, 1,2,0, 0,2,0], 3)
    uv = acc([0,0, 1,0, 1,1, 0,1], 2)
    def surface(indices, material, joint):
        return dict(attributes=dict(POSITION=pos, TEXCOORD_0=uv,
                                     JOINTS_0=acc([joint,0,0,0]*4, 4, True),
                                     WEIGHTS_0=acc([1,0,0,0]*4, 4)),
                    indices=acc(indices, 1, True), material=material)
    tri = [0,1,2] if garment else ([0,2,3,0,1,2] if reverse else [0,1,2,0,2,3])
    prims = [surface(tri, 0, 0)]
    nodes = [dict(name='Body', mesh=0, skin=0), dict(name='Hips', translation=[0,shift,0])]
    if garment:
        prims.extend([surface([0,1,2],1,1),surface([1,2,3],2,1)])
        nodes[1]['children'] = [2]
        nodes.append(dict(name='Hood'))
    if cycle:
        nodes[1]['children'] = [1]
    png = io.BytesIO()
    Image.new('RGBA',(2,2),(10,20,30,0 if garment else 255)).save(png, 'PNG')
    im = view(png.getvalue())
    doc = dict(asset=dict(version='2.0'), buffers=[dict(byteLength=len(data))],
               bufferViews=views, accessors=accessors, meshes=[dict(primitives=prims)],
               nodes=nodes, skins=[dict(joints=[1,2] if garment else [1])],
               materials=[dict(name='Body_00_SKIN', pbrMetallicRoughness=dict(baseColorTexture=dict(index=0))),
                          dict(name='Tops_00_CLOTH'),dict(name='Tops_01_CLOTH')],
               textures=[dict(source=0)], images=[dict(bufferView=im,mimeType='image/png')],
               extensions=dict(VRMC_vrm=dict(specVersion='1.0',meta=dict(name='test',authors=['test']),
                                             humanoid=dict(humanBones=dict(hips=dict(node=1))))))
    raw=json.dumps(doc).encode()
    raw+=b' '*(-len(raw)%4)
    data.extend(bytes(-len(data)%4))
    chunks=struct.pack('<I4s',len(raw),b'JSON')+raw+struct.pack('<I4s',len(data),b'BIN\0')+data
    return struct.pack('<4sII',b'glTF',2,12+len(chunks))+chunks


@pytest.fixture
def lab(tmp_path):
    folder=tmp_path/'saves'
    folder.mkdir()
    (folder/'a.vroid').write_bytes(b'test')
    (folder/'a.vrm').write_bytes(model())
    (folder/'b.vrm').write_bytes(model(True))
    return tmp_path


def test_group_compare_and_export(lab):
    a,b=lab/'saves/a.vrm',lab/'saves/b.vrm'
    r=extract_vrm_report(b)
    assert r['grouped_items']['tops']['surface_count']==2
    assert analyze_skeleton_diff(a,b)['extra_weighted_bones']==['Hood']
    b.write_bytes(model(True,shift=.05))
    assert analyze_skeleton_diff(a,b)['has_conflicts']
    assert not analyze_skeleton_diff(a,b,normalize_hips_y_offset=True)['has_conflicts']
    out=extract(lab,'b.vrm','tops','test.glb')
    blob=(lab/'saves/test.glb').read_bytes()
    assert out['bytes']==len(blob)==struct.unpack_from('<I',blob,8)[0]
    doc=json.loads(blob[20:20+struct.unpack_from('<I',blob,12)[0]])
    assert len(doc['meshes'][0]['primitives'])==2
    assert len(doc['materials'])==2 and 'images' not in doc and 'Body_00_SKIN' not in str(doc)
    assert doc['skins'][0]['joints']==[1,2] and all(a['count']==3 for a in doc['accessors'])
    with pytest.raises(FileExistsError):
        extract(lab,'b.vrm','tops','test.glb')
    with pytest.raises(ValueError):
        extract(lab,'b.vrm','tops','../test.glb')
    with pytest.raises(ValueError):
        extract(lab,'b.vrm','shoes','none.glb')
    assert not (lab/'saves/none.glb').exists()
    b.write_bytes(model(cycle=True))
    with pytest.raises(ValueError,match='Cyclic'):
        extract_vrm_report(b)


def test_mask_topology_order_and_overlap(lab):
    a,b=lab/'saves/a.vrm',lab/'saves/b.vrm'
    m=analyze_skin_mask(a,b)
    assert m['texture_diff']['alpha_hidden_pixels']==4
    assert m['mask']['hidden_triangles']==[1]
    assert analyze_skin_mask(b,a)['blocked']
    a.write_bytes(model(reverse=True))
    assert analyze_skin_mask(a,b)['topology_id']!=m['topology_id']
    def compose(*masks):
        return compose_visible_triangles(expected_topology_id=m['topology_id'],base_triangle_count=2,masks=masks)
    other=dict(m['mask'],hidden_triangles=[0,1])
    assert compose(other,m['mask'])['visible_count']==0
    assert compose(m['mask'])['visible_triangles']==[0]
    assert compose()['visible_count']==2
    for change in [dict(topology_id='wrong'),dict(hidden_triangles=[-1]),dict(hidden_triangles=[True]),
                   dict(hidden_triangles=[2]),dict(base_triangle_count=3)]:
        with pytest.raises(ValueError):
            compose(dict(other,**change))


@pytest.mark.parametrize('job',[
    {'filename':'../new.vrm'}, {'filename':'a.vrm'}, {'filename':'CON.vrm'}, {'remove':['Face']},
    {'require':['Shoes'],'forbid':['Shoes']}, {'options':{'delete_transparent':1}},
    {'baseline':'missing.vrm','slot':'tops'}, {'presets':['face/X']}, {'author':' '},
    {'height_cm':0}, {'unknown':True}])
def test_preflight(lab,job):
    with pytest.raises((ValueError,FileNotFoundError,FileExistsError,ValidationError)):
        plan(lab,'a.vroid',[Outfit(**{'filename':'new.vrm',**job})],'new.json')
    assert not (lab/'saves/new.json').exists()


class Copy:
    mode='copy'
    def __init__(self,lab,fail=''):
        self.lab,self.fail,self.opens,self.exports=lab,fail,0,0

    async def status(self):
        return dict(mode=self.mode,model_token='start',model_ready=True,lab=str(self.lab),
                    writes_blocked=False,connected=True)

    async def replace_character(self,token,discard,filename):
        assert discard and filename=='a.vroid'
        self.opens+=1
        self.parts=[dict(type='Tops',id='top')]
        return dict(model_token=str(self.opens))

    async def list_parts(self,token):
        return dict(parts=self.parts,model_token=token)

    async def remove_items(self,token,group):
        assert group=='top'
        if self.fail!='residual':
            self.parts=[]
        return dict(ok=True)

    async def parameter_call(self,name):
        return dict(live_centimeters=165)

    async def export_vrm(self,token,name,options,**kw):
        self.exports+=1
        if self.fail=='timeout':
            raise TimeoutError('pending')
        (self.lab/'saves'/name).write_bytes(model(bool(self.parts)))
        effective={} if self.fail=='settings' else options
        return dict(exported=True,model_token=token,effective=effective,
                    sha256=hashlib.sha256((self.lab/'saves'/name).read_bytes()).hexdigest())


def execute(runtime, token='start', discard=True):
    jobs=[Outfit(filename='base.vrm',remove=['Tops'],options={'delete_transparent':False}),
          Outfit(filename='top.vrm',require=['Tops'],slot='tops',baseline='base.vrm')]
    return asyncio.run(run(runtime,runtime.lab,token,'a.vroid',jobs,'report.json',discard))


def test_batch_reopens_and_checks(lab):
    runtime=Copy(lab)
    data=execute(runtime)
    assert data['ok'] and runtime.opens==runtime.exports==2
    assert data['rows'][1]['mask']['hidden_triangle_count']==1
    assert data['rows'][1]['effective']['delete_transparent'] is True
    assert data==json.loads((lab/'saves/report.json').read_text('utf-8'))
    with pytest.raises(FileExistsError):
        execute(runtime)
    with pytest.raises(ValueError):
        plan(lab,'a.vroid',[Outfit(filename='x.vrm'),Outfit(filename='X.vrm')],'test.json')


@pytest.mark.parametrize('fail',['residual','timeout','settings'])
def test_stop_without_retry(lab,fail):
    runtime=Copy(lab,fail)
    data=execute(runtime)
    assert data['ok'] is False and data['stopped_at']==0 and runtime.opens==1
    assert runtime.exports==int(fail!='residual')
    assert data['uncertain']==(fail=='timeout')
    assert json.loads((lab/'saves/report.json').read_text('utf8'))['error']


def test_reject_attached_and_stale(lab):
    runtime=Copy(lab)
    with pytest.raises(ValueError):
        execute(runtime,'stale')
    with pytest.raises(ValueError):
        execute(runtime,discard=False)
    runtime.mode='attached'
    with pytest.raises(ValueError):
        execute(runtime)
    assert runtime.opens==0


def test_offline_registry(lab):
    server=create_server(lab,'F00')
    async def exercise():
        tools={t.name:t for t in await server.list_tools()}
        assert tools['export_outfit_batch'].annotations.destructiveHint
        assert not tools['extract_vrm_garment'].annotations.readOnlyHint
        assert tools['inspect_vrm_garments'].annotations.readOnlyHint
        result=await server.call_tool('inspect_vrm_garments',{'filename':'b.vrm'})
        assert json.loads(result[0].text)['grouped_items']['tops']['surface_count']==2
        with pytest.raises(Exception,match='BATCH_TOOL_UNAVAILABLE'):
            await server.call_tool('run_batch',{'operations':[dict(tool='export_outfit_batch',args={})]})
    asyncio.run(exercise())


def test_exact_item_readback():
    from vroid_mcp.garments.outfits import verify_parts
    job = Outfit(filename='shirt.vrm', presets=['clothing/Tops/wanted.transferablegroup'])
    with pytest.raises(ValueError, match='absent_ids'):
        verify_parts([dict(type='Tops', id='old.transferablegroup')], job)
    assert verify_parts([dict(type='Tops', id='wanted.transferablegroup')], job)


def test_partial_failure_keeps_first_export(lab):
    runtime = Copy(lab)
    jobs = [Outfit(filename='first.vrm'), Outfit(filename='blocked.vrm', forbid=['Tops']),
            Outfit(filename='never.vrm')]
    report = asyncio.run(run(runtime, lab, 'start', 'a.vroid', jobs, 'partial.json', True))
    assert report['stopped_at'] == 1 and report['rows'][0]['ok'] and not report['ok']
    assert runtime.opens == 2 and runtime.exports == 1
    assert (lab/'saves/first.vrm').is_file() and not (lab/'saves/never.vrm').exists()
