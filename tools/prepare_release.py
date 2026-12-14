"""Add installation instructions and dependency notices to a staged desktop build."""
from pathlib import Path
from importlib import metadata
import argparse
import hashlib
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def prepare(executable):
    package = ROOT / 'dist'
    exe = package / executable
    if not exe.is_file() or not (package / '_internal').is_dir():
        raise RuntimeError('Build the complete desktop package first')
    if (package / 'data').exists():
        raise RuntimeError('Use a clean package without runtime user data')

    sections = [
        'THIRD-PARTY NOTICES\n\n'
        'The following packages are pinned in the build/runtime environment.\n'
        'Their notices do not change the license of the application or other components.\n'
        'Build-only packages are included for completeness.\n'
    ]
    for line in (ROOT / 'requirements.lock.txt').read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'([A-Za-z0-9_.-]+)==([^\s]+)', line.strip())
        if not match:
            continue
        name, version = match.groups()
        distribution = metadata.distribution(name)
        if distribution.version != version:
            raise RuntimeError(f'Installed version does not match the lockfile: {name}')
        info = distribution.metadata
        sections.append(f'\n{"=" * 72}\n{name} {version}\n')
        for key in ('License-Expression', 'License', 'Home-page', 'Project-URL'):
            for value in info.get_all(key, []):
                sections.append(f'{key}: {value}\n')
        for value in info.get_all('Classifier', []):
            if value.startswith('License ::'):
                sections.append(value + '\n')
        for item in sorted(distribution.files or [], key=str):
            lower = str(item).lower()
            if not ('license' in item.name.lower() or item.name.lower().startswith(('copying', 'notice'))
                    or '/licenses/' in lower):
                continue
            source = Path(distribution.locate_file(item))
            if not source.is_file():
                continue
            raw = source.read_bytes()
            if b'\0' in raw:
                continue
            sections.append(f'\n--- {item} ---\n{raw.decode("utf-8-sig", errors="replace")}\n')

    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if not python_license.is_file():
        raise RuntimeError('CPython license was not found')
    sections.append('\n' + '=' * 72 + '\nCPython\n' + python_license.read_text(encoding='utf-8'))
    (package / 'THIRD_PARTY_NOTICES.txt').write_text(''.join(sections), encoding='utf-8')
    shutil.copyfile(ROOT / 'LICENSE', package / 'LICENSE')
    shutil.copyfile(ROOT / 'docs/attribution.md', package / 'ATTRIBUTION.txt')
    instructions = (
        f'Windows x64\n\nExtract the entire ZIP, then open {executable}.\n'
        'Keep the executable beside its _internal folder. Enter your own settings in the app.\n'
        'For an upgrade, close the app and back up your existing data folder first.\n'
        'No account settings, credentials, saved queues, or other runtime user data are included.\n'
    )
    tiers = ROOT / 'resources/Values.txt'
    if tiers.is_file():
        (package / 'resources').mkdir(exist_ok=True)
        shutil.copyfile(tiers, package / 'resources/Values.txt')
        instructions += (
            '\nBefore using drop detection, review resources/Values.txt. Create a data folder\n'
            'beside the executable and copy the tier file there as data/Values.txt.\n'
        )
    instructions += '\nSee LICENSE, ATTRIBUTION.txt, and THIRD_PARTY_NOTICES.txt for component notices.\n'
    (package / 'README.txt').write_text(instructions, encoding='utf-8')
    (package / 'SHA256SUMS.txt').write_text(hashlib.sha256(exe.read_bytes()).hexdigest() + '  ' + executable + '\n', encoding='utf-8')
    print('Prepared instructions, component attribution, dependency notices, and executable checksum.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, choices=('UnifiedApp.exe', 'RolimonsApp.exe'))
    prepare(parser.parse_args().exe)
