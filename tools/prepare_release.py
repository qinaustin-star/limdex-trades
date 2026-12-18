"""Add installation instructions and dependency notices to a staged desktop build."""
import argparse
import shutil

from desktop_release import EXE, NAME, NOTICES, PRODUCT, TRADE, validate
from release_env import runtime_metadata
from release_files import ROOT, sha256, write_archive
from redistribution import MANIFESTS, TERMS, dependency_notices, local_runtimes, reviewed_notices


def prepare(executable, arch):
    package = ROOT / 'dist'
    if executable != EXE:
        raise RuntimeError(f"Expected {EXE}")
    runtime = runtime_metadata(arch)
    members, provenance = validate(arch)
    provenance.update(runtime)
    import ast
    module = ast.parse((ROOT / "core/updates.py").read_text(encoding="utf-8"))
    provenance["version"], = (ast.literal_eval(node.value) for node in module.body
                              if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "VERSION")

    local_only = local_runtimes(members)
    provenance["terms_sha256"] = sha256(TERMS / MANIFESTS[arch])
    provenance["prerequisites"] = [f"Windows {arch}", f"Visual C++ v14 {arch}", "WebView2 Runtime"]
    sections = [
        "THIRD-PARTY NOTICES\n\n"
        "The project MIT license applies to original Limdex code. Dependencies keep their own terms.\n"
        "This inventory includes build tools as well as shipped components. PyInstaller's\n"
        "bootloader exception covers the embedded bootloader. The tool itself is not shipped.\n"
        "The Microsoft.Web.WebView2 1.0.3856.49 SDK uses BSD 3-Clause terms. WebView2 Runtime\n"
        "and the Visual C++ Redistributable are separate Windows prerequisites.\n"
        "See CPython below for Additional Conditions for this Windows binary build.\n"
        "The Python Windows build includes OpenSSL, licensed under Apache 2.0.\n"
        "Pillow uses FreeType under the FreeType Project License. Portions of this software\n"
        "are copyright The FreeType Project (https://freetype.org). All rights reserved.\n"
        "This software is based in part on the work of the Independent JPEG Group.\n"
        "certifi and its PEM certificate bundle are included in _internal/certifi.\n"
        "The Mozilla Public License 2.0 and upstream notices follow. You may obtain,\n"
        "modify and redistribute the covered files under their applicable terms.\n"
    ]
    if TRADE:
        sections.append("The shipped tqdm sources in _internal/tqdm retain their MPL 2.0 and MIT terms.\n")
    else:
        sections.append(
            "Market uses pystray under LGPL v3 or later. Copyright 2016-2022 Moses Palmér.\n"
            "The AppIndicator backend also carries copyright 2022 Stephan Helma.\n"
            "The full GPL v3 and LGPL v3 are in the pystray section below. With Market closed,\n"
            "you can replace _internal/pystray with an interface-compatible modified version.\n"
            "You may modify that library and reverse engineer the combined work to debug those changes.\n"
            "The curl_cffi binding and the native curl-impersonate library have separate notices.\n")
    sections.extend(reviewed_notices(package, members, arch=arch))
    sections.extend(dependency_notices(ROOT / "requirements.lock.txt"))
    (package / "THIRD_PARTY_NOTICES.txt").write_bytes("".join(sections).encode("utf-8"))
    shutil.copyfile(ROOT / 'LICENSE', package / 'LICENSE')
    shutil.copyfile(ROOT / 'docs/attribution.md', package / 'ATTRIBUTION.txt')
    instructions = (
        f'{PRODUCT} for Windows {arch}\n\n'
        f'Requires Microsoft Visual C++ v14 {arch} and the WebView2 Evergreen Runtime.\n'
        'Install any missing runtime from Microsoft before opening the app.\n'
        f'https://aka.ms/vc14/vc_redist.{arch}.exe\n'
        'https://developer.microsoft.com/en-us/microsoft-edge/webview2/\n'
        'Before use or redistribution, read and agree to the CPython Windows conditions\n'
        'in THIRD_PARTY_NOTICES.txt for the embedded Microsoft components. Distributors\n'
        'must require the same protections from recipients.\n'
        'Limdex is for ages 13+. If you are 13-17, a parent or legal guardian must\n'
        'review and accept the Terms of Use with you before you use Limdex. For Roblox\n'
        "use, they must also accept Roblox's terms on your behalf.\n"
        'These service terms are separate from the MIT license for the source code.\n'
        'Terms of Use (planned site): https://limdex.app/docs-terms.html\n'
        'If unavailable, see "Terms of Use" in the reviewed site source at\n'
        'https://github.com/qinaustin-star/limdex/blob/main/site/guides.json\n'
        'Check the ZIP hash against the publisher before opening any file.\n'
        'Keep new installations away from older data and legacy scripts to avoid automatic import.\n'
        f'Extract the entire ZIP into a fresh writable folder, then open {executable}.\n'
        'Startup may contact providers. Use only your own account and leave optional helpers off.\n'
        'For the optional integration, extract this ZIP into ' +
        ('Trade Bot Ecosystem\\dist.\n' if TRADE else 'Rolimons Ecosystem\\dist.\n') +
        'Keep the executable beside its _internal folder. Enter your own settings in the app.\n'
        'For an upgrade, close the app and back up the entire old folder first.\n'
        'Copy only the required data to a fresh installation. To roll back, restore the entire backup.\n'
        'Keep settings and private logs local. Never share them.\n'
        'To uninstall, stop tasks, quit the app and remove its extracted folder.\n'
        'Review optional browser hosts and shared Discord connections separately.\n'
        'https://github.com/qinaustin-star/limdex-trades/blob/main/docs/setup.md#recovery-and-removal\n'
        'See BUILD.json for the source commit and SHA256SUMS.txt for individual files.\n'
        'No account settings, credentials, saved queues, or other runtime user data are included.\n'
    )
    tiers = ROOT / 'resources/Values.txt'
    if TRADE:
        members.add("resources/Values.txt")
        (package / 'resources').mkdir(exist_ok=True)
        shutil.copyfile(tiers, package / 'resources/Values.txt')
        instructions += (
            '\nDrop detection includes built-in tiers. Existing data/Values.txt overrides\n'
            "still apply to Rolimon's values. Older updaters require resources/Values.txt.\n"
        )
    if not TRADE:
        instructions += (
            '\nMarket uses the replaceable pystray library under LGPL v3 or later.\n'
            'See THIRD_PARTY_NOTICES.txt for GPL and LGPL terms and replacement instructions.\n')
    instructions += '\nSee LICENSE, ATTRIBUTION.txt, and THIRD_PARTY_NOTICES.txt for component notices.\n'
    (package / 'README.txt').write_text(instructions, encoding='utf-8')
    write_archive(package, members | NOTICES, ROOT / f"build/release/{NAME}-windows-{arch}.zip",
                  provenance, local_only=local_only)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, choices=(EXE,))
    parser.add_argument('--arch', choices=MANIFESTS, default='x64', help='Windows package architecture')
    args = parser.parse_args()
    prepare(args.exe, args.arch)
