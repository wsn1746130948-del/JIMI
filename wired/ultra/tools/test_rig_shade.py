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
            for case in ("states", "permissions", "hotspot", "ssid", "privacy", "roaming"):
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
        shade.read(home, data, true);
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
            case "ssid":
                // A connected Wi-Fi LAN does not need an Internet capability,
                // public validation or to be the system's default network.
                home.network.info.state = NetworkInfo.State.CONNECTED;
                for (String value : new String[]{"\"Cafe\"", "Cafe", " \"Cafe\" "}) {
                    home.wifi.link.name = value;
                    assert "Cafe".equals(read().get("wifiSsid"));
                }
                home.wifi.link.name = "\"楼下\"客厅\" 🌊\"";
                assert "楼下\"客厅\" 🌊".equals(read().get("wifiSsid"));
                home.wifi.link.name = "\"A\nB\u202eC\u2066D\"";
                assert "A BCD".equals(read().get("wifiSsid"));
                home.wifi.link.name = "\"12345678901234567890123456789012\"";
                assert "12345678901234567890123456789012".equals(read().get("wifiSsid"));
                for (String value : new String[]{null, "", " ", "\"\"", "<unknown ssid>",
                        "\"<UNKNOWN SSID>\"", "\u200e\r\n"}) {
                    home.wifi.link.name = value;
                    assert !read().containsKey("wifiSsid");
                }
                home.wifi.link.name = "\"Test\"";
                home.wifi.link.state = SupplicantState.ASSOCIATING;
                assert !read().containsKey("wifiSsid");
                home.wifi.link = null;
                assert !read().containsKey("wifiSsid");
                break;
            case "privacy":
                home.network.info.state = NetworkInfo.State.CONNECTED;
                Map<String,Object> data = new java.util.HashMap<>();
                data.put("wifiSsid", "old");
                shade.read(home, data, false);
                assert !data.containsKey("wifiSsid");
                home.permission = false;
                assert !read().containsKey("wifiSsid");
                home.permission = true;
                home.location.on = false;
                assert !read().containsKey("wifiSsid");
                home.location.on = true;
                home.lock.locked = true;
                assert !read().containsKey("wifiSsid");
                home.lock.locked = false;
                home.lock.keyguard = true;
                assert !read().containsKey("wifiSsid");
                home.lock.keyguard = false;
                home.power.awake = false;
                assert !read().containsKey("wifiSsid");
                home.power.awake = true;
                for (int state : new int[]{0, 1, 2, 4}) {
                    home.wifi.state = state;
                    assert !read().containsKey("wifiSsid");
                }
                home.wifi.state = 3;
                home.denied = ConnectivityManager.class;
                expect(Map.of("wifi", true, "bluetooth", false, "dnd", false));
                assert home.wifi.reads == 0;
                home.denied = null;
                home.wifi.restricted = true;
                expect(Map.of("wifi", true, "bluetooth", false, "dnd", false));
                assert home.wifi.reads == 1;
                break;
            case "roaming":
                Intent transition = new Intent(WifiManager.NETWORK_STATE_CHANGED_ACTION);
                assert !read().containsKey("wifiSsid");
                home.network.info.state = NetworkInfo.State.CONNECTING;
                assert Boolean.TRUE.equals(read().get("wifiChanging"));
                assert !read().containsKey("wifiSsid");
                assert home.wifi.reads == 0;
                home.network.info.state = NetworkInfo.State.CONNECTED;
                shade.onReceive(home, transition);
                assert changes == 1 && home.wifi.reads == 0;
                assert "A".equals(read().get("wifiSsid"));
                home.wifi.duringRead = () -> shade.onReceive(home, transition);
                assert !read().containsKey("wifiSsid");
                home.wifi.duringRead = null;
                home.wifi.link.name = "\"B\"";
                assert "B".equals(read().get("wifiSsid"));
                home.wifi.duringRead = () -> home.lock.locked = true;
                assert !read().containsKey("wifiSsid");
                home.lock.locked = false;
                home.wifi.duringRead = null;
                home.network.info.state = NetworkInfo.State.DISCONNECTED;
                assert !read().containsKey("wifiSsid");
                break;
            default: throw new AssertionError(args[0]);
        }
    }
}

class WifiManager {
    static final String WIFI_STATE_CHANGED_ACTION = "wifi";
    static final String NETWORK_STATE_CHANGED_ACTION = "network";
    static final String UNKNOWN_SSID = "<unknown ssid>";
    static final int WIFI_STATE_DISABLING=0, WIFI_STATE_DISABLED=1, WIFI_STATE_ENABLING=2, WIFI_STATE_ENABLED=3;
    int state = WIFI_STATE_ENABLED;
    int getWifiState() { return state; }
    int reads;
    boolean restricted;
    Runnable duringRead;
    WifiInfo link = new WifiInfo();
    WifiInfo getConnectionInfo() {
        reads++;
        if (restricted) throw new SecurityException();
        if (duringRead != null) duringRead.run();
        return link;
    }
}
enum SupplicantState { COMPLETED, ASSOCIATING }
class WifiInfo {
    String name = "\"A\"";
    SupplicantState state = SupplicantState.COMPLETED;
    SupplicantState getSupplicantState() { return state; }
    String getSSID() { return name; }
}
class ConnectivityManager {
    static final int TYPE_WIFI = 1;
    final NetworkInfo info = new NetworkInfo();
    NetworkInfo getNetworkInfo(int type) { assert type == TYPE_WIFI; return info; }
}
class NetworkInfo {
    enum State { CONNECTING, CONNECTED, DISCONNECTED }
    State state = State.DISCONNECTED;
    State getState() { return state; }
    boolean isConnected() { return state == State.CONNECTED; }
}
class LocationManager {
    static final String MODE_CHANGED_ACTION = "location";
    boolean on = true;
    boolean isLocationEnabled() { return on; }
}
class KeyguardManager {
    boolean locked, keyguard;
    boolean isDeviceLocked() { return locked; }
    boolean isKeyguardLocked() { return keyguard; }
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
class PowerManager {
    static final String ACTION_POWER_SAVE_MODE_CHANGED = "save";
    boolean awake = true;
    boolean isInteractive() { return awake; }
}
class Manifest { static class permission { static final String ACCESS_FINE_LOCATION = "fine"; } }
class PackageManager { static final int PERMISSION_GRANTED = 0; }
class Build { static class VERSION { static int SDK_INT = 33; } }
class Context {
    static final int RECEIVER_NOT_EXPORTED = 4;
    WifiManager wifi = new WifiManager();
    LocationManager location = new LocationManager();
    KeyguardManager lock = new KeyguardManager();
    PowerManager power = new PowerManager();
    ConnectivityManager network = new ConnectivityManager();
    boolean permission = true;
    int checkSelfPermission(String name) {
        assert name.equals("fine");
        return permission ? 0 : -1;
    }
    BluetoothManager bt = new BluetoothManager();
    NotificationManager dnd = new NotificationManager();
    Class<?> denied;
    <T> T getSystemService(Class<T> type) {
        if (type == denied) throw new SecurityException();
        if (type == LocationManager.class) return type.cast(location);
        if (type == KeyguardManager.class) return type.cast(lock);
        if (type == PowerManager.class) return type.cast(power);
        if (type == ConnectivityManager.class) return type.cast(network);
        return type.cast(type == WifiManager.class ? wifi : type == BluetoothManager.class ? bt : dnd);
    }
    void registerReceiver(BroadcastReceiver receiver, IntentFilter filter, int... flags) {
        assert filter.actions.contains(Intent.AP);
        assert filter.actions.contains(WifiManager.NETWORK_STATE_CHANGED_ACTION);
        assert filter.actions.contains(LocationManager.MODE_CHANGED_ACTION);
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
    String action = AP;
    Intent(String action) { this.action = action; extras = Map.of(); }
    Intent(int mode, int state) {
        extras = mode < 0 ? Map.of("wifi_state", state)
                : Map.of("android.net.wifi.extra.WIFI_AP_MODE", mode, "wifi_state", state);
    }
    String getAction() { return action; }
    int getIntExtra(String key, int fallback) { return extras.getOrDefault(key, fallback); }
}
"""
