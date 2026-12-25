"""Build a source-only Blender add-on ZIP. No network or Blender required."""
import argparse
from hashlib import sha1
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ADDON = Path(__file__).resolve().parents[1] / 'pipeline/blender-addons/flow_hair'
# Upstream Git blob identities for the files listed in the add-on's NOTICE.
BLOBS = {
    'COPYING': '94a9ed024d3859793618152ea559a168bbcbb5e2',
    'tressform/deform_surface.py': '78ca43d18570d78b30b24d52011ad0224db67117',
    'tressform/inspect_hair.py': 'f4019067c16766d4747f793522dd51520a212b1c',
    'tressform/inspect_repetition.py': '93d91ac5fa839b204f92062e51ea17054bcb72f0',
    'tressform/measure_flow.py': '4165e32e1653bca4909d1edcc217f04bc31d731e',
    'tressform/render_views.py': '230530a3e5ed18935a3179b5df9db451ae6c2538',
    'tressform/study_layers.py': '56c0cd5e80ea39bbd3e7ce4f09ac7370c3f70b76',
    'tressform/surface.py': 'bf8b7cd0216ef85b6a292ebbad7f51277c71de6d',
}


def package(target):
    contents = {}
    for path in [*BLOBS, 'NOTICE', '__init__.py', 'tressform/__init__.py',
                 'author.py', 'drape.py', 'example.json']:
        data = (ADDON / path).read_bytes()
        if path in BLOBS:
            blob = sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
            if blob != BLOBS[path]:
                raise ValueError(f'Unexpected upstream bytes: {path}')
        contents['flow_hair/' + path] = data
    with ZipFile(target, 'x', ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path, help='New ZIP file path')
    package(parser.parse_args().target)
