"""Build the offline JIMI OS guard with the same local certificate as HOME."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

import rig


def build():
    src = rig.ROOT / 'privacy'
    target = rig.ROOT / 'build/JimiGuard-0.4.5.apk'
    tools = rig.SDK / 'build-tools/36.0.0'
    android = rig.SDK / 'platforms/android-36/android.jar'
    java = rig.JAVA / 'bin/java.exe'
    signer = tools / 'lib/apksigner.jar'
    aapt = tools / 'aapt2.exe'
    if rig.read(rig.WORK / '.rig-work') != str(rig.ROOT):
        raise ValueError('Run rig.py stage first')
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=rig.WORK) as scratch:
        work = Path(scratch)

        def run(*argv, env=None):
            subprocess.run(argv, check=True, cwd=work, env=env)

        for folder in ['src', 'res']:
            shutil.copytree(src / folder, work / folder)
        shutil.copyfile(src / 'AndroidManifest.xml', work / 'AndroidManifest.xml')
        (work / 'assets').mkdir()
        script = rig.read(src / 'assets/mix2.sh')
        rig.write(work / 'assets/mix2.sh', script)
        (work / 'classes').mkdir()
        run(aapt, 'compile', '--dir', 'res', '-o', 'resources.zip')
        run(aapt, 'link', '-I', android, '--manifest', 'AndroidManifest.xml',
            '-A', 'assets', '-o', 'unsigned.apk', 'resources.zip')
        run(rig.JAVA / 'bin/javac.exe', '-encoding', 'UTF-8', '--release', '8', '-classpath',
            android, '-d', 'classes', *sorted((work / 'src').rglob('*.java')))
        run(java, '-cp', tools / 'lib/d8.jar', 'com.android.tools.r8.D8', '--min-api', '33',
            '--lib', android, '--output', '.', *sorted((work / 'classes').rglob('*.class')))
        with zipfile.ZipFile(work / 'unsigned.apk', 'a') as apk:
            apk.write(work / 'classes.dex', 'classes.dex')
            if apk.read('assets/mix2.sh') != script.encode():
                raise ValueError('Unexpected policy payload')
        run(tools / 'zipalign.exe', '4', 'unsigned.apk', 'aligned.apk')
        run(java, '-jar', signer, 'sign', '--ks', rig.KEYS / 'device.p12', '--ks-key-alias',
            'jimirig', '--ks-pass', 'env:GUARD_SIGN', '--key-pass', 'env:GUARD_SIGN',
            '--out', 'signed.apk', 'aligned.apk',
            env=dict(os.environ, GUARD_SIGN=rig.read(rig.KEYS / 'store.secret')))
        run(java, '-jar', signer, 'verify', '--print-certs', 'signed.apk')
        perms = subprocess.check_output([tools / 'aapt.exe', 'dump', 'permissions', 'signed.apk'],
                                        cwd=work, encoding='utf-8')
        granted = {line.split("'")[1] for line in perms.splitlines() if line.startswith('uses-permission:')}
        if granted != {'android.permission.QUERY_ALL_PACKAGES', 'android.permission.HIDE_OVERLAY_WINDOWS',
                       'android.permission.REORDER_TASKS'}:
            raise ValueError('Unexpected permissions: ' + perms)
        shutil.copyfile(work / 'signed.apk', target)
        print('Verified', target, target.stat().st_size)


if __name__ == '__main__':
    build()
