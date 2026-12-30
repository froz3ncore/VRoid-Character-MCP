"""Hair authoring tools, plus the read-only native API introspection helpers.

Covers brush strand creation and editing, shared strand materials, colour
elements and hair bone groups.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from . import hair_clearance, hair_geometry, vrm_dynamics
from .tool_models import HairColorChange
from .hair_flow import FlowShape
from .wear_paths import physical_directory, wear_destination, wear_input

CATEGORIES = ('HairFront', 'HairBack', 'AllHair', 'HairTied', 'HairSideburns', 'HairAhoge', 'HairHanege')
ASSEMBLIES = Literal['VRoid.Studio', 'VRoidCore', 'VRoid.UI', 'UnityEngine.CoreModule', 'VRM10']
FiniteFloat = Annotated[float, Field(strict=True, allow_inf_nan=False)]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
HairPathCategory = Literal['HairFront', 'HairBack', 'AllHair', 'HairTied', 'HairSideburns', 'HairAhoge', 'HairHanege']
HairPathPoint = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
HairLayer = Annotated[list[str], Field(min_length=1, max_length=64)]


class HairPointEdit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    strand_id: str = Field(min_length=1, max_length=512)
    index: StrictInt = Field(ge=0, le=511)
    point: HairPathPoint
    normal: HairPathPoint | None = None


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

    @ready_tool(annotations=read)
    async def get_hair_group_points(expected_model: str, category: HairPathCategory, scope: str) -> dict:
        """Read all control points, normals, UVs, native labels, guide transform and head-bone calibration for one hair group.

        Returns both full 4-segment strand IDs, 3-segment list_hair_nodes IDs
        (node_id), and native display labels (label). When the live Head bone
        transform is unambiguously available, includes guide_to_world_m,
        guide_to_head_vrm_mm, head_vrm_mm_to_guide_m 4x4 row-major matrices and
        each strand's tip_head_vrm_mm for direct use with inspect_vrm_hair_collisions.
        Read-only.
        """
        return await runtime.get_hair_group_points(expected_model, category, scope)

    @ready_tool(annotations=edit, copy_only=True)
    async def set_brush_hair_points(
        expected_model: str, category: HairPathCategory, scope: str,
        changes: list[HairPointEdit] = Field(min_length=1, max_length=512),
    ) -> dict:
        """Batch-write 1-512 exact control-point positions and optional unit normals in one brush group.

        Accepts either full strand IDs from list_hair_groups / get_hair_group_points
        or 3-segment node IDs from list_hair_nodes / draw_hair_strand. Allows moving
        any point index including index 0 (root). Omitting normal preserves the
        existing normal. Validates every point before the first native write and
        verifies exact settled readback. Copy only. Never blindly retry partial or
        uncertain receipts.
        """
        return await runtime.set_brush_hair_points(expected_model, category, scope, changes)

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
        """List the hair physics groups together with each group's member hair strands.

        Each group includes id, label, strand_count and strands ({id, group_id,
        group_label, label}). list_parameters(domain='hair_bones', category=...)
        exposes bone count, root rate, stiffness, gravity and radius for them.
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
        width: FiniteFloat = Field(default=.06, ge=.001, le=.2),
        thickness: FiniteFloat = Field(default=.03, ge=.001, le=.2),
        name: str = Field(default='Strand', min_length=1, max_length=80),
        fit_short_segments: StrictBool = False,
    ) -> dict:
        """Draw one native brush strand through 2–64 root-first 3D control points.

        Uses an existing brush group ID from list_hair_nodes, in that group's local
        guide coordinates in metres. Apply a hair preset if the part is empty,
        then use edit_hair_structure(add_brush) to add a guide if needed.
        Omit normals for automatic orientation, or supply one unit XYZ vector per
        point. Width and thickness are native brush scale values (0.001..0.2).
        Returns the new ID and native control points after settling. One Undo
        removes the complete stroke when fit_short_segments=false. Set
        fit_short_segments=true when consecutive points are closely spaced (under
        max(33 mm, width/2)): draws with stretched spacing so VRoid does not merge
        samples, then refits non-root control points and normals to the exact
        requested path with settled readback. Available in owned pixiv standalone
        2.14/2.16 copies. Does not save.
        """
        return await runtime.draw_hair_strand(expected_model, category, group_id,
                                              points, normals, width, thickness, name,
                                              fit_short_segments=fit_short_segments)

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


def register_offline(offline_tool, lab, read, edit):
    """Publish offline hair geometry tools that do not start Studio."""

    @offline_tool(annotations=edit)
    async def separate_vrm_hair_layers(
        filename: str,
        outer: HairLayer,
        inner: HairLayer,
        direction: HairPathPoint,
        clearance_mm: FiniteFloat = Field(default=2., ge=.05, le=20),
        max_move_mm: FiniteFloat = Field(default=15., gt=0, le=50),
        spread_mm: FiniteFloat = Field(default=16., ge=1, le=100),
        inner_share: FiniteFloat = Field(default=0., ge=0, le=1),
        output: str | None = None,
    ) -> dict:
        """Separate two layers of unmerged VRM 1.0 hair in lab saves/ offline.

        Supply disjoint exported hair mesh names (64 total) and one outward
        direction in rest coordinates, e.g. [0,0,-1] for the back. Choose a
        local stack, as every projected overlap is ordered, including roots.
        inner_share moves the inner layer inward by that fraction of the
        correction. spread_mm smooths nearby vertices. Preview by omitting
        output. A new .vrm is written only if selected layers clear each other
        and have no strict skin crossings at rest. Check neighbor statistics
        and inspect_vrm_hair_dynamics with layer_pair before adopting.
        Leaves the source, native model, weights and spring settings intact.
        """
        def run():
            with physical_directory(lab / 'saves'):
                source = wear_input(lab, filename, ('.vrm',))
                target = wear_destination(lab, output, '.vrm') if output is not None else None
                return hair_clearance.separate_layers(
                    source, outer, inner, direction, clearance_mm=clearance_mm,
                    max_move_mm=max_move_mm, spread_mm=spread_mm,
                    inner_share=inner_share, output=target)

        return await asyncio.to_thread(run)

    @offline_tool(annotations=read)
    async def inspect_vrm_hair_collisions(
        filename: str,
        target: Literal['face_skin', 'body_skin', 'all_skin', 'hair'] = 'face_skin',
        include_base_hair: StrictBool = False,
        y_min_mm: FiniteFloat | None = None,
        y_max_mm: FiniteFloat | None = None,
        z_min_mm: FiniteFloat | None = None,
        z_max_mm: FiniteFloat | None = None,
        x_abs_max_mm: FiniteFloat | None = None,
        include_coverage: StrictBool = False,
        pitch_mm: FiniteFloat = Field(default=1.0, ge=0.5, le=4.0),
        focus_mm: Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)] | None = None,
        strand_tips: dict[str, HairPathPoint] | None = None,
        tip_match_mm: FiniteFloat = Field(default=5.0, gt=0, le=50.0),
        include_strand_widths: StrictBool = False,
        exposed_views: list[Literal['front', 'portrait', 'angle', 'right', 'back', 'left']] | None = None,
        exposed_size: StrictInt = Field(default=512, ge=128, le=1024),
        exposed_min_px: FiniteFloat = Field(default=3.0, gt=0, le=500.0),
        intergroup_only: StrictBool = False,
        silhouette_gap_views: list[Literal['front', 'portrait', 'angle', 'right', 'back', 'left']] | None = None,
        silhouette_gap_size: StrictInt = Field(default=512, ge=128, le=1024),
        silhouette_gap_box: Annotated[list[StrictInt], Field(min_length=4, max_length=4)] | None = None,
    ) -> dict:
        """Inspect a lab saves/ VRM 1.0 offline for strict hair intersections, coverage and strand widths.

        Checks strict transverse triangle intersections between hair strand meshes
        (set include_base_hair=true to also include scalp base hair) and face_skin
        (default), body_skin, all_skin, or other hair parts in the default rest pose.
        Optional region bounds filter segment midpoints in head-relative millimetres
        (+Y up, +Z front). Export with combine_hair=false to attribute collisions to
        individual hair mesh parts with bounding boxes and centroids; pass optional
        strand_tips ({label: tip_head_vrm_mm} from get_hair_group_points) to map
        exported HairNNN parts back to native strand labels automatically. Set
        include_coverage=true for rear scalp coverage and the widest opening locations
        with adjacent strand labels; set include_strand_widths=true to measure each
        strand's exported cross-section chord width (mm); set exposed_views (with
        target='hair') to filter out hidden root/interior overlap and rank surface-
        exposed hair-to-hair crossings in pure NumPy without Blender; set
        silhouette_gap_views (optionally with silhouette_gap_size and
        silhouette_gap_box=[x0, y0, x1, y1]) to measure interior see-through gaps
        from oblique or profile perspective views. Does not start Studio; excludes
        coplanar overlap, tangency, expressions, and dynamic physics.
        """
        path = wear_input(lab, filename, ('.vrm',))
        return await asyncio.to_thread(
            hair_geometry.inspect_collisions,
            path,
            target=target,
            include_base_hair=include_base_hair,
            y_min_mm=y_min_mm,
            y_max_mm=y_max_mm,
            z_min_mm=z_min_mm,
            z_max_mm=z_max_mm,
            x_abs_max_mm=x_abs_max_mm,
            include_coverage=include_coverage,
            pitch_mm=pitch_mm,
            focus_mm=focus_mm,
            strand_tips=strand_tips,
            tip_match_mm=tip_match_mm,
            include_strand_widths=include_strand_widths,
            exposed_views=exposed_views,
            exposed_size=exposed_size,
            exposed_min_px=exposed_min_px,
            intergroup_only=intergroup_only,
            silhouette_gap_views=silhouette_gap_views,
            silhouette_gap_size=silhouette_gap_size,
            silhouette_gap_box=silhouette_gap_box,
        )

    @offline_tool(annotations=read)
    async def inspect_vrm_hair_dynamics(
        filename: str,
        motion: Literal['regular', 'fast', 'custom'] = 'regular',
        keyframes: list[Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)]] | None = None,
        fps: StrictInt = Field(default=30, ge=10, le=60),
        substeps_per_frame: StrictInt = Field(default=2, ge=1, le=6),
        check_stride: StrictInt = Field(default=1, ge=1, le=30),
        target: Literal['all_skin', 'face_skin', 'body_skin'] = 'all_skin',
        include_base_hair: StrictBool = False,
        strand_tips: dict[str, HairPathPoint] | None = None,
        tip_match_mm: FiniteFloat = Field(default=5.0, gt=0, le=50.0),
        exposed_views: list[Literal['front', 'portrait', 'angle', 'right', 'back', 'left']] | None = None,
        exposed_frames: list[StrictInt] | None = None,
        exposed_size: StrictInt = Field(default=512, ge=128, le=1024),
        exposed_min_px: FiniteFloat = Field(default=3.0, gt=0, le=500.0),
        intergroup_only: StrictBool = False,
        include_frame_series: StrictBool = False,
        layer_pair: Annotated[list[HairLayer], Field(min_length=2, max_length=2)] | None = None,
    ) -> dict:
        """Simulate VRM 1.0 VRMC_springBone hair physics and check dynamic collisions offline without Blender.

        Runs 60 Hz Verlet spring-bone integration (default 30 fps x 2 substeps) with
        stiffness, drag, gravity, sphere/capsule colliders, and center-node space under
        head/neck motion presets ('regular': yaw -36/+38 deg, nod -17/+8 deg; 'fast':
        yaw -55/+55 deg, nod -26/+13 deg) or custom [time_s, yaw_deg, nod_deg, tilt_deg]
        keyframes. Reports exported spring_summary, per-strand peak and residual
        displacements (mm in head-rest space), moving strand count, and strict
        transverse hair-vs-skin triangle intersections per checked frame (increase
        check_stride for rapid previews). Pass strand_tips from get_hair_group_points
        to attribute hits and motion directly to native strand labels. Set
        exposed_views to also inspect surface-exposed hair-to-hair crossings at rest,
        peak displacement, end, and optional exposed_frames. Pass layer_pair as
        two disjoint lists of exported hair mesh names to check strict crossings
        between those layers on every checked frame. Does not start Studio;
        excludes expressions, garment collars, coplanar overlap, and tangency.
        """
        path = wear_input(lab, filename, ('.vrm',))
        return await asyncio.to_thread(
            vrm_dynamics.inspect_hair_dynamics,
            path,
            motion=motion,
            keyframes=keyframes,
            fps=fps,
            substeps_per_frame=substeps_per_frame,
            check_stride=check_stride,
            target=target,
            include_base_hair=include_base_hair,
            strand_tips=strand_tips,
            tip_match_mm=tip_match_mm,
            exposed_views=exposed_views,
            exposed_frames=exposed_frames,
            exposed_size=exposed_size,
            exposed_min_px=exposed_min_px,
            intergroup_only=intergroup_only,
            include_frame_series=include_frame_series,
            layer_pair=layer_pair,
        )
