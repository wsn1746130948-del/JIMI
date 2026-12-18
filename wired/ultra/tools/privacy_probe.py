"""Offline, disposable Android 13 privacy probe. No deployment or production signing."""
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import zipfile

import rig


def build():
    source = rig.ROOT / "tools/probe"
    output = rig.ROOT / "build/PrivacyProbe.apk"
    sdk = rig.SDK / "build-tools/36.0.0"
    android = rig.SDK / "platforms/android-36/android.jar"
    bin_dir = rig.JAVA / "bin"
    java = bin_dir / "java.exe"
    signer = sdk / "lib/apksigner.jar"
    if rig.WORK.drive.upper() != "D:" or rig.read(rig.WORK / ".rig-work") != str(rig.ROOT):
        raise ValueError("Expected the existing D-drive staging workspace")
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=rig.WORK, prefix="probe-") as scratch:
        work = Path(scratch)

        def run(*args, env=None):
            subprocess.run(args, cwd=work, check=True, env=env)

        shutil.copyfile(source / "AndroidManifest.xml", work / "AndroidManifest.xml")
        shutil.copyfile(source / "ProbeActivity.java", work / "ProbeActivity.java")
        shutil.copytree(source / "res", work / "res")
        run(sdk / "aapt2.exe", "compile", "--dir", "res", "-o", "resources.zip")
        run(sdk / "aapt2.exe", "link", "-I", android, "--manifest", "AndroidManifest.xml",
            "-o", "unsigned.apk", "resources.zip")
        (work / "classes").mkdir()
        run(bin_dir / "javac.exe", "--release", "8", "-encoding", "UTF-8", "-proc:none",
            "-classpath", android, "-d", "classes", "ProbeActivity.java")
        run(java, "-cp", sdk / "lib/d8.jar", "com.android.tools.r8.D8", "--min-api", "33",
            "--lib", android, "--output", ".", *sorted((work / "classes").rglob("*.class")))
        with zipfile.ZipFile(work / "unsigned.apk", "a") as apk:
            apk.write(work / "classes.dex", "classes.dex")
        run(sdk / "zipalign.exe", "4", "unsigned.apk", "aligned.apk")
        private = dict(os.environ, PROBE_SECRET=secrets.token_urlsafe(32))
        run(bin_dir / "keytool.exe", "-genkeypair", "-alias", "temporary", "-keyalg", "RSA",
            "-keysize", "2048", "-validity", "7", "-storetype", "PKCS12", "-keystore", "probe.p12",
            "-dname", "CN=Disposable Privacy Probe", "-storepass:env", "PROBE_SECRET", env=private)
        run(java, "-jar", signer, "sign", "--ks", "probe.p12", "--ks-key-alias", "temporary",
            "--ks-pass", "env:PROBE_SECRET", "--key-pass", "env:PROBE_SECRET",
            "--out", "probe.apk", "aligned.apk", env=private)
        run(java, "-jar", signer, "verify", "--print-certs", "probe.apk")
        listing = subprocess.check_output([sdk / "aapt.exe", "dump", "permissions", "probe.apk"],
                                          cwd=work, encoding="utf-8")
        permissions = {line.split("'")[1] for line in listing.splitlines()
                       if line.startswith("uses-permission")}
        if permissions != {"android.permission.READ_CONTACTS", "android.permission.READ_CALENDAR"}:
            raise ValueError("Unexpected probe permissions")
        shutil.copyfile(work / "probe.apk", output)
    print("Verified", output, output.stat().st_size)


if __name__ == "__main__":
    build()
