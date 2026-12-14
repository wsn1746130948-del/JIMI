"""Audit a sideload APK with apkanalyzer, apksigner and zipalign on PATH."""

import argparse
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile


def android_attribute(name):
    return '{http://schemas.android.com/apk/res/android}' + name


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sdk_tool(name):
    command = shutil.which(name)
    require(command, f'Missing {name} on PATH. Add Android SDK command-line tools and build-tools.')
    return command


def check_manual(archive):
    """Check the packaged offline handbook against this release's source."""
    source = Path(__file__).resolve().parents[1] / 'packages/engine_motion/doc/manual'
    expected = {path.name: path for path in source.glob('*.md')}
    chapters = {'start', 'core', 'motion', 'glass', 'fusion', 'tabs', 'model',
                'usage', 'vault', 'interop', 'extend', 'design', 'troubleshooting', 'character'}
    required = {f'{chapter}.md' for chapter in chapters}
    require(expected.keys() == required,
            f'Unexpected chapter list in {source}: {sorted(expected.keys() ^ required)}')
    prefix = 'assets/flutter_assets/packages/engine_motion/doc/manual/'
    bundled = {
        unquote(path[len(prefix):]): path
        for path in archive.namelist()
        if path.startswith(prefix) and path.endswith('.md')
    }
    require(expected.keys() == bundled.keys(),
            f'Offline chapters differ: {sorted(expected.keys() ^ bundled.keys())}')
    for name in sorted(expected):
        body = archive.read(bundled[name])
        require(body == expected[name].read_bytes() and body.decode('utf-8').strip(),
                f'Empty or changed offline chapter: {name}')
        print(f'manual/{name}: {len(body)} bytes, matches source')


def check_model_assets(archive):
    """Check the portrait and backdrop against source without extracting images."""
    example = Path(__file__).resolve().parents[1] / 'example'
    for relative in ('assets/model/portrait.jpg', 'assets/model/dusk.webp'):
        source = example / relative
        entry = 'assets/flutter_assets/' + relative
        require(archive.namelist().count(entry) == 1,
                f'Expected exactly one model asset: {entry}')
        data = archive.read(entry)
        if relative.endswith('.jpg'):
            require(data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9'),
                    f'Invalid JPEG envelope: {entry}')
        else:
            require(data.startswith(b'RIFF') and data[8:12] == b'WEBP'
                    and data[12:16] in (b'VP8 ', b'VP8L', b'VP8X')
                    and int.from_bytes(data[4:8], 'little') == len(data) - 8,
                    f'Invalid WebP envelope: {entry}')
        require(source.is_file() and source.read_bytes() == data,
                f'Packaged model asset does not match {source}')
        print(f'{relative}: {len(data)} bytes, matches source, '
              f'SHA-256={hashlib.sha256(data).hexdigest()}')


def check_elf64(archive, path):
    """Check ELF load alignment and writable data next to GNU_RELRO."""
    data = archive.read(path)
    require(len(data) >= 64 and data.startswith(b'\x7fELF\x02\x01'),
            f'{path}: expected a little-endian 64-bit ELF library')
    table_offset, = struct.unpack_from('<Q', data, 32)
    entry_size, count = struct.unpack_from('<HH', data, 54)
    entry = struct.Struct('<IIQQQQQQ')  # Elf64_Phdr
    require(entry_size == entry.size and table_offset + count * entry_size <= len(data),
            f'{path}: invalid ELF program header table')
    page = 16 * 1024
    load_alignments = []
    writable_ranges = []
    relro_ends = []
    for index in range(count):
        kind, flags, offset, addr, _, _, mem_size, align = entry.unpack_from(
            data, table_offset + index * entry_size)
        if kind == 1:  # PT_LOAD
            require(align >= page and align & (align - 1) == 0
                    and (addr - offset) % page == 0,
                    f'{path}: incompatible PT_LOAD alignment at {addr:#x} (align={align:#x})')
            load_alignments.append(align)
            if flags & 2:  # PF_W
                writable_ranges.append((addr, addr + mem_size))
        elif kind == 0x6474e552:  # PT_GNU_RELRO
            relro_ends.append(addr + mem_size)
    require(load_alignments, f'{path}: no PT_LOAD segment')
    for end in relro_ends:
        require(end % page == 0 or not any(lo < end < hi for lo, hi in writable_ranges),
                f'{path}: unaligned GNU_RELRO end {end:#x} before writable data')
    print(f'{path}: min PT_LOAD alignment={min(load_alignments):#x}; RELRO check passed')


def verify(apk, expected_abis):
    signer = subprocess.check_output(
        [sdk_tool('apksigner'), 'verify', '--verbose', '--print-certs', str(apk)],
        text=True,
    )
    manifest = subprocess.check_output(
        [sdk_tool('apkanalyzer'), 'manifest', 'print', str(apk)],
    )
    root = ET.fromstring(manifest)
    package = root.get('package')
    require(package == 'dev.example.engine_acceptance', f'Unexpected package: {package}')
    version = root.get(android_attribute('versionName'))
    version_code = root.get(android_attribute('versionCode'))
    require(version == '0.13.0' and version_code == '24',
            f'Expected 0.13.0 (24); found {version} ({version_code}).')
    sdk = root.find('uses-sdk')
    require(sdk is not None, 'Missing uses-sdk')
    min_sdk = sdk.get(android_attribute('minSdkVersion'))
    target_sdk = sdk.get(android_attribute('targetSdkVersion'))
    require((min_sdk, target_sdk) == ('26', '37'),
            f'Expected minSdk=26, targetSdk=37. Found minSdk={min_sdk}, targetSdk={target_sdk}.')
    name = android_attribute('name')
    permissions = {item.get(name) for item in root if item.tag.startswith('uses-permission')}
    private_permission = package + '.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'
    expected = {'android.permission.PACKAGE_USAGE_STATS', private_permission,
                'android.permission.BLUETOOTH_SCAN', 'android.permission.BLUETOOTH_CONNECT',
                'android.permission.BLUETOOTH_ADVERTISE'}
    ble = [item for item in root.findall('uses-feature') if item.get(name) == 'android.hardware.bluetooth_le']
    require(len(ble) == 1 and ble[0].get(android_attribute('required')) == 'false', 'BLE must be optional')
    scan = next(item for item in root.findall('uses-permission')
                if item.get(name) == 'android.permission.BLUETOOTH_SCAN')
    require(scan.get(android_attribute('usesPermissionFlags')) in ('neverForLocation', '0x10000', '65536'),
            'Expected neverForLocation')
    print('BLE optional; scan neverForLocation')
    require(permissions == expected, f'Unexpected manifest permissions: {permissions}')
    protections = {item.get(name): item.get(android_attribute('protectionLevel'))
                   for item in root.findall('permission')}
    require(protections.get(private_permission) in ('0x2', 'signature'),
            'The private receiver permission must be signature-protected.')
    queries = root.findall('queries')
    require(len(queries) == 1 and [item.tag for item in queries[0]] == ['intent'],
            'Expected a single launcher intent query.')
    launch_query = sorted((item.tag, item.get(name)) for item in queries[0][0])
    require(launch_query == [('action', 'android.intent.action.MAIN'),
                             ('category', 'android.intent.category.LAUNCHER')],
            f'Unexpected package visibility: {launch_query}')
    app = root.find('application')
    require(app is not None and app.get(android_attribute('allowBackup')) == 'false',
            'Expected backup to be disabled.')
    require(app.get(android_attribute('label')) == 'wired', 'Unexpected launcher name')
    require(app.get(android_attribute('debuggable'), 'false') == 'false', 'Debuggable APK')
    subprocess.run([sdk_tool('zipalign'), '-c', '-P', '16', '4', str(apk)], check=True)
    with zipfile.ZipFile(apk) as archive:
        paths = set(archive.namelist())
        check_manual(archive)
        check_model_assets(archive)
        for shader in ('glass_control.frag', 'glass_lens.frag', 'liquid_glass.frag',
                       'glass_fusion.frag'):
            path = f'assets/flutter_assets/packages/engine_motion/shaders/{shader}'
            require(path in paths and archive.getinfo(path).file_size > 0,
                    f'Missing Flutter shader asset: {path}')
            print(f'{shader}: {archive.getinfo(path).file_size} bytes')
        abis = sorted(path.split('/')[1] for path in paths
                      if path.startswith('lib/') and path.endswith('/libapp.so'))
        require(set(abis) == expected_abis, f'Unexpected ABI set: {abis}')
        for abi in expected_abis & {'arm64-v8a', 'x86_64'}:
            for lib in ('libflutter.so', 'libapp.so'):
                require(f'lib/{abi}/{lib}' in paths, f'Missing {abi}/{lib}')
            for path in sorted(paths):
                if path.startswith(f'lib/{abi}/') and path.endswith('.so'):
                    check_elf64(archive, path)
    sha = hashlib.sha256()
    with apk.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            sha.update(block)
    print(signer.rstrip())
    print(f'package={package}\nversion={root.get(android_attribute("versionName"))}')
    print(f'versionCode={root.get(android_attribute("versionCode"))}')
    print(f'minSdk={min_sdk}\ntargetSdk={target_sdk}\nzipalign=16KB')
    print('permissions=' + ', '.join(sorted(permissions)))
    print('visibility=MAIN/LAUNCHER\nallowBackup=false\ndebuggable=false')
    print(f'abis={", ".join(abis)}\nbytes={apk.stat().st_size}\nsha256={sha.hexdigest()}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path)
    parser.add_argument('--arm64-only', action='store_true',
                        help='Expect an arm64-v8a build instead of all three ABIs')
    args = parser.parse_args()
    abis = {'arm64-v8a'} if args.arm64_only else {'arm64-v8a', 'armeabi-v7a', 'x86_64'}
    verify(args.apk, abis)
