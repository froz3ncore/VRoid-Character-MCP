# SPDX-License-Identifier: GPL-3.0-or-later
"""Background recipe runner for an existing Blender scene. No application server."""
import argparse
import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pipeline/blender-addons'))
from flow_hair import build


def main():
    if not bpy.app.background:
        raise RuntimeError('Start with blender --background --disable-autoexec')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recipe', type=Path, required=True)
    parser.add_argument('--support', action='append', default=[], help='Scene mesh, repeatable')
    parser.add_argument('--material', help='Existing material name')
    parser.add_argument('--out', type=Path, required=True, help='New directory')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if args.out.exists():
        parser.error('Choose a new output directory')
    recipe = json.loads(args.recipe.read_text(encoding='utf-8-sig'))
    supports = [bpy.context.view_layer.objects[name] for name in args.support]
    mat = bpy.data.materials[args.material] if args.material else None
    col, report = build(bpy.context, recipe, supports, mat)
    args.out.mkdir(parents=True)
    path = args.out.resolve()/'hair.blend'
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    if 'FINISHED' not in status:
        raise RuntimeError('Blender failed to save')
    data = dict(collection=col.name, supports=args.support, guides=report)
    (args.out/'report.json').write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                        encoding='utf-8')
    print(f'{len(report)} sheets → {path}')


if __name__ == '__main__':
    main()
