"""Offline VRoid hair diagnostics. See docs/hair-flow.md for scope and coordinates."""
from __future__ import annotations

import argparse
import colorsys
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vroid_mcp.hair_geometry import Grid, load_geometry, project, sections, summarize


def compare(base, model):
    keys = [(p['name'], p['primitive'], p['material']) for p in base.parts]
    if len(set(keys)) != len(keys) or keys != [(p['name'], p['primitive'], p['material']) for p in model.parts]:
        raise ValueError('Comparison needs matching, unique node names, primitive order and materials')
    changed = []
    for i, part in enumerate(base.parts):
        a = base.triangles[base.labels == i]
        b = model.triangles[model.labels == i]
        if a.shape != b.shape or not np.allclose(a, b, atol=.01, rtol=0):
            if not part['hair']:
                raise ValueError('Non-hair geometry differs. Use matching exports or inspect individually.')
            changed.append(i)
    return changed


def maps(folder, grid, model, v, colors, focus, changed, seg, pairs):
    # Screen right corresponds to -X for a viewer behind a +Z facing avatar.
    def save(name, rgb):
        Image.fromarray(rgb[:, ::-1]).save(folder/(name+'.png'))

    palette = np.array(colors, dtype=np.uint8)
    rgb = np.full((*v['top'].shape, 3), [19, 28, 44], dtype=np.uint8)
    visible = v['visible']
    rgb[visible] = palette[v['top'][visible]]
    save('layers', rgb)
    shade = rgb.copy()
    shade[visible] = [65, 85, 118]
    for level, color in enumerate([[92, 142, 248], [50, 196, 184], [255, 192, 89], [238, 103, 127]], 1):
        shade[visible & (v['layers'] >= level)] = color
    save('depth', shade)
    rgb[visible] = [76, 101, 141]
    rgb[visible & np.isin(v['top'], changed)] = [51, 194, 183]
    rgb[v['gap']] = [255, 183, 77]
    rgb[v['scalp'] & ~v['covered']] = [255, 66, 122]
    save('gaps', rgb)
    image = Image.fromarray(rgb[:, ::-1])
    draw = ImageDraw.Draw(image)
    for show, color in [(False, '#7487a5'), (True, '#ff7562')]:
        keep = np.isin(pairs, changed).any(axis=1) == show
        coords = ([grid.x[-1], grid.y[0]] - seg[keep, :, :2])/grid.pitch
        for line in coords.reshape(-1, 4).tolist():
            draw.line(line, fill=color)
    image.save(folder/'crossings.png')
    mask = (np.abs(grid.x) <= focus[2]+10)
    band = (grid.y >= focus[0]-10) & (grid.y <= focus[1]+10)
    save('detail', rgb[band][:, mask])


def run(paths, out, focus, pitch):
    if not 1 <= len(paths) <= 6 or not np.isfinite(focus).all() or not (
            -3000 <= focus[0] < focus[1] <= 3000 and 0 < focus[2] <= 1000):
        raise ValueError('Use 1–6 VRMs and a finite low Y, high Y and positive half-width in mm')
    models = [load_geometry(p) for p in paths]
    grid = Grid.around(models, pitch)
    if not (np.any((grid.y >= focus[0]) & (grid.y <= focus[1])) and np.any(np.abs(grid.x) <= focus[2])):
        raise ValueError('Focus region outside hair bounds')
    changes = [compare(models[0], model) for model in models[1:]]
    marked = sorted({i for row in changes for i in row})
    colors = [[round(255*c) for c in colorsys.hsv_to_rgb((i*.618034)%1, .55, .96)]
              if p['hair'] else [160, 169, 184] for i, p in enumerate(models[0].parts)]
    out.mkdir(parents=True, exist_ok=False)
    data = dict(schema='vroid-hair-geometry-v1', focus_mm=focus, pitch_mm=pitch,
                frame='head-relative mm, +Y up, rear camera at -Z, screen right is -X',
                grid_mm=[grid.x[-1], grid.y[0]], marked=marked, colors=colors, models=[])
    baseline = None
    levels = np.linspace(focus[0], focus[1], 25)
    for n, model in enumerate(models):
        folder = out/str(n)
        folder.mkdir()
        view = project(model, grid)
        report, pairs, seg = summarize(model, grid, view, focus, baseline)
        if baseline is None:
            baseline = view
        report.update(file=paths[n].name, changed_parts=changes[n-1] if n else [],
                      marked_crossing_mm=round(float(np.linalg.norm(seg[:, 0]-seg[:, 1], axis=1)[
                          np.isin(pairs, marked).any(axis=1)].sum()), 3))
        maps(folder, grid, model, view, colors, focus, marked, seg, pairs)
        np.savez_compressed(folder/'crossings.npz', parts=pairs, endpoints_mm=seg)
        slices = []
        for y in levels:
            ids, lines = sections(model.triangles, y)
            coords = lines[:, :, [0, 2]].reshape(-1, 4)
            keep = (coords[:, [0, 2]].min(1) < 200) & (coords[:, [0, 2]].max(1) > -200)
            rows = [[int(i), *line] for i, line in zip(model.labels[ids[keep]], coords[keep].round(3).tolist())]
            slices.append(dict(y_mm=round(float(y), 3), lines=rows))
        (folder/'sections.json').write_text(json.dumps(slices, separators=(',', ':')), encoding='utf8')
        data['models'].append(report)
        print(paths[n].name, report['hair_primitives'], 'hair parts, gap mm2', report['gap_mm2'], flush=True)
    (out/'report.json').write_text(json.dumps(data, indent=1, ensure_ascii=False, allow_nan=False), encoding='utf8')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vrm', type=Path, nargs='+', help='Baseline first, then matching variants')
    parser.add_argument('--out', type=Path, required=True, help='New directory')
    parser.add_argument('--pitch', type=float, default=1., help='Grid spacing in mm (0.5 to 4)')
    parser.add_argument('--focus', nargs=3, type=float, default=[-130., -35., 45.],
                        metavar=('LOW_Y', 'HIGH_Y', 'HALF_WIDTH'), help='Head-relative mm')
    args = parser.parse_args()
    run(args.vrm, args.out, args.focus, args.pitch)
    from tools.hair_report import render
    render(args.out)


if __name__ == '__main__':
    main()
