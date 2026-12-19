"""Hair authoring tools, plus the read-only native API introspection helpers.

Covers brush strand creation and editing, shared strand materials, colour
elements and hair bone groups.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .tool_models import HairColorChange
from .hair_flow import FlowShape

CATEGORIES = ('HairFront', 'HairBack', 'AllHair', 'HairTied', 'HairSideburns', 'HairAhoge', 'HairHanege')
ASSEMBLIES = Literal['VRoid.Studio', 'VRoidCore', 'VRoid.UI', 'UnityEngine.CoreModule', 'VRM10']
FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
HairPathCategory = Literal['HairFront', 'HairBack', 'AllHair', 'HairTied', 'HairSideburns', 'HairAhoge', 'HairHanege']
HairPathPoint = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]


def register(ready_tool, runtime, lab, read, edit):
    """Publish the hair authoring and introspection tools."""

    @ready_tool(annotations=read)
    async def list_hair_groups(expected_model: str, category: str | None = None) -> dict:
        """List exact groups, concrete type and control-point polyline statistics.

        Optional category selects one of the seven hair parts; omission scans all.
        Lengths use native control-point coordinates without guide transforms.
        They are independent of procedural Length and rendered spline length.
        """
        return await runtime.list_hair_groups(expected_model, category)

    @ready_tool(annotations=edit)
    async def set_procedural_hair(expected_model: str, category: str, scope: str,
                                  length: FiniteFloat | None = None,
                                  hair_count: PositiveInt | None = None) -> dict:
        """Set exact native procedural Length/HairCount controls within live UI ranges.

        At least one value is required. Available on the admitted pixiv-signed
        2.16.0 standalone and pixiv-signed 2.14.0 builds. The upstream 2.14.0
        descriptor and the unadmitted Steam 2.16.0 hash refuse this write.
        Existing exact native VM controls supply live ranges and setters. Other
        paths use verified native managed modifiers and static native UI bounds,
        without creating a property or JS-owned history delegate. Each scalar is
        settled and read back before the next write. Configured Length has native
        parameter units, separate from measured control-point geometry.
        """
        return await runtime.set_procedural_hair(expected_model, category, scope, length, hair_count)

    @ready_tool(annotations=edit)
    async def scale_brush_hair(expected_model: str, category: str, scope: str,
                               factor: FiniteFloat = Field(gt=0, le=10)) -> dict:
        """Scale all nonroot brush-group points about each strand's own root.

        Factor must be finite in (0,10]. Normal, UV, guide and material are preserved.
        Each moved point creates one native history command. Partial/uncertain
        receipts identify completed points; never blindly retry those operations.
        """
        return await runtime.scale_brush_hair(expected_model, category, scope, factor)

    @ready_tool(annotations=edit, copy_only=True)
    async def shape_brush_hair(
        expected_model: str, category: HairPathCategory, scope: str,
        strand_ids: list[str] = Field(min_length=1, max_length=32),
        shape: FlowShape | None = None,
        apply_preview: str | None = Field(default=None, pattern='^[0-9a-f]{64}$'),
    ) -> dict:
        """Analyze, preview or apply edits to ordered brush strand IDs from one list_hair_groups scope.

        Omit shape for turns and translation-independent shape similarity. Supply shape for a
        numeric preview. Repeat the identical request with apply_preview=preview_sha256 to write.
        start/end are arc fractions. Pin tips by default. shift_mm, total spread_mm (first to
        last) and wave_mm follow the normalized guide-local axis. stagger_deg offsets wave phase
        per strand. lift_mm follows native normals and twist_deg rotates them around the spine.
        Roots and UVs stay fixed. No mesh splitting or automatic save. Copy only. Partial or
        uncertain writes must not be retried. Inspect screenshots before judging appearance.
        """
        return await runtime.shape_brush_hair(expected_model, category, scope, strand_ids, shape, apply_preview)

    @ready_tool(annotations=edit)
    async def clone_brush_hair(expected_model: str, category: str, scope: str,
                               offset: list[FiniteFloat] = Field(min_length=3, max_length=3)) -> dict:
        """Clone a whole brush group, then offset every cloned point including roots.

        Finite XYZ offset uses native control-point coordinates, without guide or
        world conversion. Returns unique new group/strand IDs, completed native
        command calls and verified geometry counts. Merged undo-entry counts are
        unknown. Ambiguous or partial results must not be retried blindly.
        """
        return await runtime.clone_brush_hair(expected_model, category, scope, offset)

    @ready_tool(annotations=read)
    async def list_hair_nodes(category: str = 'HairFront') -> dict:
        """List the groups and strands of one hair category.

        Categories: HairFront, HairBack, AllHair, HairTied, HairSideburns, HairAhoge
        and HairHanege. A returned id is the scope for
        list_parameters(domain='hair', category=...).
        """
        return await runtime.parameter_call('list_hair_nodes', {'category': category})

    @ready_tool(annotations=read)
    async def list_hair_bone_groups(category: str = 'HairFront') -> dict:
        """List the hair physics groups.

        list_parameters(domain='hair_bones', category=...) exposes bone count, root
        rate, stiffness, gravity and radius for them.
        """
        return await runtime.parameter_call('list_hair_bone_groups', {'category': category})

    @ready_tool(annotations=edit)
    async def generate_hair_bones(expected_model: str, category: str = 'HairFront') -> dict:
        """Generate native hair bone groups from the hair_bones/generation parameters.

        Existing grouping can be replaced. Native history can undo it.
        """
        return await runtime.parameter_call('generate_hair_bones',
                                            {'expected_model': expected_model, 'category': category}, True)

    @ready_tool(annotations=edit)
    async def edit_hair_structure(expected_model: str, category: str,
                                  action: Literal['add_procedural', 'add_brush', 'remove'],
                                  node_id: str | None = None) -> dict:
        """Create or remove a hair node.

        add_procedural creates a procedural group, add_brush creates a hand-drawn
        brush group guide, and remove deletes the group or strand identified by
        node_id. Native history can undo it. Hand-drawn strand points are then edited
        with move_hair_strand_point or created with draw_hair_strand. Every group id
        is returned so a freshly added node can be found from list_hair_nodes.
        """
        return await runtime.parameter_call('edit_hair_structure',
                                            {'expected_model': expected_model, 'category': category,
                                             'action': action, 'node_id': node_id}, True)

    @ready_tool(annotations=edit, copy_only=True)
    async def draw_hair_strand(
        expected_model: str, category: HairPathCategory,
        group_id: str = Field(min_length=1, max_length=512),
        points: list[HairPathPoint] = Field(min_length=2, max_length=64),
        normals: list[HairPathPoint] | None = Field(default=None, min_length=2, max_length=64),
        width: FiniteFloat = Field(default=.06, ge=.01, le=.1),
        thickness: FiniteFloat = Field(default=.03, ge=.01, le=.1),
        name: str = Field(default='Strand', min_length=1, max_length=80),
    ) -> dict:
        """Draw one native brush strand through 2–64 root-first 3D control points.

        Uses an existing brush group ID from list_hair_nodes, in that group's local
        guide coordinates in metres. Apply a hair preset if the part is empty,
        then use edit_hair_structure(add_brush) to add a guide if needed.
        Omit normals for automatic orientation, or supply one unit XYZ vector per
        point. Width and thickness are native scale values. Returns the new ID and
        native control points after settling. One Undo removes the complete stroke.
        Available in owned pixiv standalone 2.14/2.16 copies. Does not save.
        """
        return await runtime.draw_hair_strand(expected_model, category, group_id,
                                              points, normals, width, thickness, name)

    @ready_tool(annotations=read)
    async def list_hair_strand_points(expected_model: str, category: str, node_id: str) -> dict:
        """List the 3D spine control points of one hand-drawn strand.

        Each entry carries index, point, normal and UV. Read-only. The node id must
        be a strand from list_hair_nodes, not a group.
        """
        return await runtime.parameter_call('list_hair_strand_points',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id})

    @ready_tool(annotations=edit)
    async def move_hair_strand_point(expected_model: str, category: str, node_id: str,
                                     index: int = Field(ge=0, le=511),
                                     point: list[float] = Field(min_length=3, max_length=3),
                                     normal: list[float] = Field(default_factory=lambda: [0.0, 1.0, 0.0],
                                                                 min_length=3, max_length=3),
                                     uv: list[float] = Field(default_factory=lambda: [0.0, 0.0],
                                                             min_length=2, max_length=2)) -> dict:
        """Move one control point of a hand-drawn strand (brush strands only).

        point and normal are local-space XYZ floats and uv is a UV pair. Native
        history can undo it. Both the command result and the re-read control point
        are returned; read the strand again with list_hair_strand_points.
        """
        return await runtime.parameter_call('move_hair_strand_point',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id, 'index': index, 'point': point,
                                             'normal': normal, 'uv': uv}, True)

    @ready_tool(annotations=read)
    async def list_hair_color_elements(expected_model: str, category: str, node_id: str) -> dict:
        """List the editable COLOR elements found in the model's transferable groups.

        Each entry reports the owning group key, the element key and the transferable
        id, together with the candidate element keys. Use a group key as the address
        argument of set_hair_color. Read-only.
        """
        return await runtime.parameter_call('list_hair_color_elements',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id})

    @ready_tool(annotations=edit)
    async def set_hair_color(expected_model: str, category: str, node_id: str,
                             changes: list[HairColorChange] = Field(min_length=1, max_length=8),
                             address: str = Field(min_length=1, max_length=200)) -> dict:
        """Write hair colour elements as RGBA floats in 0..1.

        Use a transferable-group key from list_hair_color_elements as the address.
        Before and after values are returned per change and native history can undo
        the write. A successful write is not proof that the rendered colour changed:
        check the image. For this build the per-group `Level1BaseHair_*` channels read
        back but do not drive the visible hand-drawn render; global hair colour is
        `set_parameters(domain='colors', id='colors/Hair/All')`.
        """
        return await runtime.parameter_call('set_hair_color',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id,
                                             'changes': [item.model_dump() for item in changes],
                                             'address': address}, True)

    @ready_tool(annotations=edit)
    async def duplicate_hair_strand(expected_model: str, category: str, node_id: str) -> dict:
        """Duplicate one hand-drawn strand inside its group, which builds hair layering.

        Brush strands only. Native history can undo it. The added node ids are
        returned so the copy can be edited straight away.
        """
        return await runtime.parameter_call('duplicate_hair_strand',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id}, True)

    @ready_tool(annotations=read)
    async def list_hair_materials(expected_model: str, category: str = 'HairFront') -> dict:
        """List the shared hair materials with their ids and main colours.

        The list comes from the live material thumbnail collection.
        """
        return await runtime.parameter_call('list_hair_materials',
                                            {'expected_model': expected_model, 'category': category})

    @ready_tool(annotations=edit)
    async def set_hair_material(expected_model: str, category: str, node_id: str,
                                shared_material_id: str = Field(min_length=1, max_length=200)) -> dict:
        """Assign a shared hair material to one group or hand-drawn strand.

        Take the id from list_hair_materials. Native history can undo it. The
        material id is read back after the write; `applied: false` means the
        read-back differs from the request.
        """
        return await runtime.parameter_call('set_hair_material',
                                            {'expected_model': expected_model, 'category': category,
                                             'node_id': node_id, 'shared_material_id': shared_material_id}, True)

    @ready_tool(annotations=read)
    async def inspect_native_api(class_name: str = Field(min_length=1, max_length=160),
                                 assembly: ASSEMBLIES = 'VRoid.Studio',
                                 filter: str | None = Field(default=None, max_length=80)) -> dict:
        """List one managed class's declared methods (with parameter and return types) and typed fields.

        A read-only discovery aid for extending this tool set; caller-supplied code is
        never executed. Pass a substring filter to bound the output, which is capped
        at 400 methods and 200 fields.
        """
        return await runtime.parameter_call('inspect_native_api',
                                            {'class_name': class_name, 'assembly': assembly, 'filter': filter})

    @ready_tool(annotations=read)
    async def search_native_classes(assembly: ASSEMBLIES = 'VRoid.Studio',
                                    substring: str = Field(min_length=3, max_length=80)) -> dict:
        """List full class names in one managed assembly whose name contains a substring.

        The substring needs at least three characters and the result is capped at 100
        matches. Read-only: use it to find the exact name for inspect_native_api.
        """
        return await runtime.parameter_call('search_native_classes',
                                            {'assembly': assembly, 'substring': substring})
