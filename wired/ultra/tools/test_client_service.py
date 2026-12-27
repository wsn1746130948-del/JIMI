"""Offline lifecycle checks. No Activity, Python runtime or account is started."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import rig
finally:
    sys.path.pop(0)


class ClientTests(unittest.TestCase):
    def test_private_service_in_main_process(self):
        app = ET.parse(rig.ROOT / 'host/manifest.xml').find('application')
        name = rig.A + 'name'
        declaration, = [s for s in app.findall('service')
                         if s.get(name) == 'dev.wired.ultra.RigClientService']
        self.assertEqual(declaration.get(rig.A + 'exported'), 'false')
        self.assertIsNone(declaration.get(rig.A + 'process'))
        self.assertFalse(declaration.findall('intent-filter'))

    def test_staged_activity_reuses_client_or_fails_closed_on_upstream_change(self):
        original = 'package com.flet.jimi\nclass MainActivity : FlutterActivity()'
        staged = rig.client_activity(original)
        self.assertIn('package ' + rig.ID, staged)
        self.assertIn('RigClientService.forActivity(context)', staged)
        self.assertIn('shouldDestroyEngineWithHost(): Boolean = false', staged)
        self.assertIn('dev.wired.ultra.RigNavigation(this, false)', staged)
        self.assertIn('super.onPostResume()\n        navigation?.apply()', staged)
        self.assertIn('if (hasFocus) navigation?.apply()', staged)
        self.assertIn('navigation?.close()', staged)
        self.assertNotIn('executeDartEntrypoint', staged)
        with self.assertRaises(ValueError):
            rig.client_activity(original.replace('FlutterActivity', 'OtherActivity'))

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'Java toolchain unavailable')
    def test_engine_ownership_and_asynchronous_binding(self):
        # Exercise the production class body unchanged, against a minimal set
        # of local collaborators. Queue binder replies so stale callbacks can
        # be delivered after release or process death.
        source = rig.read(rig.ROOT / 'android_src/dev/wired/ultra/RigClientService.java')
        source = re.sub(r'^(?:package |import (?:android|io)\.).*$', '', source, flags=re.M)
        scratch = rig.ROOT / 'build'
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            path = Path(tmp) / 'RigClientService.java'
            path.write_text(source + HARNESS, encoding='utf-8')
            subprocess.run(['javac', '-encoding', 'UTF-8', '-proc:none', path.name],
                           cwd=tmp, check=True, timeout=30)
            for order in ('home', 'activity'):
                subprocess.run(['java', '-ea', '-cp', '.', 'Check', order],
                               cwd=tmp, check=True, timeout=15)


HARNESS = r"""
class Check {
    public static void main(String[] args) throws Exception {
        boolean homeFirst = args[0].equals("home");
        RigClientService app = new RigClientService();
        File panel = new File("rig-panel-status.json"), ai = new File("rig-ai-status.json");
        panel.createNewFile();
        ai.createNewFile();
        FlutterEngine first = homeFirst ? null : RigClientService.forActivity(app);
        assert RigClientService.connect(app);
        assert RigClientService.connect(app);
        assert app.binds == 1 && !RigClientService.connected();
        IBinder binder = app.onBind(new Intent(app, RigClientService.class));
        assert !panel.exists() && !ai.exists();
        assert FlutterEngine.count == 1 && DartExecutor.runs == (homeFirst ? 1 : 0);
        app.current.onServiceConnected(null, binder);
        assert !RigClientService.connected();
        Runnable late = Messenger.reply;
        RigClientService.release(app);
        late.run();
        assert !RigClientService.connected() && app.unbinds == 1;
        assert RigClientService.connect(app);
        app.current.onServiceConnected(null, binder);
        Messenger.reply.run();
        assert RigClientService.connected() && RigClientService.matches(Process.myPid());
        assert !RigClientService.matches(Process.myPid()+1);
        ((Messenger)binder).alive = false;
        assert !RigClientService.connected() && !RigClientService.matches(Process.myPid());
        app.current.onServiceDisconnected(null);
        panel.createNewFile();
        IBinder next = app.onBind(null);
        assert panel.exists();
        assert next != null;
        FlutterEngine attached = RigClientService.forActivity(app);
        assert first == null || first == attached;
        assert FlutterEngine.count == 1 && DartExecutor.runs == (homeFirst ? 1 : 0);
        Handler.idle.run();
        assert app.unbinds == 2 && !RigClientService.connected();
        RigClientService.release(app);
        assert app.unbinds == 2;
    }
}
class Context {
    int binds, unbinds;
    ServiceConnection current;
    Context getApplicationContext() { return this; }
    File getFilesDir() { return new File("."); }
    Context getResources() { return this; }
    DisplayMetrics getDisplayMetrics() { return new DisplayMetrics(); }
    boolean bindService(Intent i, ServiceConnection c, int flags) {
        current = c; binds++; return true;
    }
    void unbindService(ServiceConnection c) { assert current == c; unbinds++; current = null; }
}
abstract class Service extends Context {
    static final int BIND_AUTO_CREATE = 1;
    abstract IBinder onBind(Intent i);
}
class ComponentName {}
class Intent { Intent(Context c, Class<?> type) {} }
interface ServiceConnection {
    void onServiceConnected(ComponentName n, IBinder s);
    void onServiceDisconnected(ComponentName n);
    void onBindingDied(ComponentName n);
    void onNullBinding(ComponentName n);
}
class Process { static int myUid() { return 10; } static int myPid() { return 427; } }
class RemoteException extends Exception {}
interface IBinder { boolean isBinderAlive(); }
class Messenger implements IBinder {
    static Runnable reply;
    boolean alive = true;
    Handler handler;
    Messenger(Handler h) { handler = h; }
    Messenger(IBinder b) { handler = ((Messenger)b).handler; }
    IBinder getBinder() { return this; }
    public boolean isBinderAlive() { return alive; }
    void send(Message message) throws RemoteException {
        if (message.replyTo == null) reply = () -> handler.callback.handle(message);
        else handler.callback.handle(message);
    }
}
class Message {
    int arg1, what, sendingUid = Process.myUid();
    Messenger replyTo;
    static Message obtain(Object obj, int id) { return obtain(obj, id, 0, 0); }
    static Message obtain(Object obj, int id, int pid, int arg) {
        Message m = new Message(); m.what = id; m.arg1 = pid; return m;
    }
}
class Handler {
    interface Callback { boolean handle(Message m); }
    static Runnable idle;
    Callback callback;
    Handler(Looper l) {}
    Handler(Looper l, Callback c) { callback = c; }
    void removeCallbacks(Runnable r) { if (r == idle) idle = null; }
    void postDelayed(Runnable r, long t) { idle = r; }
}
class Looper { static Looper getMainLooper() { return null; } }
class DisplayMetrics { float density = 2.5f; int widthPixels = 1080, heightPixels = 2160; }
class FlutterRenderer {
    static class ViewportMetrics {
        float devicePixelRatio;
        int width, minWidth, maxWidth, height, minHeight, maxHeight;
    }
    void setViewportMetrics(ViewportMetrics m) { assert m.width == 1080 && m.height == 2160; }
}
class FlutterInjector {
    static FlutterInjector instance() { return new FlutterInjector(); }
    FlutterInjector flutterLoader() { return this; }
    String findAppBundlePath() { return "local"; }
}
class DartExecutor {
    static int runs;
    Object getBinaryMessenger() { return null; }
    void executeDartEntrypoint(DartEntrypoint entry) { runs++; }
    static class DartEntrypoint {
        DartEntrypoint(String p, String entry) { assert entry.equals("rigClient"); }
    }
}
class FlutterEngine {
    static int count;
    FlutterEngine(Context c) { count++; }
    FlutterRenderer getRenderer() { return new FlutterRenderer(); }
    DartExecutor getDartExecutor() { return new DartExecutor(); }
    FlutterEngine getLifecycleChannel() { return this; }
    void appIsPaused() {}
}
class MethodChannel {
    interface Callback { void handle(MethodChannel call, MethodChannel result); }
    MethodChannel(Object m, String name) {}
    void setMethodCallHandler(Callback c) {}
    String method;
    void notImplemented() {}
    void success(Object value) {}
}
"""


if __name__ == '__main__':
    unittest.main()
