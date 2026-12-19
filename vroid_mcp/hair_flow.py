"""Plan edits on guide-local brush spines. No Blender mesh or runtime dependency."""
from __future__ import annotations

import hashlib
import json
from itertools import combinations

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator


class FlowShape(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start: FiniteFloat = Field(default=.2, ge=0, lt=1)
    end: FiniteFloat = Field(default=1., gt=0, le=1)
    pin_tip: bool = True
    axis: list[FiniteFloat] = Field(default_factory=lambda: [1., 0., 0.], min_length=3, max_length=3)
    shift_mm: FiniteFloat = Field(default=0., ge=-100, le=100)
    lift_mm: FiniteFloat = Field(default=0., ge=-100, le=100)
    spread_mm: FiniteFloat = Field(default=0., ge=0, le=150)
    wave_mm: FiniteFloat = Field(default=0., ge=0, le=100)
    cycles: FiniteFloat = Field(default=1., gt=0, le=8)
    phase_deg: FiniteFloat = Field(default=0., ge=-360, le=360)
    stagger_deg: FiniteFloat = Field(default=0., ge=-360, le=360)
    twist_deg: FiniteFloat = Field(default=0., ge=-90, le=90)

    @model_validator(mode='after')
    def check(self):
        if self.start >= self.end or (not self.pin_tip and self.end != 1):
            raise ValueError('Use start < end and end=1 for a free tip')
        if not 1e-6 <= max(map(abs, self.axis)) <= 1e6:
            raise ValueError('Invalid guide-local axis')
        return self


def _spine(points):
    xyz = np.array([p['point'] for p in points], dtype=float)
    if len(xyz) < 2 or not np.isfinite(xyz).all():
        raise ValueError('HAIR_FINITE_SPINE_REQUIRED')
    edges = np.diff(xyz, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    if lengths.min() < 1e-5:
        raise ValueError('HAIR_COLLAPSED_SEGMENT')
    distance = np.r_[0., lengths.cumsum()]
    return xyz, distance / distance[-1], edges / lengths[:, None], distance[-1]


def _metrics(points):
    xyz, t, directions, length = _spine(points)
    turns = np.degrees(np.arccos(np.clip((directions[:-1] * directions[1:]).sum(axis=1), -1, 1)))
    peak = int(turns.argmax()) + 1 if len(turns) and max(turns) > 1e-4 else None
    # Discrete change in unit tangent divided by mean adjacent segment length.
    curvature = np.linalg.norm(np.diff(directions, axis=0), axis=1) / ((t[2:] - t[:-2]) * length / 2)
    grid = np.linspace(0, 1, 33)
    samples = np.column_stack([np.interp(grid, t, col) for col in xyz.T])
    details = dict(length_mm=round(float(length * 1000), 3),
                   peak_turn_deg=round(float(turns.max(initial=0)), 3),
                   peak_at=round(float(t[peak]), 4) if peak else None,
                   peak_curvature_per_m=round(float(curvature.max(initial=0)), 4),
                   turns_deg=[round(float(a), 2) for a in turns])
    return details, samples


def analyze(strands):
    rows, paths = [], {}
    for strand in strands:
        info, paths[strand['id']] = _metrics(strand['points'])
        rows.append(dict(id=strand['id'], **info))
    pairs = []
    for a, b in combinations(paths, 2):
        delta = paths[a] - paths[b]
        # Removing translation exposes repeated shapes regardless of root position.
        residual = delta - delta.mean(axis=0)
        pairs.append(dict(a=a, b=b, shape_rms_mm=round(float(
            np.sqrt(np.mean(np.sum(residual**2, axis=1))) * 1000), 4),
            mid_gap_mm=round(float(np.linalg.norm(delta[16]) * 1000), 3)))
    return dict(strands=rows, closest_shapes=sorted(pairs, key=lambda r: r['shape_rms_mm'])[:8])


def _shape(points, shape, index, count):
    xyz, t, edges, _ = _spine(points)
    u = np.clip((t - shape.start) / (shape.end - shape.start), 0., 1.)
    # A pinned interval bulges in its middle. A free tip keeps the final offset.
    w = np.sin(np.pi * u)**2 if shape.pin_tip else u*u*(3 - 2*u)
    w[u == 0] = 0
    if shape.pin_tip:
        w[u == 1] = 0
    rank = index / (count - 1) - .5 if count > 1 else 0.
    phase = np.radians(shape.phase_deg + index * shape.stagger_deg)
    wave = np.sin(2*np.pi*shape.cycles*u + phase)
    wave[np.abs(wave) < 1e-12] = 0.
    shift = shape.shift_mm + rank * shape.spread_mm + shape.wave_mm * wave
    axis = np.array(shape.axis) / np.linalg.norm(shape.axis)
    normals = np.array([p['normal'] for p in points], dtype=float)
    updated = normals.copy()
    step = shift[:, None] * axis
    if shape.lift_mm or shape.twist_deg:
        active = w > 0
        n = normals[active]
        size = np.linalg.norm(n, axis=1, keepdims=True)
        if np.any(size < 1e-6):
            raise ValueError('HAIR_NORMAL_REQUIRED')
        step[active] += shape.lift_mm * n / size
        if shape.twist_deg:
            # Rotate each native normal around the local bisector without changing its length.
            tangent = np.vstack((edges[0], edges[1:] + edges[:-1], edges[-1]))[active]
            scale = np.linalg.norm(tangent, axis=1, keepdims=True)
            if np.any(scale < 1e-6):
                raise ValueError('HAIR_TANGENT_UNDEFINED')
            tangent /= scale
            angle = np.radians(shape.twist_deg * w[active, None])
            axial = tangent * (n * tangent).sum(axis=1, keepdims=True)
            updated[active] = axial + (n - axial)*np.cos(angle) + np.cross(tangent, n)*np.sin(angle)
    target = xyz + w[:, None]*step/1000
    if not np.isfinite(target).all() or np.abs(target).max() > 2:
        raise ValueError('HAIR_POSITION_OUT_OF_RANGE')
    return [dict(p, point=q.tolist(), normal=n.tolist()) if weight else p
            for p, q, n, weight in zip(points, target.astype('f'), updated.astype('f'), w)]


def plan(token, group, ids, shape):
    if group['type'] != 'brush':
        raise ValueError('NOT_A_BRUSH_HAIR_GROUP')
    by_id = {s['id']: s for s in group['strands']}
    if not 1 <= len(ids) <= 32 or len(set(ids)) != len(ids) or any(
            i not in by_id or by_id[i]['type'] != 'brush' for i in ids):
        raise ValueError('SELECT_DISTINCT_BRUSH_STRANDS_IN_ONE_GROUP')
    selected = [by_id[i] for i in ids]
    report = dict(space='guide-local control polylines, not rendered surfaces',
                  before=analyze(selected))
    if shape is None:
        return report, []
    if shape.spread_mm and len(ids) < 2:
        raise ValueError('SPREAD_REQUIRES_MULTIPLE_STRANDS')
    changes, after = [], []
    for i, strand in enumerate(selected):
        points = _shape(strand['points'], shape, i, len(selected))
        after.append(dict(strand, points=points))
        for j, (src, dst) in enumerate(zip(strand['points'], points)):
            if src != dst:
                changes.append(dict(strand=strand['id'], index=j, point=dst['point'], normal=dst['normal']))
    if len(changes) > 512:
        raise ValueError('HAIR_FLOW_LIMIT: select at most 512 moved points')
    payload = json.dumps([token, group, ids, shape.model_dump(), changes], sort_keys=True, allow_nan=False)
    report.update(after=analyze(after), planned_points=len(changes),
                  preview_sha256=hashlib.sha256(payload.encode()).hexdigest() if changes else None)
    return report, changes
