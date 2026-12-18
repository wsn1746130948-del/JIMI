package dev.wired.ultra;

import android.Manifest;
import android.app.KeyguardManager;
import android.app.NotificationManager;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.location.LocationManager;
import android.net.ConnectivityManager;
import android.net.NetworkInfo;
import android.net.wifi.SupplicantState;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.PowerManager;

import java.util.Map;

/** Read the switch positions without scanning networks or paired devices. */
final class RigShade extends BroadcastReceiver {
    // LineageOS 20 sends this protected, non-sticky broadcast for Soft AP.
    // Keep the receiver attached while Settings covers HOME. Never persist
    // the last state across process restarts or infer it from Wi-Fi connectivity.
    private static final String AP_CHANGED = "android.net.wifi.WIFI_AP_STATE_CHANGED";
    private static final String AP_MODE = "android.net.wifi.extra.WIFI_AP_MODE";
    private static final int TETHERED = 1;
    private final Runnable changed;
    private volatile Boolean hotspot;
    private volatile int wifiGeneration;

    RigShade(Runnable changed) {
        this.changed = changed;
    }

    void attach(Context context) {
        IntentFilter filter = new IntentFilter(WifiManager.WIFI_STATE_CHANGED_ACTION);
        filter.addAction(WifiManager.NETWORK_STATE_CHANGED_ACTION);
        filter.addAction(LocationManager.MODE_CHANGED_ACTION);
        filter.addAction(BluetoothAdapter.ACTION_STATE_CHANGED);
        filter.addAction(NotificationManager.ACTION_INTERRUPTION_FILTER_CHANGED);
        filter.addAction(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED);
        filter.addAction(AP_CHANGED);
        if (Build.VERSION.SDK_INT >= 33) {
            context.registerReceiver(this, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            context.registerReceiver(this, filter);
        }
    }

    @Override public void onReceive(Context context, Intent intent) {
        if (WifiManager.NETWORK_STATE_CHANGED_ACTION.equals(intent.getAction())
                || WifiManager.WIFI_STATE_CHANGED_ACTION.equals(intent.getAction())
                || LocationManager.MODE_CHANGED_ACTION.equals(intent.getAction())) {
            // Only invalidate. Never read SSIDs from a broadcast or retain one.
            wifiGeneration++;
        }
        if (AP_CHANGED.equals(intent.getAction())) {
            if (intent.getIntExtra(AP_MODE, -1) != TETHERED) return;
            int state = intent.getIntExtra("wifi_state", -1);
            if (state == 13) hotspot = true; // WIFI_AP_STATE_ENABLED
            else if (state == 11 || state == 14) hotspot = false; // disabled or failed
            else hotspot = null;
        }
        if (!isInitialStickyBroadcast()) changed.run();
    }

    private static String displaySsid(String raw) {
        if (raw == null) return null;
        String name = raw.trim();
        if (name.length() >= 2 && name.startsWith("\"") && name.endsWith("\"")) {
            name = name.substring(1, name.length() - 1);
        }
        StringBuilder clean = new StringBuilder();
        for (int i = 0; i < name.length(); i++) {
            char ch = name.charAt(i);
            // Keep real embedded quotes and emoji joiners. Suppress control
            // characters, paragraph breaks and directional overrides.
            if (Character.isISOControl(ch) || ch == 0x2028 || ch == 0x2029) {
                clean.append(' ');
            } else if (ch != 0x061c && ch != 0xfeff && ch != 0x200e && ch != 0x200f
                    && !(ch >= 0x202a && ch <= 0x202e) && !(ch >= 0x2066 && ch <= 0x2069)) {
                clean.append(ch);
            }
        }
        String result = clean.toString().trim();
        return result.isEmpty() || WifiManager.UNKNOWN_SSID.equalsIgnoreCase(result)
                ? null : result;
    }

    // Single, synchronous primary-link snapshot on the inventory worker.
    // getNetworkCapabilities() redacts SSIDs and the default network may be
    // mobile data or a VPN while an unvalidated Wi-Fi LAN is connected.
    @SuppressWarnings("deprecation")
    private void connectedWifi(Context context, WifiManager wifi, Map<String, Object> data) {
        int generation = wifiGeneration;
        if (context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) return;
        KeyguardManager keyguard = context.getSystemService(KeyguardManager.class);
        PowerManager power = context.getSystemService(PowerManager.class);
        LocationManager location = context.getSystemService(LocationManager.class);
        if (keyguard == null || keyguard.isKeyguardLocked() || keyguard.isDeviceLocked()
                || power == null || !power.isInteractive() || location == null
                || (Build.VERSION.SDK_INT >= 28 && !location.isLocationEnabled())) return;
        ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
        NetworkInfo network = manager == null ? null : manager.getNetworkInfo(ConnectivityManager.TYPE_WIFI);
        if (network == null) return;
        if (!network.isConnected()) {
            if (network.getState() == NetworkInfo.State.CONNECTING) data.put("wifiChanging", true);
            return;
        }
        WifiInfo link = wifi.getConnectionInfo();
        if (link == null || link.getSupplicantState() != SupplicantState.COMPLETED) return;
        String name = displaySsid(link.getSSID());
        if (name != null && generation == wifiGeneration && power.isInteractive()
                && !keyguard.isKeyguardLocked() && !keyguard.isDeviceLocked()) {
            data.put("wifiSsid", name);
        }
    }

    void read(Context context, Map<String, Object> data, boolean visible) {
        data.remove("wifiSsid");
        Boolean tethered = hotspot;
        if (tethered != null) data.put("hotspot", tethered);
        try {
            WifiManager wifi = context.getSystemService(WifiManager.class);
            if (wifi != null) {
                int state = wifi.getWifiState();
                if (state == WifiManager.WIFI_STATE_ENABLED || state == WifiManager.WIFI_STATE_DISABLED) {
                    data.put("wifi", state == WifiManager.WIFI_STATE_ENABLED);
                    if (visible && state == WifiManager.WIFI_STATE_ENABLED) {
                        connectedWifi(context, wifi, data);
                    }
                } else if (state == WifiManager.WIFI_STATE_ENABLING || state == WifiManager.WIFI_STATE_DISABLING) {
                    data.put("wifiChanging", true);
                }
            }
        } catch (RuntimeException ignored) { /* No name when denied or the service is restarting. */ }
        try {
            BluetoothManager manager = context.getSystemService(BluetoothManager.class);
            BluetoothAdapter adapter = manager == null ? null : manager.getAdapter();
            if (adapter != null) {
                int state = adapter.getState();
                if (state == BluetoothAdapter.STATE_ON || state == BluetoothAdapter.STATE_OFF) {
                    data.put("bluetooth", state == BluetoothAdapter.STATE_ON);
                } else if (state == BluetoothAdapter.STATE_TURNING_ON || state == BluetoothAdapter.STATE_TURNING_OFF) {
                    data.put("bluetoothChanging", true);
                }
            }
        } catch (SecurityException ignored) { /* No nearby-device prompt for a tile. */ }
        try {
            NotificationManager notifications = context.getSystemService(NotificationManager.class);
            if (notifications != null) {
                switch (notifications.getCurrentInterruptionFilter()) {
                    case NotificationManager.INTERRUPTION_FILTER_ALL:
                        data.put("dnd", false);
                        break;
                    case NotificationManager.INTERRUPTION_FILTER_PRIORITY:
                    case NotificationManager.INTERRUPTION_FILTER_ALARMS:
                    case NotificationManager.INTERRUPTION_FILTER_NONE:
                        data.put("dnd", true);
                        break;
                }
            }
        } catch (SecurityException ignored) { /* Keep unrelated tiles usable. */ }
    }
}
