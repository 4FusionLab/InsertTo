"""Install a local build in a temporary directory and trace its reference images."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures'


def smoke_test(installed, fixtures):
    # Runs in a fresh isolated interpreter. Import only the extracted product.
    sys.path.insert(0, str(installed))
    from InsertTo import image_trace, trace_primitives

    logo = image_trace.load_image(fixtures / 'transparent-logo.png')
    result = image_trace.trace(image_trace.analyze(logo, 'alpha'), 1, 1, .75, 0)
    if sorted(map(len, result.rings)) != [4, 4]:
        raise ValueError('The installed build lost the transparent logo outline or its hole.')
    sheet = image_trace.load_image(fixtures / 'artwork-sheet.jpg')
    defaults = image_trace.artwork_defaults(sheet)
    if not defaults.is_artwork or defaults.mode != 'light':
        raise ValueError('The installed build did not recognize the light artwork sheet.')
    analysis = image_trace.analyze(sheet, 'ink', defaults.threshold, True)
    result = image_trace.trace(analysis, 1, 1, .65, 0)
    if len(result.rings) != 45 or sum(len(group) == 2 for group in analysis.components) != 9:
        raise ValueError('Expected nine signs with holes and all 27 detached marks.')

    ring = tuple((50 + 30 * math.cos(i * math.tau / 96),
                  50 + 30 * math.sin(i * math.tau / 96)) for i in range(96))
    analysis = image_trace.Analysis(((ring,),))
    linear = image_trace.trace(analysis, 1, 1, .65, 0)
    fitted = trace_primitives.recognize(analysis, linear, 1, 1, .65, True, False)
    if fitted.type_counts != (0, 0, 1, 0):
        raise ValueError('The installed build did not create one circle for a circular outline.')

    stretched = image_trace.trace(analysis, 2, 1, .65, 0)
    elongated = trace_primitives.recognize(analysis, stretched, 2, 1, .65, False, False, True)
    if elongated.type_counts != (0, 0, 0, 1):
        raise ValueError('The installed build did not create an ellipse for a stretched circle.')


def verify(archive):
    expected = archive.with_suffix('.zip.sha256').read_text(encoding='ascii').split()[0]
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError('Package checksum mismatch.')
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(archive) as bundle:
            manifest = json.loads(bundle.read('InsertTo/InsertTo.manifest'))
            if archive.name != f"InsertTo-{manifest['version']}.zip":
                raise ValueError('Archive filename does not match the manifest version.')
            for member in bundle.namelist():
                parts = member.split('/')
                if parts[0] != 'InsertTo' or '..' in parts or '\\' in member:
                    raise ValueError('Unexpected archive member: ' + member)
            bundle.extractall(work)
        subprocess.run([sys.executable, '-I', str(Path(__file__).resolve()),
                        '--installed', work], cwd=work, check=True)
    print(f'Verified installation and PNG/JPEG tracing from {archive.name}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--archive', type=Path)
    source.add_argument('--installed', type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.installed:
        smoke_test(options.installed, FIXTURES)
    else:
        verify(options.archive)
