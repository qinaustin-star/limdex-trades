"""Add installation instructions and dependency notices to a staged desktop build."""
from pathlib import Path
from importlib import metadata
import argparse
import re
import shutil
import sys

from desktop_release import EXE, NAME, NOTICES, PRODUCT, TRADE, validate
from release_files import ROOT, write_archive


def prepare(executable):
    package = ROOT / 'dist'
    if executable != EXE:
        raise RuntimeError(f"Expected {EXE}")
    members, provenance = validate()

    sections = [
        'THIRD-PARTY NOTICES\n\n'
        'The following packages are pinned in the build/runtime environment.\n'
        'Their notices do not change the license of the application or other components.\n'
        'Build-only packages are included for completeness.\n'
        'Native libraries such as WebView2, Windows runtimes and any bundled curl components\n'
        'retain their own terms. Check those terms separately before redistribution.\n'
        'The included certifi sources are available under _internal/certifi.\n'
        'The pinned proxy_tools metadata declares MIT but the source header states\n'
        '"(c) 2013 by Armin Ronacher (adapted by Jonathan Tushman 2014)" and BSD.\n'
        'Its missing license remains unresolved. The executable uses an original Limdex\n'
        'module_property implementation instead of distributing that dependency.\n'
    ]
    if TRADE:
        sections.append('See _internal/tqdm for the included tqdm sources.\n')
    else:
        sections.append(
            'pystray is licensed under the GNU LGPL v3 or later. Its installed Python source\n'
            'is in _internal/pystray and can be replaced with a compatible modified version.\n'
            'Close Market before replacing files. Keep a backup of the original folder.\n'
            'See the pystray entry below for COPYING and COPYING.LGPL.\n')
    for line in (ROOT / 'requirements.lock.txt').read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'([A-Za-z0-9_.-]+)==([^\s]+)', line.strip())
        if not line.strip() or line.strip().startswith("#"):
            continue
        if not match:
            raise RuntimeError("Unpinned entry in release lockfile")
        name, version = match.groups()
        distribution = metadata.distribution(name)
        if distribution.version != version:
            raise RuntimeError(f'Installed version does not match the lockfile: {name}')
        info = distribution.metadata
        sections.append(f'\n{"=" * 72}\n{name} {version}\n')
        sections.append(f"Version and available source files: https://pypi.org/project/{name}/{version}/#files\n")
        for key in ('License-Expression', 'License', 'Home-page', 'Project-URL'):
            for value in info.get_all(key, []):
                sections.append(f'{key}: {value}\n')
        for value in info.get_all('Classifier', []):
            if value.startswith('License ::'):
                sections.append(value + '\n')
        for item in sorted(distribution.files or [], key=str):
            lower = str(item).lower()
            if not (any(word in item.name.lower() for word in ('license', 'licence')) or item.name.lower().startswith(('copying', 'notice'))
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
        f'{PRODUCT} for Windows x64\n\n'
        'Check the ZIP hash against the publisher before opening any file.\n'
        f'Extract the entire ZIP into a fresh writable folder, then open {executable}.\n'
        'Startup may contact providers. Use only your own account and leave optional helpers off.\n'
        'For the optional integration, extract this ZIP into ' +
        ('Trade Bot Ecosystem\\dist.\n' if TRADE else 'Rolimons Ecosystem\\dist.\n') +
        'Keep the executable beside its _internal folder. Enter your own settings in the app.\n'
        'For an upgrade, close the app and back up the entire old folder first.\n'
        'Copy only the required data to a fresh installation. To roll back, restore the entire backup.\n'
        'Keep settings and private logs local. Never share them.\n'
        'See BUILD.json for the source commit and SHA256SUMS.txt for individual files.\n'
        'No account settings, credentials, saved queues, or other runtime user data are included.\n'
    )
    tiers = ROOT / 'resources/Values.txt'
    if TRADE:
        members.add("resources/Values.txt")
        (package / 'resources').mkdir(exist_ok=True)
        shutil.copyfile(tiers, package / 'resources/Values.txt')
        instructions += (
            '\nBefore using drop detection, review resources/Values.txt. Create a data folder\n'
            'beside the executable and copy the tier file there as data/Values.txt.\n'
        )
    instructions += '\nSee LICENSE, ATTRIBUTION.txt, and THIRD_PARTY_NOTICES.txt for component notices.\n'
    (package / 'README.txt').write_text(instructions, encoding='utf-8')
    write_archive(package, members | NOTICES, ROOT / f"build/release/{NAME}-windows-x64.zip", provenance)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, choices=(EXE,))
    prepare(parser.parse_args().exe)
