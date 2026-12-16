"""多单品重叠遮挡与脱下重算可逆性验证。"""

from __future__ import annotations

from typing import Any


class MaskTopologyError(ValueError):
    """遮罩拓扑 ID、底身总面数或面号越界错误。"""


def compose_visible_triangles(
    *,
    expected_topology_id: str,
    base_triangle_count: int,
    masks: list[dict[str, Any]],
) -> dict[str, Any]:
    """根据当前已装备的遮罩集合从完整底身重算隐藏并集与剩余可见面。"""
    if base_triangle_count < 0:
        raise MaskTopologyError(f"非法底身三角面数: {base_triangle_count}")

    hidden_union: set[int] = set()
    for i, mask in enumerate(masks):
        topo = str(mask.get("topology_id", ""))
        if topo != expected_topology_id:
            raise MaskTopologyError(
                f"masks[{i}] topology_id 不匹配: '{topo}' != '{expected_topology_id}'"
            )
        m_base = mask.get("base_triangle_count")
        if type(m_base) is not int or not isinstance(mask.get("hidden_triangles"), list):
            raise MaskTopologyError("Incomplete triangle mask")
        if m_base != base_triangle_count:
            raise MaskTopologyError(
                f"masks[{i}] base_triangle_count 不匹配: {m_base} != {base_triangle_count}"
            )
        for tri_idx in mask.get("hidden_triangles", []):
            if type(tri_idx) is not int:
                raise MaskTopologyError("Expected an integer triangle index")
            idx = tri_idx
            if idx < 0 or idx >= base_triangle_count:
                raise MaskTopologyError(
                    f"masks[{i}] 隐藏面号越界: {idx} (base_triangle_count={base_triangle_count})"
                )
            hidden_union.add(idx)

    hidden_sorted = sorted(hidden_union)
    visible_sorted = [t for t in range(base_triangle_count) if t not in hidden_union]
    return {
        "topology_id": expected_topology_id,
        "base_triangle_count": base_triangle_count,
        "hidden_triangles": hidden_sorted,
        "visible_triangles": visible_sorted,
        "hidden_count": len(hidden_sorted),
        "visible_count": len(visible_sorted),
    }
