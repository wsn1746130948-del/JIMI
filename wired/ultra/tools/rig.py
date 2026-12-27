"""Build the dual-entry JimiRig host from an existing verified local JIMI full release."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from assistant_overlay import patch_payload

ROOT = Path(__file__).resolve().parents[1]
# In a source checkout Ultra lives in <repo>/wired/ultra. Keep explicit
# overrides for maintainers working against a separate verified baseline.
JIMI = Path(os.environ.get('RIG_JIMI', ROOT.parents[1])).resolve()
BASE = JIMI / 'build/animeko-full/release-30123'
WORK = Path(os.environ.get('RIG_WORK', JIMI.parent / 'wired-rig-work')).resolve()
JAVA = Path(os.environ.get('RIG_JDK') or os.environ.get('JAVA_HOME') or WORK / 'jdk21')
HOST = WORK / 'host'
APP = HOST / 'app/android'
FLUTTER = WORK / 'flutter'
SDK = Path(os.environ.get('ANDROID_HOME', Path.home() / 'AppData/Local/Android/Sdk'))
ID = 'dev.wired.jimirig'
KEYS = ROOT / '.local'
OUTPUT = ROOT / 'build/Jimi-0.4.14-arm64.apk'
# Exact full mobile snapshot used by the signed 0.4 hands-free device build.
MOBILE_30123 = 'a1d3cb09fb719bbb4a9ad62ad94f6cb0806b47010e27ad87ad39bdde85569427'
A = '{http://schemas.android.com/apk/res/android}'
ET.register_namespace('android', A[1:-1])
ET.register_namespace('tools', 'http://schemas.android.com/tools')


def read(p):
    return p.read_text(encoding='utf-8')


def write(p, text):
    if not p.exists() or read(p) != text:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8', newline='\n')


def replace_one(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Upstream changed, check overlay for ' + old)
    return text.replace(old, new)


def client_activity(source):
    """The shared runtime belongs to the Ultra host only."""
    source = replace_one(source, 'package com.flet.jimi', 'package ' + ID)
    return replace_one(source, 'class MainActivity : FlutterActivity()', '''
class MainActivity : FlutterActivity() {
    private var navigation: dev.wired.ultra.RigNavigation? = null

    override fun onCreate(state: android.os.Bundle?) {
        super.onCreate(state)
        navigation = dev.wired.ultra.RigNavigation(this, false)
    }

    override fun onPostResume() {
        super.onPostResume()
        navigation?.apply()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) navigation?.apply()
    }

    override fun onDestroy() {
        navigation?.close()
        super.onDestroy()
    }

    override fun provideFlutterEngine(context: android.content.Context) =
        dev.wired.ultra.RigClientService.forActivity(context)

    override fun shouldDestroyEngineWithHost(): Boolean = false
}'''.strip())


# Flet connects its Python bridge from the widget tree. Until the first
# Activity there is no Surface to deliver vsync, so drive bounded warm-up
# frames without sending a single frame to the renderer. Reuse the same
# BootHost, Python runtime and Flet session when the real window attaches.
CLIENT_ENTRY = """
@pragma('vm:entry-point')
void rigClient() {
  final binding = WidgetsFlutterBinding.ensureInitialized();
  _ClientWarmup(binding).start();
  main(const <String>[]);
}

class _ClientWarmup with WidgetsBindingObserver {
  _ClientWarmup(this.binding);
  final WidgetsBinding binding;
  Timer? _frames;
  int _settled = 0;

  void start() {
    if (binding.lifecycleState == AppLifecycleState.resumed) return;
    binding.addObserver(this);
    binding.deferFirstFrame();
    _frames = Timer.periodic(const Duration(milliseconds: 100), (timer) {
      // The first response may register additional Flet services.
      if ((_bootStatus.value.done && ++_settled >= 8) || timer.tick >= 200) {
        timer.cancel();
        unawaited(const MethodChannel('dev.wired.ultra/client')
            .invokeMethod<void>('prepared'));
        return;
      }
      binding.scheduleWarmUpFrame();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed && state != AppLifecycleState.inactive) return;
    binding.removeObserver(this);
    _frames?.cancel();
    binding.allowFirstFrame();
  }
}
"""


def check_base():
    meta = json.loads(read(BASE / 'jimi-prepared.json'))
    if meta['build_number'] != 30123 or meta['upstream'] != 'v6.4.1':
        raise ValueError('Expected full 30123 Animeko host')
    with zipfile.ZipFile(BASE / 'host/app/android/jimiRuntime/serious_python_android.aar') as aar:
        bundle = aar.read('assets/app.zip')
        pinned = os.environ.get('RIG_MOBILE_SNAPSHOT') == '30123'
        if pinned and hashlib.sha256(bundle).hexdigest() != MOBILE_30123:
            raise ValueError('Unrecognized JIMI 30123 payload')
        with zipfile.ZipFile(io.BytesIO(bundle)) as payload:
            for f in payload.namelist():
                if not pinned and '/' not in f and f.endswith('.py') and (JIMI / f).is_file():
                    if (JIMI / f).read_bytes() != payload.read(f):
                        raise ValueError('JIMI snapshot is stale: ' + f)
            if not {'jimitalk_phone.py', 'jimi_assistant_speech.py', 'jimi_oxygen_anime.py'} <= set(payload.namelist()):
                raise ValueError('Incomplete Python client')


def stage():
    check_base()
    if not str(WORK).isascii() or WORK.is_relative_to(JIMI) or WORK.is_relative_to(ROOT.parent):
        raise ValueError('Use a private standalone ASCII build workspace')
    marker = WORK / '.rig-work'
    if WORK.exists() and (not marker.is_file() or read(marker) != str(ROOT)):
        raise ValueError('Refusing another workspace')
    write(marker, str(ROOT))
    source = BASE / 'host'
    if not (WORK / '.staged').exists():
        def ignore(d, names):
            return {n for n in names if n in {'.git','.gradle','.kotlin','.idea','node_modules','__pycache__'}
                    or (n == 'build' and 'src' not in Path(d).relative_to(source).parts)}
        shutil.copytree(source, HOST, ignore=ignore, dirs_exist_ok=True)
        write(WORK / '.staged', str(BASE))
    if read(WORK / '.staged') != str(BASE):
        raise ValueError('Use a new work folder for a different JIMI version')
    src = source / 'app/android'
    gradle = replace_one(read(src / 'build.gradle.kts'), 'applicationId = "com.flet.jimi"', f'applicationId = "{ID}"')
    write(APP / 'build.gradle.kts', gradle)
    manifest = ET.fromstring(read(src/'src/main/AndroidManifest.xml').replace('com.flet.jimi.MainActivity',ID+'.MainActivity'))
    app = manifest.find('application')
    # Keep the embedded client's account and storage contract intact. Exclude
    # temporary IPC and the device-keyed task store from backup and transfer.
    app.set(A+'fullBackupContent', '@xml/rig_local_backup')
    app.set(A+'dataExtractionRules', '@xml/rig_local_transfer')
    for e in [app, *app.findall('activity-alias')]:
        if e.get(A+'label') == 'JIMI':
            e.set(A+'label','Jimi')
    # Keep the original private launcher (and notification target metadata).
    # Android requires the alias target activity to precede its aliases.
    icons = [e for e in app.findall('activity-alias')
             if e.get(A+'targetActivity') == 'com.jimi.updatenative.LauncherEntryActivity']
    if {e.get(A+'name') for e in icons} != {
            '${applicationId}.JimiClassicIcon', '${applicationId}.JimiCatIcon'} or len(icons) != 2:
        raise ValueError('Check the two ordinary JIMI icon aliases')
    bridge = 'dev.wired.ultra.RigIconEntry'
    app.insert(list(app).index(icons[0]), ET.Element('activity', {
        A+'name':bridge, A+'exported':'false', A+'noHistory':'true',
        A+'excludeFromRecents':'true', A+'taskAffinity':'${applicationId}.rig.icon',
        A+'process':':rig_home', A+'theme':'@android:style/Theme.NoDisplay'}))
    for icon in icons:
        icon.set(A+'targetActivity', bridge)
    extra = ET.parse(ROOT/'host/manifest.xml')
    existing = {p.get(A+'name') for p in manifest.findall('uses-permission')}
    for permission in extra.findall('uses-permission'):
        if permission.get(A+'name') not in existing:
            manifest.insert(0, permission)
    app.extend(extra.find('application'))
    manifest.find('queries').extend(extra.find('queries'))
    ET.indent(manifest)
    write(APP/'src/main/AndroidManifest.xml', ET.tostring(manifest,encoding='unicode'))
    kt = Path('src/main/kotlin/com/flet/jimi/MainActivity.kt')
    write(APP/kt, client_activity(read(src/kt)))
    for folder, dest in (('android_src','java'), ('android_res','res')):
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and p.suffix in ('.java','.xml') and 'build' not in p.relative_to(ROOT/folder).parts:
                write(APP/'src/main'/dest/p.relative_to(ROOT/folder),read(p))
    write(APP/'jimi-proguard.pro',read(src/'jimi-proguard.pro')+'\n-keep class dev.wired.ultra.** { *; }\n')
    payload = 'jimiRuntime/serious_python_android.aar'
    # Always begin with the pristine local full client.
    shutil.copyfile(src/payload, APP/payload)
    patch_payload(APP/payload)
    print('Prepared isolated full JIMI + Ultra host',flush=True)


def gradle(compile_only=False):
    if not (JAVA/'bin/java.exe').exists():
        raise ValueError('Missing JDK 21. Specify RIG_JDK')
    KEYS.mkdir(exist_ok=True)
    password = KEYS/'store.secret'
    key = KEYS/'device.p12'
    if not password.exists():
        if key.exists():
            raise ValueError('Missing device signing credentials')
        password.write_text(secrets.token_urlsafe(32), encoding='ascii')
    env = dict(os.environ, JAVA_HOME=str(JAVA), PATH=str(JAVA/'bin')+os.pathsep+os.environ['PATH'],
               GRADLE_USER_HOME=str(BASE.parent/'gradle-cache'),
               FLET_ANDROID_SIGNING_KEY_STORE=str(key), FLET_ANDROID_SIGNING_KEY_ALIAS='jimirig',
               FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD=read(password), FLET_ANDROID_SIGNING_KEY_PASSWORD=read(password))
    cache = Path.home()/'.gradle/caches'
    if (cache/'modules-2').exists():
        env['GRADLE_RO_DEP_CACHE'] = str(cache)
    if not key.exists():
        subprocess.run([JAVA/'bin/keytool.exe','-genkeypair','-alias','jimirig','-keyalg','RSA','-keysize','3072',
                        '-validity','10000','-dname','CN=JimiRig Local Device','-keystore',key,
                        '-storepass:env','FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD'],check=True,env=env)
    task = 'minifyDefaultReleaseWithR8' if compile_only else 'assembleDefaultRelease'
    subprocess.run([HOST/'gradlew.bat','--console=plain','--configure-on-demand','--offline',
                    '-Pani.android.abis=arm64-v8a',':app:android:'+task], cwd=HOST, env=env, check=True)


def flutter():
    src = JIMI / 'build/flutter'
    si = WORK / 'ultra'
    for pk in ['engine_motion', 'engine_core']:
        lib = Path('engine/packages')/pk
        shutil.copytree(ROOT.parent/lib, WORK/lib, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('build','.dart_tool','test','.git'))
    for d in [ROOT, src]:
        out = si if d == ROOT else FLUTTER
        shutil.copytree(d/'lib', out/'lib', dirs_exist_ok=True)
        shutil.copyfile(d/'pubspec.yaml', out/'pubspec.yaml')
    shutil.copytree(ROOT/'assets', si/'assets', dirs_exist_ok=True)
    shutil.copyfile(src/'pubspec.lock', FLUTTER/'pubspec.lock')
    write(FLUTTER/'pubspec.yaml',replace_one(read(src/'pubspec.yaml'), 'dependencies:\n  cupertino_icons:',
         'dependencies:\n  wired_ultra:\n    path: ../ultra\n  cupertino_icons:'))
    # The native window owns navigation visibility. Flet retains the selected
    # theme's status icons after the startup surface.
    boot = 'JimiBootScreen(status: widget.status, errorBuilder: fallback)'
    main = replace_one(read(src/'lib/main.dart'), f'return {boot};',
                       f'return JimiSystemBars(transparentNavigation: true, child: {boot});')
    write(FLUTTER/'lib/main.dart', """import 'package:flutter/services.dart' show MethodChannel;
import 'package:wired_ultra/wired_ultra.dart' show startRigHome;
import 'package:wired_ultra/system_bars.dart' show JimiSystemBars;
import 'package:wired_ultra/rig_voice.dart' show installRigVoice;
""" + main + CLIENT_ENTRY + """

@pragma('vm:entry-point')
Future<void> rigHome(List<String> args) async {
  WidgetsFlutterBinding.ensureInitialized();
  installRigVoice();
  await startRigHome(assetPackage: 'wired_ultra', arguments: args);
}
""")
    write(FLUTTER/'lib/jimi_boot_screen.dart',
          replace_one(read(src/'lib/jimi_boot_screen.dart'),"Text('JIMI',","Text('Jimi',"))
    sdk = shutil.which('flutter.bat')
    if not sdk:
        raise EnvironmentError('Flutter 3.44.8 must be on PATH')
    stamp = read(Path(sdk).parent/'cache/engine.stamp').strip()
    if stamp not in read(BASE / 'flutter-runtime/runtime.json'):
        raise ValueError('Use Flutter SDK matching JIMI native engine')
    subprocess.run([sdk, '--no-version-check', 'pub','get','--offline'],cwd=FLUTTER,check=True)
    out = WORK/'aot'
    subprocess.run([sdk,'--no-version-check','assemble','--output='+str(out),
        '-dTargetFile=lib/main.dart','-dTargetPlatform=android','-dBuildMode=release',
        '-dAndroidArchs=android-arm64','-dMinSdkVersion=27','-dTrackWidgetCreation=false',
        '-dTreeShakeIcons=false','-dDartObfuscation=false',
        'android_aot_bundle_release_android-arm64','aot_android_asset_bundle'],cwd=FLUTTER,check=True)
    aot = out/'arm64-v8a/app.so'
    image = aot.read_bytes()
    if b'rigHome' not in image or b'rigClient' not in image:
        raise ValueError('Dart AOT missing desktop or client entry')
    shutil.copyfile(aot,APP/'jimiRuntime/jniLibs/arm64-v8a/libapp.so')
    shutil.copytree(out/'flutter_assets',APP/'jimiRuntime/assets/flutter_assets',dirs_exist_ok=True)
    print('JimiRig joint ARM64 AOT and assets ready',flush=True)


def verify():
    """Verify the signed artifact, private player boundaries and mobile payload."""
    check_base()
    sys.path.insert(0, str(JIMI))
    from jimi_update_protocol import android_manifest_fingerprint
    from build_apk import verify_native_browser_manifest, verify_apk_architectures
    from assistant_overlay import _phone, _speech, mobile_runtime
    candidates = list((APP/'build/outputs/apk/default/release').glob('*.apk'))
    if len(candidates) != 1:
        raise ValueError('Expected one local release APK')
    apk = candidates[0]
    signer = SDK/'build-tools/36.0.0/lib/apksigner.jar'
    subprocess.run([JAVA/'bin/java.exe','-jar',signer,'verify','--verbose',apk],check=True)
    with zipfile.ZipFile(apk) as opened:
        manifest = opened.read('AndroidManifest.xml')
        verify_native_browser_manifest(manifest, expected_package=ID)
        verify_apk_architectures(opened, ('arm64-v8a',))
        parsed = android_manifest_fingerprint(manifest)
        prefix = b'JIMI-AXML-SEMANTICS-1\0'
        if not parsed.startswith(prefix):
            raise ValueError('Bad binary Android manifest')
        components, permissions, app_label = {}, set(), None
        for item in json.loads(parsed[len(prefix):]):
            if item[0] != 0x102 or item[2] not in ('application','activity','activity-alias','provider','service','uses-permission'):
                continue
            attrs = {v[1]:v[4][1] for v in item[3] if v[0]=='http://schemas.android.com/apk/res/android'}
            if item[2] == 'application':
                app_label = attrs.get('label')
                continue
            if item[2] == 'uses-permission':
                permissions.add(attrs.get('name'))
                continue
            components[attrs.get('name')] = attrs
            if item[2]=='provider' and not str(attrs.get('authorities','')).startswith(ID+'.'):
                raise ValueError('Unexpected shared provider identity')
        launcher = components['dev.wired.ultra.RigHomeActivity']
        assistant = components['dev.wired.ultra.RigAssistActivity']
        if (not assistant.get('exported') or not assistant.get('excludeFromRecents')
                or assistant.get('permission') != 'android.permission.STATUS_BAR_SERVICE'
                or assistant.get('process') != ':rig_home'
                or assistant.get('taskAffinity') == launcher.get('taskAffinity')):
            raise ValueError('Unexpected system assistant task configuration')
        lock = components['dev.wired.ultra.RigLockActivity']
        entry = components['dev.wired.ultra.RigHomeEntry']
        required = {'android.permission.' + name for name in
                    ('SET_WALLPAPER', 'CAMERA', 'MODIFY_AUDIO_SETTINGS', 'WRITE_SETTINGS',
                     'ACCESS_WIFI_STATE', 'ACCESS_FINE_LOCATION', 'ACCESS_COARSE_LOCATION', 'BLUETOOTH')}
        if (not required.issubset(permissions)
                or 'dev.wired.guard.permission.PROFILE' not in permissions
                or lock.get('exported') != 0 or not lock.get('showWhenLocked')
                or lock.get('process') != ':rig_home' or not entry.get('noHistory')
                or entry.get('process') != ':rig_home' or not entry.get('exported')
                or not all(x.get('excludeFromRecents') for x in (entry, lock, launcher))
                or len({x.get('taskAffinity') for x in (entry, lock, launcher)}) != 3):
            raise ValueError('Unexpected desktop or lock screen task configuration')
        if (app_label != 'Jimi' or launcher.get('label') != 'Jimi'
                or entry.get('label') != 'Jimi 桌面' or assistant.get('label') != 'Jimi 助手'
                or any(components[ID+'.'+name].get('label') != 'Jimi'
                       for name in ('JimiClassicIcon', 'JimiCatIcon'))):
            raise ValueError('Unexpected Jimi application, icon, desktop or assistant name')
        service = components['dev.wired.ultra.RigGlobalService']
        for name in ('Assistant', 'Power', 'Privacy', 'Desktop'):
            tile = components['dev.wired.ultra.Rig' + name + 'Tile']
            if (tile.get('permission') != 'android.permission.BIND_QUICK_SETTINGS_TILE'
                    or tile.get('process') != ':rig_home' or not tile.get('exported')):
                raise ValueError('Invalid quick settings tile: ' + name)
        screen = components['dev.wired.ultra.RigScreenService']
        if (screen.get('permission') != 'android.permission.BIND_ACCESSIBILITY_SERVICE'
                or screen.get('process') != ':rig_home'):
            raise ValueError('Invalid screen service binding')
        client = components['dev.wired.ultra.RigClientService']
        if client.get('exported') != 0 or client.get('process', ID) != ID:
            raise ValueError('Client service must be private to the main process')
        if launcher.get('process') != ':rig_home' or service.get('process') != ':rig_home':
            raise ValueError('Desktop process mismatch')
        if service.get('permission') != 'android.permission.BIND_ACCESSIBILITY_SERVICE':
            raise ValueError('Invalid system service binding')
        bridge = 'dev.wired.ultra.RigIconEntry'
        if (components[bridge].get('exported') != 0 or components[bridge].get('process') != ':rig_home'
                or components['com.jimi.updatenative.LauncherEntryActivity'].get('exported') != 0
                or any(components[ID+'.'+name].get('targetActivity') != bridge
                       for name in ('JimiClassicIcon', 'JimiCatIcon'))):
            raise ValueError('Invalid normal icon or private shortcut dispatcher')
        alias = components['com.jimi.oxygen.animeko.FullAnimekoActivity']
        if alias.get('exported') != 0 or components[alias['targetActivity']].get('process') != ':jimi_animeko':
            raise ValueError('Bad Animeko private entry')
        if ID+'.MainActivity' not in components:
            raise ValueError('Missing JIMI client')
        for name in ['assets/licenses/Animeko-AGPL-3.0.txt', 'assets/flutter_assets/NOTICES.Z',
                     'assets/flutter_assets/packages/wired_ultra/assets/dusk.png',
                     'assets/flutter_assets/packages/wired_ultra/assets/frieren.png',
                     'assets/flutter_assets/packages/wired_ultra/assets/frieren-full.png',
                     'assets/flutter_assets/packages/engine_motion/shaders/hydrogen_tabs.frag',
                     'assets/flutter_assets/packages/jimi_update_native/assets/voice_models/model.int8.onnx',
                     *('lib/arm64-v8a/'+x for x in ['libapp.so','libjimi_sherpa.so','libanitorrent.so',
                                                   'libtorrent-rasterbar.so','libonnxruntime.so'])]:
            if not opened.getinfo(name).file_size:
                raise ValueError('Empty required file '+name)
        aot = opened.read('lib/arm64-v8a/libapp.so')
        if any(marker not in aot for marker in (
                b'rigHome', b'rigClient', b'openFullAnimeko', b'dev.wired.ultra/host')):
            raise ValueError('Missing desktop, shared client or player entry')
        with zipfile.ZipFile(BASE/'host/app/android/jimiRuntime/serious_python_android.aar') as aar, \
             zipfile.ZipFile(io.BytesIO(aar.read('assets/app.zip'))) as before, \
             zipfile.ZipFile(io.BytesIO(opened.read('assets/app.zip'))) as after:
            if set(after.namelist()) != set(before.namelist()) | {'rig_assistant.py'}:
                raise ValueError('Unexpected changes in JIMI mobile inventory')
            for name in before.namelist():
                expected = before.read(name)
                if name == 'jimitalk_phone.py':
                    expected = _phone(expected)
                elif name == 'jimi_assistant_speech.py':
                    expected = _speech(expected)
                if after.read(name) != expected:
                    raise ValueError('Diverged from full client: '+name)
            if after.read('rig_assistant.py') != mobile_runtime():
                raise ValueError('Stale or incomplete JimiRig mobile bridge')
            print('Full mobile app payload verified:',len(after.namelist()),'members')
    OUTPUT.parent.mkdir(exist_ok=True)
    shutil.copyfile(apk,OUTPUT.with_suffix('.apk.tmp'))
    OUTPUT.with_suffix('.apk.tmp').replace(OUTPUT)
    with OUTPUT.open('rb') as data:
        digest = hashlib.file_digest(data,'sha256').hexdigest()
    write(OUTPUT.with_suffix('.apk.sha256'),digest+'  '+OUTPUT.name+'\n')
    print('Verified',OUTPUT,OUTPUT.stat().st_size,digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=['stage','compile','flutter','build','package','verify'])
    command = parser.parse_args().step
    if command in ('stage','compile','build'):
        stage()
    if command in ('flutter','build'):
        flutter()
    if command == 'compile':
        gradle(True)
    if command in ('build','package'):
        gradle()
    if command in ('build','package','verify'):
        verify()
