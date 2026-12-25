"""Portable unit tests for Direct XWear material extraction and stripping."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

import pytest

ADDON_PATH = Path(__file__).resolve().parents[1] / "pipeline/blender-addons/vroid_xwear_direct/__init__.py"


class _FakeLink:
    def __init__(self, from_node, socket_name="Color"):
        self.from_node = from_node
        self.from_socket = types.SimpleNamespace(name=socket_name)


class _FakeSocket:
    def __init__(self, name, default_value=None, link=None):
        self.name = name
        self.default_value = default_value
        self.links = [link] if link is not None else []

    @property
    def is_linked(self):
        return bool(self.links)


class _FakeImage:
    def __init__(self, name, data=b"\x89PNG\r\n\x1a\nfake"):
        self.name = name
        self.source = "FILE"
        self.is_dirty = False
        self.colorspace_settings = types.SimpleNamespace(name="sRGB")
        self.size = (4, 4)
        self.packed_file = types.SimpleNamespace(data=data)
        self.filepath = ""
        self.library = None


class _FakeNode:
    def __init__(self, node_type, inputs=None, *, is_active_output=False, image=None,
                 extension="REPEAT", projection="FLAT", node_tree=None):
        self.type = node_type
        self.inputs = inputs or {}
        self.is_active_output = is_active_output
        self.image = image
        self.extension = extension
        self.projection = projection
        self.node_tree = node_tree


class _FakeInputs(dict):
    def __iter__(self):
        return iter(self.values())


class _FakeMaterial:
    def __init__(self, name, *, nodes=None, mtoon1=None, use_nodes=True, diffuse=(0.8, 0.7, 0.6, 1.0)):
        self.name = name
        self.use_nodes = use_nodes
        self.diffuse_color = diffuse
        self.node_tree = types.SimpleNamespace(nodes=nodes or [])
        if mtoon1 is not None:
            self.vrm_addon_extension = types.SimpleNamespace(mtoon1=mtoon1)

    def __contains__(self, key):
        return False


def _load_addon(monkeypatch):
    class _Operator:
        pass

    class _ExportHelper:
        pass

    fake_bpy = types.ModuleType("bpy")
    fake_bpy.types = types.SimpleNamespace(Operator=_Operator)
    fake_props = types.ModuleType("bpy.props")
    fake_props.BoolProperty = lambda **kw: kw
    fake_props.StringProperty = lambda **kw: kw
    fake_props.EnumProperty = lambda **kw: kw
    fake_bpy.props = fake_props
    fake_bpy.path = types.SimpleNamespace(abspath=lambda p, library=None: p)
    fake_mathutils = types.ModuleType("mathutils")
    fake_mathutils.Matrix = lambda rows=None: rows
    fake_mathutils.Vector = lambda vals: vals
    fake_extras = types.ModuleType("bpy_extras")
    fake_io = types.ModuleType("bpy_extras.io_utils")
    fake_io.ExportHelper = _ExportHelper
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "bpy.props", fake_props)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)
    monkeypatch.setitem(sys.modules, "bpy_extras", fake_extras)
    monkeypatch.setitem(sys.modules, "bpy_extras.io_utils", fake_io)
    spec = importlib.util.spec_from_file_location("xwear_direct_test_mod", ADDON_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tex_slot(img):
    return types.SimpleNamespace(index=types.SimpleNamespace(source=img))


def _mtoon1_ext(base_img=None, shade_img=None, normal_img=None, emissive_img=None,
                alpha_mode="OPAQUE", base_factor=(1.0, 1.0, 1.0, 1.0)):
    return types.SimpleNamespace(
        enabled=True,
        alpha_mode=alpha_mode,
        pbr_metallic_roughness=types.SimpleNamespace(
            base_color_factor=base_factor,
            base_color_texture=_tex_slot(base_img),
            metallic_roughness_texture=_tex_slot(None),
        ),
        shade_multiply_texture=_tex_slot(shade_img),
        normal_texture=_tex_slot(normal_img),
        emissive_texture=_tex_slot(emissive_img),
        shading_shift_texture=_tex_slot(None),
        matcap_texture=_tex_slot(None),
        rim_multiply_texture=_tex_slot(None),
        outline_width_multiply_texture=_tex_slot(None),
    )


def _principled_mat(name, *, base_img=None, normal_link=None, roughness_link=None, alpha=1.0):
    tex = _FakeNode("TEX_IMAGE", _FakeInputs({"Vector": _FakeSocket("Vector")}), image=base_img) if base_img else None
    inputs = _FakeInputs({
        "Alpha": _FakeSocket("Alpha", default_value=alpha),
        "Base Color": _FakeSocket("Base Color", default_value=(0.5, 0.4, 0.3, 1.0),
                                  link=_FakeLink(tex) if tex else None),
        "Normal": _FakeSocket("Normal", link=normal_link),
        "Emission Color": _FakeSocket("Emission Color"),
        "Roughness": _FakeSocket("Roughness", default_value=0.5, link=roughness_link),
        "Metallic": _FakeSocket("Metallic", default_value=0.0),
    })
    bsdf = _FakeNode("BSDF_PRINCIPLED", inputs)
    output = _FakeNode("OUTPUT_MATERIAL", _FakeInputs({"Surface": _FakeSocket("Surface", link=_FakeLink(bsdf))}),
                       is_active_output=True)
    return _FakeMaterial(name, nodes=[bsdf, output])


def test_principled_strict_vs_strip_maps(monkeypatch):
    addon = _load_addon(monkeypatch)
    base_img = _FakeImage("base.png")
    normal_img = _FakeImage("nrm.png", b"\x89PNG\r\n\x1a\nnrm")
    nrm_node = _FakeNode("NORMAL_MAP", _FakeInputs({"Color": _FakeSocket("Color", link=_FakeLink(_FakeNode("TEX_IMAGE", image=normal_img)))}))
    mat = _principled_mat("Cloth", base_img=base_img, normal_link=_FakeLink(nrm_node))

    with pytest.raises(ValueError, match="Unsupported linked Normal"):
        addon.material_resource(mat, {}, {})

    warnings = []
    cache, payloads = {}, {}
    resource = addon.material_resource(mat, cache, payloads, strip_unsupported_maps=True, warnings=warnings)
    assert len(resource["referencedTextureGuids"]) == 1
    assert any("Normal" in msg for msg in warnings)

    # Empty Tripo Normal Map node remains silently accepted in strict mode.
    empty_nrm = _FakeNode("NORMAL_MAP", _FakeInputs({"Color": _FakeSocket("Color")}))
    empty_mat = _principled_mat("EmptyNrm", base_img=base_img, normal_link=_FakeLink(empty_nrm))
    w2 = []
    addon.material_resource(empty_mat, {}, {}, strip_unsupported_maps=False, warnings=w2)
    assert w2 == []


def test_mtoon1_extension_extracts_base_and_handles_aux_maps(monkeypatch):
    addon = _load_addon(monkeypatch)
    base = _FakeImage("mtoon_base.png", b"\x89PNG\r\n\x1a\nbase")
    shade = _FakeImage("mtoon_shade.png", b"\x89PNG\r\n\x1a\nshade")
    nrm = _FakeImage("mtoon_nrm.png", b"\x89PNG\r\n\x1a\nnrm")

    # Matching shade texture and no extra maps works in strict mode.
    clean = _FakeMaterial("MToonClean", mtoon1=_mtoon1_ext(base_img=base, shade_img=base))
    cache, payloads = {}, {}
    res = addon.material_resource(clean, cache, payloads)
    assert len(res["referencedTextureGuids"]) == 1 and len(payloads) == 1

    # Distinct shade / normal maps fail in strict mode, warn and strip when opted in.
    rich = _FakeMaterial("MToonRich", mtoon1=_mtoon1_ext(base_img=base, shade_img=shade, normal_img=nrm))
    with pytest.raises(ValueError, match="shade_multiply_texture|normal_texture"):
        addon.material_resource(rich, {}, {})
    warnings = []
    res_stripped = addon.material_resource(rich, {}, {}, strip_unsupported_maps=True, warnings=warnings)
    assert len(res_stripped["referencedTextureGuids"]) == 1
    assert any("shade_multiply_texture" in msg for msg in warnings)
    assert any("normal_texture" in msg for msg in warnings)

    # Transparent MToon stays rejected even when stripping auxiliary maps.
    transparent = _FakeMaterial("MToonBlend", mtoon1=_mtoon1_ext(base_img=base, alpha_mode="BLEND"))
    with pytest.raises(ValueError, match="Transparent"):
        addon.material_resource(transparent, {}, {}, strip_unsupported_maps=True, warnings=[])


def test_mtoon_node_group_and_non_mtoon_group_rejection(monkeypatch):
    addon = _load_addon(monkeypatch)
    base = _FakeImage("legacy_base.png", b"\x89PNG\r\n\x1a\nlegacy")
    nrm = _FakeImage("legacy_nrm.png", b"\x89PNG\r\n\x1a\nlegacynrm")
    tex = _FakeNode("TEX_IMAGE", _FakeInputs({"Vector": _FakeSocket("Vector")}), image=base)
    ntex = _FakeNode("TEX_IMAGE", _FakeInputs({"Vector": _FakeSocket("Vector")}), image=nrm)
    group_inputs = _FakeInputs({
        "MainTexture": _FakeSocket("MainTexture", link=_FakeLink(tex)),
        "ShadeTexture": _FakeSocket("ShadeTexture", link=_FakeLink(tex)),
        "Color": _FakeSocket("Color", default_value=(1.0, 0.9, 0.8, 1.0)),
        "NormalmapTexture": _FakeSocket("NormalmapTexture", link=_FakeLink(ntex)),
    })
    mtoon_group = _FakeNode(
        "GROUP",
        group_inputs,
        node_tree=types.SimpleNamespace(name="MToon_unversioned"),
    )
    out = _FakeNode("OUTPUT_MATERIAL", _FakeInputs({"Surface": _FakeSocket("Surface", link=_FakeLink(mtoon_group))}),
                    is_active_output=True)
    mat = _FakeMaterial("LegacyMToon", nodes=[mtoon_group, out])

    with pytest.raises(ValueError, match="NormalmapTexture"):
        addon.material_resource(mat, {}, {})

    warnings = []
    res = addon.material_resource(mat, {}, {}, strip_unsupported_maps=True, warnings=warnings)
    assert len(res["referencedTextureGuids"]) == 1
    assert any("NormalmapTexture" in msg for msg in warnings)
    color_prop = next(p for p in res["ShaderProperties"] if p["PropertyName"] == "_Color")
    assert pytest.approx(color_prop["Color"]["g"]) == 0.9

    custom_group = _FakeNode(
        "GROUP",
        _FakeInputs({"Base Color": _FakeSocket("Base Color", default_value=(1, 1, 1, 1))}),
        node_tree=types.SimpleNamespace(name="CustomStylizedShader"),
    )
    out_bad = _FakeNode(
        "OUTPUT_MATERIAL",
        _FakeInputs({"Surface": _FakeSocket("Surface", link=_FakeLink(custom_group))}),
        is_active_output=True,
    )
    with pytest.raises(ValueError, match="Only direct Principled or MToon"):
        addon.material_resource(_FakeMaterial("Custom", nodes=[custom_group, out_bad]), {}, {})
