"""导出静态绑定的服装 GLB，只打包所选三角面用到的顶点和图像。"""
from copy import deepcopy
import hashlib
import json
import struct

import numpy as np

from ..wear_paths import physical_directory, wear_destination, wear_input
from .extractor import extract_vrm_report
from .glb_reader import read_glb


def build(glb, report, slot):
    src = glb.gltf
    if glb.sha256 != report['sha256']:
        raise ValueError('Source changed during extraction')
    if any(d['code'] == 'MATERIAL_MERGED' and slot in d['semantics'] for d in report['diagnostics']):
        raise ValueError('Merged material cannot be separated reliably')
    doc = {'asset': {'version': '2.0', 'generator': 'VRoid Character MCP'},
           'scene': 0, 'nodes': [], 'meshes': [], 'skins': [], 'accessors': [], 'bufferViews': []}
    blob = bytearray()
    refs = {}
    extensions = set()

    def view(data):
        blob.extend(bytes(-len(blob) % 4))
        doc['bufferViews'].append(dict(buffer=0, byteOffset=len(blob), byteLength=len(data)))
        blob.extend(data)
        return len(doc['bufferViews']) - 1

    def accessor(spec, values):
        data = {k: spec[k] for k in ('componentType', 'type', 'normalized') if k in spec}
        if not np.isfinite(values).all():
            raise ValueError('Non-finite garment data')
        data.update(bufferView=view(values.tobytes()), count=len(values))
        if spec['type'] == 'VEC3':
            data.update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        doc['accessors'].append(data)
        return len(doc['accessors']) - 1

    def textures(value):
        if isinstance(value, dict):
            extensions.update(value.get('extensions', {}))
            for key, child in value.items():
                if key.endswith('Texture') and isinstance(child, dict) and 'index' in child:
                    child['index'] = resource('textures', child['index'])
                textures(child)
        elif isinstance(value, list):
            for child in value:
                textures(child)

    def resource(kind, index):
        key = kind, index
        if key in refs:
            return refs[key]
        item = deepcopy(src[kind][index])
        item.pop('extras', None)
        if kind == 'images':
            if 'uri' in item:
                raise ValueError('Only embedded images are supported')
            item['bufferView'] = view(glb.buffer_view_bytes(item))
        elif kind == 'textures':
            if item.get('extensions'):
                raise ValueError('Unsupported texture extension')
            item['source'] = resource('images', item['source'])
            if 'sampler' in item:
                item['sampler'] = resource('samplers', item['sampler'])
        elif kind == 'materials':
            textures(item)
        elif kind == 'skins' and 'inverseBindMatrices' in item:
            i = item['inverseBindMatrices']
            matrices = glb.read_accessor(i)
            if matrices.shape != (len(item['joints']), 16):
                raise ValueError('Invalid inverse bind matrices')
            item['inverseBindMatrices'] = accessor(src['accessors'][i], matrices)
        dest = doc.setdefault(kind, [])
        refs[key] = len(dest)
        dest.append(item)
        return refs[key]

    # 保留骨架节点顺序和局部变换，不携带其他网格、人物元数据、表情和动画。
    children = set()
    for n in src['nodes']:
        doc['nodes'].append({k: n[k] for k in ('name','children','translation','rotation','scale','matrix') if k in n})
        children.update(n.get('children', []))
    doc['scenes'] = [{'nodes': sorted(set(range(len(doc['nodes']))) - children)}]
    for mesh in report['mesh_nodes']:
        selected = [s for s in mesh['surfaces'] if s['semantic'] == slot]
        if not selected:
            continue
        node = doc['nodes'][mesh['node_index']]
        if mesh['skin_index'] is None:
            raise ValueError('Expected a skinned garment')
        node.update(mesh=len(doc['meshes']), skin=resource('skins', mesh['skin_index']))
        primitives = []
        for s in selected:
            p = src['meshes'][mesh['mesh_index']]['primitives'][s['surface_index']]
            if p.get('extensions') or p.get('targets'):
                raise ValueError('Unsupported garment compression or morph targets')
            attrs = p['attributes']
            if not {'JOINTS_0','WEIGHTS_0'} <= attrs.keys():
                raise ValueError('Missing skin weights')
            count = src['accessors'][attrs['POSITION']]['count']
            indices = (glb.read_accessor(p['indices']).reshape(-1) if 'indices' in p else np.arange(count))
            used, remap = np.unique(indices, return_inverse=True)
            if not len(used):
                raise ValueError('Empty garment surface')
            dest = {}
            for name, i in attrs.items():
                data = glb.read_accessor(i)
                if len(data) != count:
                    raise ValueError('Inconsistent garment vertex counts')
                dest[name] = accessor(src['accessors'][i], data[used])
            index = accessor(dict(componentType=5125, type='SCALAR'), remap.astype('<u4'))
            prim = dict(mode=4, attributes=dest, indices=index)
            if 'material' in p:
                prim['material'] = resource('materials', p['material'])
            primitives.append(prim)
        doc['meshes'].append(dict(name=slot, primitives=primitives))
    if not doc['meshes']:
        raise ValueError('No matching garment surfaces')
    if extensions:
        doc['extensionsUsed'] = sorted(extensions)
    doc['buffers'] = [dict(byteLength=len(blob))]
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    raw += b' ' * (-len(raw) % 4)
    blob.extend(bytes(-len(blob) % 4))
    chunks = struct.pack('<I4s', len(raw), b'JSON') + raw + struct.pack('<I4s', len(blob), b'BIN\0') + blob
    return struct.pack('<4sII', b'glTF', 2, len(chunks)+12) + chunks


def extract(lab, filename, slot, output, mapping=None):
    with physical_directory(lab/'saves'):
        source = wear_input(lab, filename, ('.vrm',))
        target = wear_destination(lab, output, '.glb')
        report = extract_vrm_report(source, mapping)
        payload = build(read_glb(source), report, slot)
        with target.open('xb') as out:
            out.write(payload)
        return dict(filename=output, source_sha256=report['sha256'], sha256=hashlib.sha256(payload).hexdigest(),
                    bytes=len(payload), garment=report['grouped_items'][slot],
                    warnings=report['diagnostics'], scope='Skinned GLB only. Review shared textures before distribution.')
