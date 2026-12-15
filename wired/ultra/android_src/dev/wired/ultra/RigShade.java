package dev.wired.ultra;

import android.app.NotificationManager;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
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

    RigShade(Runnable changed) {
        this.changed = changed;
    }

    void attach(Context context) {
        IntentFilter filter = new IntentFilter(WifiManager.WIFI_STATE_CHANGED_ACTION);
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
        if (AP_CHANGED.equals(intent.getAction())) {
            if (intent.getIntExtra(AP_MODE, -1) != TETHERED) return;
            int state = intent.getIntExtra("wifi_state", -1);
            if (state == 13) hotspot = true; // WIFI_AP_STATE_ENABLED
            else if (state == 11 || state == 14) hotspot = false; // disabled or failed
            else hotspot = null;
        }
        if (!isInitialStickyBroadcast()) changed.run();
    }

    void read(Context context, Map<String, Object> data) {
        Boolean tethered = hotspot;
        if (tethered != null) data.put("hotspot", tethered);
        try {
            WifiManager wifi = context.getSystemService(WifiManager.class);
            if (wifi != null) {
                int state = wifi.getWifiState();
                if (state == WifiManager.WIFI_STATE_ENABLED || state == WifiManager.WIFI_STATE_DISABLED) {
                    data.put("wifi", state == WifiManager.WIFI_STATE_ENABLED);
                } else if (state == WifiManager.WIFI_STATE_ENABLING || state == WifiManager.WIFI_STATE_DISABLING) {
                    data.put("wifiChanging", true);
                }
            }
        } catch (SecurityException ignored) { /* Unavailable on this device. */ }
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
