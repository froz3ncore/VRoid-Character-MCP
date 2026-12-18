"""离线 VRM 工具不启动或切换 Studio。批量制作只允许隔离副本。"""
import asyncio
from pydantic import Field, StrictBool
from .garments.pose_capture import Pose, capture, report

from .wear_paths import wear_input
from .garments.outfits import Outfit, Slot, plan, run
from .garments.extractor import extract_vrm_report
from .garments.analyzer import analyze_skeleton_diff
from .garments.mask_analyzer import analyze_skin_mask
from .garments.reversibility import compose_visible_triangles


def register(offline, ready, runtime, lab, read, edit, destructive):
    def vrm(name):
        return wear_input(lab, name, ('.vrm',))

    @offline(annotations=edit)
    async def analyze_wear_pose_fit(references: list[str], mesh_names: list[str],
                                    lower_mesh: str | None = None,
                                    sample_limit: int = Field(default=128, ge=16, le=512),
                                    clearance_mm: float = Field(default=3, gt=0, le=50, allow_inf_nan=False)) -> dict:
        """Compare 2..8 saves/ capture_wear_reference JSON files offline. Use one horizontal-arm
        edit reference followed by previews of the same item, all including base Body.
        Select upper garment meshes and optionally a distinct lower layer in each file.
        Tracks shoulders, armpits, wrist cuffs, waist and hem. Writes a new local JSON report.
        Sampled contacts and local normals cannot certify collision-free motion."""
        return await asyncio.to_thread(report, lab, references, mesh_names, lower_mesh, sample_limit, clearance_mm)

    @ready(annotations=edit, copy_only=True)
    async def capture_wear_pose_fit(expected_wear: str, item_id: str, mesh_names: list[str],
                                    poses: list[Pose], lower_mesh: str | None = None,
                                    sample_limit: int = Field(default=128, ge=16, le=512),
                                    clearance_mm: float = Field(default=3, gt=0, le=50, allow_inf_nan=False)) -> dict:
        """Owned copy only. From stopped default Dress-up preview, capture edit plus 1..7
        {clip_id,seconds} holds from list_wear_preview_clips. Uses native BakeMesh and
        restores default playback on success. Writes reference and diagnosis JSON files in saves/.
        No fit changes or model saves. Spring motion can continue while paused. Inspect
        get_wear_status before further edits if interrupted."""
        return await capture(runtime.current, lab, expected_wear, item_id, mesh_names, poses,
                             lower_mesh, sample_limit, clearance_mm)

    @offline(annotations=read)
    async def inspect_vrm_garments(filename: str, mapping: dict | None = None) -> dict:
        """Inspect a lab saves/ VRM 1.0 offline. Group primitives by material semantics,
        including referenced joints, UV/texture hashes and merge warnings. Optional
        mapping uses by_material or by_node_surface (Body:0) to override names.
        Groups are slots, not guaranteed to be individual physical items."""
        return await asyncio.to_thread(extract_vrm_report, vrm(filename), mapping)

    @offline(annotations=read)
    async def compare_vrm_skeletons(base: str, variant: str, slot: Slot,
                                    normalize_hips_y: bool = False, mapping: dict | None = None) -> dict:
        """Compare a VRoid garment against a base VRM 1.0 in saves/. Report weighted
        joints, parents, rest/bind conflicts and spring/collider dependencies.
        Only enable vertical hips alignment for known matching avatars."""
        return await asyncio.to_thread(analyze_skeleton_diff, vrm(base), vrm(variant), slot,
                                       mapping, normalize_hips_y_offset=normalize_hips_y)

    @offline(annotations=read)
    async def analyze_vrm_mask(base: str, variant: str, shoes: bool = False) -> dict:
        """Compare body triangles and skin alpha against an uncropped saves/ VRM 1.0.
        Opt in to UV matching and foot remesh heuristics only for same-avatar shoes.
        A blocked result has no mask. Triangle IDs are NOT native occlusion vertices."""
        return await asyncio.to_thread(analyze_skin_mask, vrm(base), vrm(variant),
                                       match_by_uv_when_shifted=shoes, include_shrunk_triangles=shoes,
                                       allow_foot_cage_remesh=shoes)

    @offline(annotations=read)
    async def compose_vrm_masks(base: str, masks: list[dict]) -> dict:
        """Recompute visible triangles from the current masks and a verified saves/
        baseline. Pass mask objects from analyze_vrm_mask. Empty restores all faces.
        Offline only. Never pass triangle indices to set_wear_body_occlusion."""
        info = await asyncio.to_thread(analyze_skin_mask, vrm(base), vrm(base))
        return compose_visible_triangles(expected_topology_id=info['topology_id'],
                                         base_triangle_count=info['base_triangle_count'], masks=masks)

    @offline(annotations=edit)
    async def extract_vrm_garment(filename: str, slot: Slot, output: str, mapping: dict | None = None) -> dict:
        """Extract one slot from a VRoid VRM 1.0 to a new skinned GLB in lab saves/.
        Includes the rig and referenced material resources, no native clothing item,
        expression library or spring simulation. Review image atlases before sharing."""
        from .garments.glb_export import extract
        return await asyncio.to_thread(extract, lab, filename, slot, output, mapping)

    @offline(annotations=read)
    async def plan_outfit_exports(source: str, jobs: list[Outfit], report: str) -> dict:
        """Preflight 1..32 independent outfits from one lab saves/ .vroid and a new .json
        report. Validates names, requirements and options without running Studio.
        Native preset availability is checked during execution."""
        return plan(lab, source, jobs, report)

    @ready(annotations=destructive, copy_only=True)
    async def export_outfit_batch(expected_model: str, source: str, jobs: list[Outfit],
                                  report: str, discard_unsaved: StrictBool) -> dict:
        """Copy only. Requires discard_unsaved=true. Replaces current unsaved edits
        by reopening source for EACH outfit. Applies clothing presets, part IDs, custom
        keys, removes groups, checks require/forbid and optional height, then exports
        VRM 1.0 with readback. Optional baseline + slot adds bones and body mask checks.
        Files are new in saves/. Stops on failure without rollback. Check ok, stopped_at,
        report JSON and get_status before proceeding. Never retry uncertain writes."""
        return await run(runtime.current, lab, expected_model, source, jobs, report, discard_unsaved)
