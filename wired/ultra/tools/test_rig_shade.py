"""Exercise the real shade reader against offline Android service stubs."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class RigShadeTests(unittest.TestCase):
    def test_switch_readings_and_broadcasts(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "android_src/dev/wired/ultra/RigShade.java").read_text(encoding="utf-8")
        source = re.sub(r"^(?:package |import android\.).*$", "", source, flags=re.M)
        scratch = root / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            path = Path(cwd) / "RigShade.java"
            path.write_text(source + HARNESS, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                           cwd=cwd, check=True, timeout=30)
            for case in ("states", "permissions", "hotspot"):
                with self.subTest(case=case):
                    subprocess.run(["java", "-ea", "-cp", ".", "Check", case],
                                   cwd=cwd, check=True, timeout=15)


HARNESS = r"""
class Check {
    static final Context home = new Context();
    static int changes;
    static final RigShade shade = new RigShade(() -> changes++);
    static Map<String,Object> read() {
        Map<String,Object> data = new java.util.HashMap<>();
        shade.read(home, data);
        return data;
    }
    static void expect(Map<String,Boolean> expected) {
        Map<String,Object> result = read();
        assert result.equals(expected) : result + " != " + expected;
    }
    static void ap(int mode, int state, Boolean expected) {
        int before = changes;
        shade.onReceive(home, new Intent(mode, state));
        assert changes == before + (mode == 1 ? 1 : 0);
        assert java.util.Objects.equals(read().get("hotspot"), expected) : read();
    }
    public static void main(String[] args) {
        shade.attach(home);
        switch (args[0]) {
            case "states":
                expect(Map.of("wifi", true, "bluetooth", false, "dnd", false));
                home.wifi.state = 1;
                home.bt.adapter.state = 12;
                for (int filter : new int[]{2, 3, 4}) {
                    home.dnd.filter = filter;
                    expect(Map.of("wifi", false, "bluetooth", true, "dnd", true));
                }
                home.dnd.filter = 0;
                for (int direction : new int[]{0, 2}) {
                    home.wifi.state = direction;
                    home.bt.adapter.state = 11 + direction;
                    expect(Map.of("wifiChanging", true, "bluetoothChanging", true));
                }
                home.wifi.state = 4;
                home.bt.adapter = null;
                expect(Map.of());
                break;
            case "permissions":
                home.denied = WifiManager.class;
                expect(Map.of("bluetooth", false, "dnd", false));
                home.denied = BluetoothManager.class;
                expect(Map.of("wifi", true, "dnd", false));
                home.denied = NotificationManager.class;
                expect(Map.of("wifi", true, "bluetooth", false));
                break;
            case "hotspot":
                assert !read().containsKey("hotspot");
                ap(2, 13, null);  // local-only hotspot
                ap(1, 12, null);  // enabling
                ap(1, 13, true);
                ap(2, 11, true);
                ap(-1, 11, true); // missing mode
                ap(1, 10, null);  // disabling
                ap(1, 11, false);
                ap(1, 14, false); // failed
                break;
            default: throw new AssertionError(args[0]);
        }
    }
}

class WifiManager {
    static final String WIFI_STATE_CHANGED_ACTION = "wifi";
    static final int WIFI_STATE_DISABLING=0, WIFI_STATE_DISABLED=1, WIFI_STATE_ENABLING=2, WIFI_STATE_ENABLED=3;
    int state = WIFI_STATE_ENABLED;
    int getWifiState() { return state; }
}
class BluetoothAdapter {
    static final String ACTION_STATE_CHANGED = "bluetooth";
    static final int STATE_OFF=10, STATE_TURNING_ON=11, STATE_ON=12, STATE_TURNING_OFF=13;
    int state = STATE_OFF;
    int getState() { return state; }
}
class BluetoothManager {
    BluetoothAdapter adapter = new BluetoothAdapter();
    BluetoothAdapter getAdapter() { return adapter; }
}
class NotificationManager {
    static final String ACTION_INTERRUPTION_FILTER_CHANGED = "dnd";
    static final int INTERRUPTION_FILTER_ALL=1, INTERRUPTION_FILTER_PRIORITY=2,
            INTERRUPTION_FILTER_NONE=3, INTERRUPTION_FILTER_ALARMS=4;
    int filter = INTERRUPTION_FILTER_ALL;
    int getCurrentInterruptionFilter() { return filter; }
}
class PowerManager { static final String ACTION_POWER_SAVE_MODE_CHANGED = "save"; }
class Build { static class VERSION { static int SDK_INT = 33; } }
class Context {
    static final int RECEIVER_NOT_EXPORTED = 4;
    WifiManager wifi = new WifiManager();
    BluetoothManager bt = new BluetoothManager();
    NotificationManager dnd = new NotificationManager();
    Class<?> denied;
    <T> T getSystemService(Class<T> type) {
        if (type == denied) throw new SecurityException();
        return type.cast(type == WifiManager.class ? wifi : type == BluetoothManager.class ? bt : dnd);
    }
    void registerReceiver(BroadcastReceiver receiver, IntentFilter filter, int... flags) {
        assert filter.actions.contains(Intent.AP);
    }
}
abstract class BroadcastReceiver {
    abstract void onReceive(Context context, Intent intent);
    boolean isInitialStickyBroadcast() { return false; }
}
class IntentFilter {
    java.util.Set<String> actions = new java.util.HashSet<>();
    IntentFilter(String action) { addAction(action); }
    void addAction(String action) { actions.add(action); }
}
class Intent {
    static final String AP = "android.net.wifi.WIFI_AP_STATE_CHANGED";
    final Map<String,Integer> extras;
    Intent(int mode, int state) {
        extras = mode < 0 ? Map.of("wifi_state", state)
                : Map.of("android.net.wifi.extra.WIFI_AP_MODE", mode, "wifi_state", state);
    }
    String getAction() { return AP; }
    int getIntExtra(String key, int fallback) { return extras.getOrDefault(key, fallback); }
}
"""
