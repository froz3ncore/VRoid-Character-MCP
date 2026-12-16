"""纯 Python GLB / VRM 1.0 二进制读取与严谨越界校验工具。"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


_COMPONENT_DTYPES: dict[int, str] = {
    5120: "<i1",
    5121: "<u1",
    5122: "<i2",
    5123: "<u2",
    5125: "<u4",
    5126: "<f4",
}

_TYPE_DIMS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


class GlbFormatError(ValueError):
    """可定位的 GLB / VRM 结构错误。"""

    def __init__(self, message: str, *, source: str = "", location: str = "") -> None:
        self.source = source
        self.location = location
        prefix = f"[{source}" + (f" @ {location}] " if location else "] ") if source else ""
        super().__init__(prefix + message)


@dataclass(frozen=True)
class GlbData:
    path: Path
    sha256: str
    gltf: dict[str, Any]
    binary: bytes

    def buffer_view_bytes(self, accessor: dict[str, Any], location: str = "") -> bytes:
        views = self.gltf.get("bufferViews", [])
        bv_idx = accessor.get("bufferView")
        if not isinstance(bv_idx, int) or not (0 <= bv_idx < len(views)):
            raise GlbFormatError(
                f"无效的 bufferView 索引: {bv_idx}",
                source=str(self.path),
                location=location,
            )
        bv = views[bv_idx]
        byte_offset = int(bv.get("byteOffset", 0))
        byte_length = int(bv.get("byteLength", 0))
        if byte_offset < 0 or byte_length <= 0 or byte_offset + byte_length > len(self.binary):
            raise GlbFormatError(
                f"bufferView[{bv_idx}] 越界: offset={byte_offset}, len={byte_length}, bin={len(self.binary)}",
                source=str(self.path),
                location=location,
            )
        return self.binary[byte_offset : byte_offset + byte_length]

    def read_accessor(self, accessor_idx: int, location: str = "") -> np.ndarray:
        accessors = self.gltf.get("accessors", [])
        if not isinstance(accessor_idx, int) or not (0 <= accessor_idx < len(accessors)):
            raise GlbFormatError(
                f"无效的 accessor 索引: {accessor_idx}",
                source=str(self.path),
                location=location,
            )
        acc = accessors[accessor_idx]
        comp_type = acc.get("componentType")
        acc_type = acc.get("type")
        count = acc.get("count")
        if comp_type not in _COMPONENT_DTYPES or acc_type not in _TYPE_DIMS:
            raise GlbFormatError(
                f"不支持的 accessor 类型: componentType={comp_type}, type={acc_type}",
                source=str(self.path),
                location=location,
            )
        if 'sparse' in acc:
            raise GlbFormatError("Sparse garment accessors are unsupported")
        if type(count) is not int or not 0 <= count <= 2_000_000:
            raise GlbFormatError(
                f"无效的 accessor count: {count}",
                source=str(self.path),
                location=location,
            )
        dim = _TYPE_DIMS[acc_type]
        if count == 0:
            return np.zeros((0, dim), dtype=np.dtype(_COMPONENT_DTYPES[comp_type]))

        if "bufferView" not in acc:
            # GLTF 允许无 bufferView 的零填充 accessor
            return np.zeros((count, dim), dtype=np.dtype(_COMPONENT_DTYPES[comp_type]))

        views = self.gltf.get("bufferViews", [])
        bv = views[acc["bufferView"]]
        raw = self.buffer_view_bytes(acc, location=location)
        acc_offset = int(acc.get("byteOffset", 0))
        dtype = np.dtype(_COMPONENT_DTYPES[comp_type])
        elem_bytes = dtype.itemsize * dim
        stride = int(bv.get("byteStride", elem_bytes))
        if stride < elem_bytes:
            raise GlbFormatError(
                f"byteStride({stride}) 小于元素字节数({elem_bytes})",
                source=str(self.path),
                location=location,
            )
        needed = acc_offset + (count - 1) * stride + elem_bytes
        if acc_offset < 0 or needed > len(raw):
            raise GlbFormatError(
                f"accessor[{accessor_idx}] 越界: needed={needed}, view_len={len(raw)}",
                source=str(self.path),
                location=location,
            )
        if stride == elem_bytes:
            arr = np.frombuffer(raw, dtype=dtype, count=count * dim, offset=acc_offset).reshape(
                count, dim
            )
            return arr.copy()
        out = np.empty((count, dim), dtype=dtype)
        for i in range(count):
            start = acc_offset + i * stride
            out[i] = np.frombuffer(raw, dtype=dtype, count=dim, offset=start)
        return out

    def image_sha256_prefix(self, image_idx: int) -> str:
        images = self.gltf.get("images", [])
        if not (0 <= image_idx < len(images)):
            return ""
        img = images[image_idx]
        if "bufferView" in img:
            bv = self.gltf.get("bufferViews", [])[img["bufferView"]]
            s = int(bv.get("byteOffset", 0))
            l = int(bv.get("byteLength", 0))
            return hashlib.sha256(self.binary[s : s + l]).hexdigest()[:12]
        return ""


def sha256_prefix(data: bytes, length: int = 12) -> str:
    return hashlib.sha256(data).hexdigest()[:length]


def read_glb(path: str | Path) -> GlbData:
    p = Path(path)
    if p.is_file() and p.stat().st_size > 256 * 1024 * 1024:
        raise GlbFormatError("VRM exceeds 256 MiB")
    if not p.is_file():
        raise GlbFormatError("VRM 文件不存在", source=str(p), location="file")
    raw = p.read_bytes()
    if len(raw) < 28:
        raise GlbFormatError(f"文件长度过短 ({len(raw)} 字节)", source=str(p), location="header")
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2:
        raise GlbFormatError(
            f"非法 GLB 文件头: magic={magic!r}, version={version}",
            source=str(p),
            location="header",
        )
    if total_len != len(raw):
        raise GlbFormatError(
            f"GLB 总长度不一致: header={total_len}, actual={len(raw)}",
            source=str(p),
            location="header",
        )

    offset = 12
    json_bytes: bytes | None = None
    bin_bytes = b""
    while offset < len(raw):
        if offset + 8 > len(raw):
            raise GlbFormatError("GLB chunk 头截断", source=str(p), location=f"offset:{offset}")
        chunk_len, chunk_type = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        if offset + chunk_len > len(raw):
            raise GlbFormatError(
                f"GLB chunk 长度越界: type={chunk_type!r}, len={chunk_len}",
                source=str(p),
                location=f"offset:{offset}",
            )
        payload = raw[offset : offset + chunk_len]
        offset += chunk_len
        if chunk_type == b"JSON" and json_bytes is None:
            json_bytes = payload
        elif chunk_type == b"BIN\x00" and not bin_bytes:
            bin_bytes = payload

    if json_bytes is None:
        raise GlbFormatError("缺少 JSON chunk", source=str(p), location="chunks")
    try:
        gltf = json.loads(json_bytes.decode("utf-8"))
    except Exception as exc:
        raise GlbFormatError(f"JSON 解析失败: {exc}", source=str(p), location="JSON") from exc

    for node in gltf.get("nodes", []):
        for key in ("translation", "rotation", "scale", "matrix"):
            if key in node and not np.isfinite(node[key]).all():
                raise GlbFormatError("Invalid transform")
    # 先核对容器、引用与树结构，防止恶意父链导致遍历不终止。
    from ..vrm_export import validate_vrm
    digest = validate_vrm(p)["sha256"]
    if hashlib.sha256(raw).hexdigest() != digest:
        raise GlbFormatError("VRM changed during read")
    parents = {}
    for index, node in enumerate(gltf["nodes"]):
        for child in node.get("children", []):
            if child in parents:
                raise GlbFormatError("Ambiguous node parent")
            parents[child] = index
    checked = set()
    for child in parents:
        path_nodes = set()
        while child in parents and child not in checked:
            if child in path_nodes:
                raise GlbFormatError("Cyclic node hierarchy")
            path_nodes.add(child)
            child = parents[child]
        checked.update(path_nodes)
    for mesh in gltf["meshes"]:
        for prim in mesh["primitives"]:
            if prim.get("mode", 4) != 4:
                raise GlbFormatError("Expected triangle primitives")
            if "indices" in prim:
                idx = gltf["accessors"][prim["indices"]]
                if idx["componentType"] not in (5121, 5123, 5125) or idx["type"] != "SCALAR":
                    raise GlbFormatError("Invalid triangle indices")
    return GlbData(
        path=p,
        sha256=digest,
        gltf=gltf,
        binary=bin_bytes,
    )
