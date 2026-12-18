"""原生采集使用现有会话门禁，每个姿态停帧回读后再测量。"""
import asyncio
import hashlib
import json
import uuid
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from ..wear_paths import physical_directory, wear_destination
from .pose_fit import analyze


class Pose(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    clip_id: str = Field(min_length=1, max_length=128)
    seconds: float = Field(ge=0, le=60, allow_inf_nan=False)


def report(lab, references, mesh_names, lower_mesh, sample_limit, clearance_mm, captures=None):
    full = analyze(lab, references, mesh_names, lower_mesh, sample_limit, clearance_mm)
    if captures:
        for record, (receipt, held) in zip(full['captures'], captures, strict=True):
            if (receipt['sha256'] != record['sha256'] or receipt['frame'] != record['frame']
                    or (held and (record['clip'] or {}).get('id') != held['clip_id'])):
                raise ValueError('Captured reference changed or wrong preview clip')
            record['held_seconds'] = held['clip_time'] if held else None
    raw = json.dumps(full, ensure_ascii=False, allow_nan=False, indent=2).encode('utf8')
    with physical_directory(lab/'saves'):
        path = wear_destination(lab, 'pose-fit-' + uuid.uuid4().hex + '.json', '.json')
        with path.open('xb') as stream:
            stream.write(raw)
    # 大型顶点表和逐姿态详情仅写本地报告，MCP 回传最需要复核的位置。
    summary = {}
    for key, row in full['regions'].items():
        item = {k: v for k, v in row.items() if k not in ('sampled_indices', 'poses', 'profiles')}
        item['worst'] = {}
        for target, index in row.get('worst_pose', {}).items():
            value = row['poses'][index][target]
            item['worst'][target] = {k: v for k, v in value.items() if k != 'crossings'}
            item['worst'][target]['first_crossing'] = next(iter(value['crossings']), None)
        summary[key] = item
    return {**full, 'regions': summary, 'report_path': str(path),
            'report_sha256': hashlib.sha256(raw).hexdigest()}


async def capture(runtime, lab, token, item, names, poses, lower, limit, clearance):
    if runtime.mode != 'copy':
        raise ValueError('Owned copy required')
    if (not 1 <= len(poses) <= 7 or len(set((p.clip_id, p.seconds) for p in poses)) != len(poses)
            or not 1 <= len(names) <= 16 or not all(n.strip() for n in names)
            or len(set(names)) != len(names) or lower in names or lower == 'Body' or 'Body' in names):
        raise ValueError('Choose unique garment renderers and 1..7 distinct clip times')
    state = await runtime.wear_status()
    if (not state.get('active') or state['wear_token'] != token or state.get('animation_playing')
            or state.get('selected_preview_clip') is not None or runtime.uncertain):
        raise ValueError('Require a fresh, stopped Dress-up session with the default clip')
    clips = (await runtime.wear_preview_clips(token))['clips']
    durations = {clip['id']: clip['duration_seconds'] for clip in clips}
    for pose in poses:
        if pose.clip_id not in durations or pose.seconds > durations[pose.clip_id]:
            raise ValueError('Unknown clip or time outside native clip')
    selected = names + ([lower] if lower else [])
    recorded = []
    stop_pending = False

    async def sample(hold):
        raw = await runtime.capture_wear_reference(token, item, selected, hold is not None, True, ['Body'])
        recorded.append((raw, hold))

    async def play(playing):
        nonlocal stop_pending
        stop_pending = not playing
        state = await runtime.wear_edit('set_wear_animation', dict(expected_wear=token, playing=playing))
        if state['wear_token'] != token or state['animation_playing'] != playing:
            raise RuntimeError('Preview transition unconfirmed')
        stop_pending = False

    await sample(None)
    try:
        # 先建立原生时间轴。工具不接管用户已经选择或播放的片段。
        await play(True)
        await play(False)
        for pose in poses:
            await runtime.select_wear_preview_clip(token, pose.clip_id)
            await play(True)
            held = await runtime.hold_wear_preview_pose(token, pose.clip_id, pose.seconds)
            await asyncio.sleep(.6)
            await sample(held)
            await play(False)
    finally:
        # 不重放失败命令。仅在确认仍为本副本、同一装配时收回预览状态。
        if not runtime.uncertain and not runtime.dead:
            now = await runtime.wear_status()
            if now.get('wear_token') != token or not now.get('active'):
                raise RuntimeError('Wear identity lost during preview, inspect get_wear_status')
            if now['animation_playing']:
                if stop_pending:
                    raise RuntimeError('Stop unconfirmed, inspect get_wear_status before retrying')
                await play(False)
            if now.get('selected_preview_clip') is not None:
                await runtime.select_wear_preview_clip(token, None)
            final = await runtime.wear_status()
            if (final['wear_token'] != token or final['animation_playing']
                    or final.get('selected_preview_clip') is not None):
                raise RuntimeError('Preview restoration unconfirmed')
    if runtime.uncertain or runtime.dead:
        raise RuntimeError('Inspect wear state before any further edit')
    refs = [Path(raw['path']).name for raw, _ in recorded]
    result = await asyncio.to_thread(report, lab, refs, names, lower, limit, clearance, recorded)
    result['preview_restored'] = True
    return result
