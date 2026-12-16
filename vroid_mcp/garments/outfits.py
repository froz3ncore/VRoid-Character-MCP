"""隔离副本内逐件重开、换装、导出和复核。"""
import asyncio
import hashlib
import json
import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..vrm_options import validate_options
from ..wear_paths import physical_directory, wear_destination, wear_input
from .extractor import extract_vrm_report
from .analyzer import analyze_skeleton_diff
from .mask_analyzer import analyze_skin_mask

Slot = Literal['tops', 'bottoms', 'shoes', 'inner', 'onepiece', 'accessory']
# 原生分组名称只用于核对穿戴，不能用来猜测导出后的网格索引。
GROUPS = {'Tops', 'Bottoms', 'Shoes', 'Socks', 'Onepiece', 'InnerTop', 'InnerBottom',
          'NeckAccessory', 'ArmAccessory', 'Dress', 'Underwear', 'Necktie'}


class Outfit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    filename: str
    title: str | None = None
    author: str | None = None
    model_version: str | None = None
    presets: list[str] = Field(default_factory=list, max_length=16)
    part_ids: list[str] = Field(default_factory=list, max_length=16)
    custom_keys: list[str] = Field(default_factory=list, max_length=16)
    remove: list[str] = Field(default_factory=list)
    require: list[str] = Field(default_factory=list)
    forbid: list[str] = Field(default_factory=list)
    height_cm: float | None = Field(default=None, ge=20, le=400, allow_inf_nan=False)
    tolerance_cm: float = Field(default=.05, ge=.01, le=.5, allow_inf_nan=False)
    options: dict = Field(default_factory=dict)
    # 引用先前导出的基线或现有 VRM，避免把整批任务误当作一套累积搭配。
    baseline: str | None = None
    slot: Slot | None = None


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan(lab, source, jobs, report):
    model = wear_input(lab, source, ('.vroid',))
    if not 1 <= len(jobs) <= 32:
        raise ValueError('Expected 1..32 outfits')
    wear_destination(lab, report, '.json')
    seen = set()
    for job in jobs:
        wear_destination(lab, job.filename, '.vrm')
        name = job.filename.casefold()
        if name in seen:
            raise ValueError('Duplicate output: ' + job.filename)
        validate_options(job.options)
        for value in (job.title, job.author, job.model_version):
            if value is not None and (not value.strip() or len(value) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in value)):
                raise ValueError('Invalid VRM metadata')
        for values in (job.remove, job.require, job.forbid, job.part_ids, job.presets, job.custom_keys):
            if len(set(values)) != len(values) or any(not v.strip() for v in values):
                raise ValueError('Empty or duplicate item')
        if set(job.remove + job.require + job.forbid) - GROUPS:
            raise ValueError('Unknown clothing group')
        if set(job.require) & set(job.remove + job.forbid):
            raise ValueError('Conflicting clothing requirements')
        if any(not p.startswith('clothing/') or p.count('/') < 2 for p in job.presets):
            raise ValueError('Use clothing preset IDs')
        if job.baseline is not None:
            if not job.slot:
                raise ValueError('A baseline comparison requires slot')
            if job.baseline.casefold() not in seen:
                wear_input(lab, job.baseline, ('.vrm',))
        seen.add(name)
    return dict(source=source, source_sha256=digest(model), report=report,
                jobs=[j.model_dump() for j in jobs], scope='Offline preflight only. No native changes.')


def checked(result, token):
    if (result.get('model_token', token) != token or result.get('ok') is False
            or result.get('uncertain') or result.get('partial') or result.get('error')
            or result.get('success') is False):
        raise RuntimeError('Native operation unconfirmed: ' + str(result)[:400])
    return result


def verify_parts(parts, job):
    worn = [{k: p.get(k) for k in ('type', 'id', 'resource_name', 'custom')}
            for p in parts if p['type'] in GROUPS]
    present = {p['type'] for p in worn}
    missing = set(job.require) - present
    remaining = set(job.forbid + job.remove) & present
    ids = {p['id'] for p in worn}
    expected = set(job.part_ids)
    for preset in job.presets:
        _, category, item = preset.split('/', 2)
        if category in GROUPS and item.endswith('.transferablegroup'):
            expected.add(item)
        if category in GROUPS and item == 'none' and category in present:
            raise ValueError('Failed to clear ' + category)
    absent_ids = expected - ids
    if missing or remaining or absent_ids:
        raise ValueError(f'Outfit mismatch: missing={missing}, remaining={remaining}, absent_ids={absent_ids}')
    return worn


def audit(lab, job, row):
    path = wear_input(lab, job.filename, ('.vrm',))
    data = extract_vrm_report(path)
    if row.get('sha256') != data['sha256']:
        raise ValueError('Export changed before audit')
    row.update(sha256=data['sha256'], size_bytes=path.stat().st_size,
               surfaces={k: v['surface_count'] for k, v in data['grouped_items'].items()},
               diagnostics=data['diagnostics'])
    if job.slot and job.slot not in row['surfaces']:
        raise ValueError('Missing garment surfaces: ' + job.slot)
    if any(d['code'] == 'MATERIAL_MERGED' for d in data['diagnostics']):
        raise ValueError('Merged material semantics require manual review')
    if job.baseline:
        base = wear_input(lab, job.baseline, ('.vrm',))
        row['baseline_sha256'] = digest(base)
        bones = analyze_skeleton_diff(base, path, job.slot, normalize_hips_y_offset=job.slot == 'shoes')
        mask = analyze_skin_mask(base, path, match_by_uv_when_shifted=job.slot == 'shoes',
                                 include_shrunk_triangles=job.slot == 'shoes',
                                 allow_foot_cage_remesh=job.slot == 'shoes')
        row['bones'] = {k: bones[k] for k in ('extra_weighted_bones', 'conflicts', 'surface_count')}
        row['mask'] = {k: mask[k] for k in ('topology_id', 'hidden_triangle_count', 'texture_diff',
                                            'shrunk_triangle_count', 'issues', 'blocked')}
        if mask['blocked'] or bones['has_conflicts'] or digest(base) != row['baseline_sha256']:
            raise ValueError('Baseline comparison failed')
    if digest(path) != row['sha256']:
        raise ValueError('Output changed during audit')


async def run(runtime, lab, expected_model, source, jobs, report, discard_unsaved):
    if runtime.mode != 'copy' or discard_unsaved is not True:
        raise ValueError('Explicit discard_unsaved=true in an owned copy is required')
    planned = plan(lab, source, jobs, report)
    state = await runtime.status()
    if (not expected_model or state.get('model_token') != expected_model or state.get('mode') != 'copy'
            or state.get('target') is not None or state.get('writes_blocked') is not False
            or state.get('command_busy') or not state.get('model_ready') or not state.get('connected')
            or Path(state['lab']).resolve() != lab.resolve()):
        raise ValueError('Stale model or unsafe copy state')
    result = dict(schema='vroid-outfit-batch-v1', ok=False, source=source,
                  source_sha256=planned['source_sha256'], report=report, requested=planned['jobs'],
                  vroid_version=state.get('vroid_version'), unity=state.get('unity'), rows=[],
                  scope='Native parts, VRM structure and optional baseline comparison. No visual acceptance.')
    token = expected_model
    with physical_directory(lab/'saves'), wear_destination(lab, report, '.json').open('x', encoding='utf-8') as stream:
        try:
            for index, job in enumerate(jobs):
                row = dict(index=index, filename=job.filename, ok=False, stage='reopen')
                result['rows'].append(row)
                if digest(wear_input(lab, source, ('.vroid',))) != result['source_sha256']:
                    raise RuntimeError('Source changed')
                opened = await runtime.replace_character(token, True, filename=source)
                if not opened.get('model_token') or opened['model_token'] == token:
                    raise RuntimeError('Reopen identity unconfirmed')
                token = opened['model_token']
                checked(opened, token)
                row['stage'] = 'apply'
                for preset in job.presets:
                    receipt = checked(await runtime.apply_preset('clothing', token, preset), token)
                    if receipt.get('selected') is not True and not receipt.get('clear'):
                        raise RuntimeError('Unconfirmed preset: ' + preset)
                for part in job.part_ids:
                    checked(await runtime.replace_part(token, part), token)
                custom = {}
                for key in job.custom_keys:
                    receipt = checked(await runtime.apply_custom_item_by_key(token, key), token)
                    custom[receipt['readback']['id']] = receipt['sha256']
                row['custom_items'] = custom
                row['stage'] = 'remove'
                for group in job.remove:
                    parts = checked(await runtime.list_parts(token), token)['parts']
                    for part in parts:
                        if part['type'] == group:
                            checked(await runtime.remove_items(token, part['id']), token)
                row['stage'] = 'readback'
                if job.height_cm is not None:
                    checked(await runtime.set_height(token, job.height_cm, job.tolerance_cm), token)
                cm = checked(await runtime.parameter_call('get_height'), token)['live_centimeters']
                if not math.isfinite(cm) or (job.height_cm is not None and abs(cm-job.height_cm) > job.tolerance_cm):
                    raise ValueError('Height mismatch')
                row['height_cm'] = cm
                parts = checked(await runtime.list_parts(token), token)['parts']
                row['worn'] = verify_parts(parts, job)
                if custom.keys() - {p['id'] for p in row['worn'] if p['custom']}:
                    raise ValueError('Requested custom item no longer worn')
                row['stage'] = 'export'
                # 每件都明确设置参数，不继承前一项对导出界面的修改。
                settings = dict(delete_transparent=True, hair_cross_section=False, combine_hair=True,
                                hair_smoothness=0, hair=0, face=0, body=0, outfit=0, hair_bones=0,
                                material_mode=0, texture_mode=0, atlas_resolution=0)
                settings.update(job.options)
                row['requested_options'] = settings
                export = checked(await runtime.export_vrm(token, job.filename, version=1,
                                                           title=job.title, author=job.author,
                                                           model_version=job.model_version,
                                                           options=settings, leave=True), token)
                row.update(effective=export['effective'], warnings=export.get('warnings', []),
                           metadata=export.get('metadata'), sha256=export.get('sha256'))
                if not export.get('exported') or any(row['effective'].get(k) != v for k, v in settings.items()):
                    raise RuntimeError('Unconfirmed export or unexpected effective options')
                row['stage'] = 'audit'
                await asyncio.to_thread(audit, lab, job, row)
                if digest(wear_input(lab, source, ('.vroid',))) != result['source_sha256']:
                    raise RuntimeError('Source changed during export')
                row.update(ok=True, stage='verified')
            result.update(ok=True, model_token=token)
        except (Exception, asyncio.CancelledError) as exc:
            result.update(stopped_at=index, error=f'{type(exc).__name__}: {exc}',
                          uncertain=bool(getattr(runtime, 'uncertain', False) or isinstance(exc, (TimeoutError, asyncio.TimeoutError, asyncio.CancelledError))),
                          recovery='Check get_status and existing files before any new write. No rollback or auto-retry.')
            if isinstance(exc, asyncio.CancelledError):
                raise
        finally:
            json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return result
