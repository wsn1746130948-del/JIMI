package com.jimi.updatenative;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.location.Address;
import android.location.Geocoder;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.plugin.common.PluginRegistry;

/** One foreground, approximate fix. All listeners and results have bounded lifetimes. */
final class WeatherLocation implements PluginRegistry.RequestPermissionsResultListener {
    // Android may return an old permission dialog after the Life page or its activity was replaced.
    private static final AtomicInteger permissionSequence = new AtomicInteger();
    private int permissionCode = -1;
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    // Older platform Geocoder calls may ignore interrupts. Never accumulate threads or work.
    private final ExecutorService geocoding = new ThreadPoolExecutor(0, 1, 10, TimeUnit.SECONDS,
            new SynchronousQueue<>(), r -> new Thread(r, "jimi-weather-region"));
    private MethodChannel.Result pending;
    private Activity activity;
    private LocationManager manager;
    private LocationListener listener;
    private CancellationSignal cancellation;
    private Runnable timeout;
    private int epoch;

    WeatherLocation(Context context) { this.context = context.getApplicationContext(); }

    static Map<String, Object> unavailable(String reason) {
        Map<String, Object> value = new HashMap<>();
        value.put("available", false);
        value.put("reason", reason);
        return value;
    }

    void request(Activity host, boolean permission, MethodChannel.Result result) {
        if (host == null || host.isFinishing() || host.isDestroyed()) { result.success(unavailable("activity_unavailable")); return; }
        if (pending != null) { result.success(unavailable("location_busy")); return; }
        activity = host;
        pending = result;
        epoch++;
        if (host.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            if (!permission) { finish(unavailable("permission_required")); return; }
            armTimeout(60000, "permission_timeout");
            permissionCode = 0x5000 | (permissionSequence.getAndIncrement() & 0x0fff);
            try { host.requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION}, permissionCode); }
            catch (RuntimeException unavailable) { finish(unavailable("permission_unavailable")); }
            return;
        }
        locate();
    }

    @Override public boolean onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        if (pending == null || permissionCode == -1 || requestCode != permissionCode) return false;
        permissionCode = -1;
        if (permissions.length != 1 || results.length != 1
                || !Manifest.permission.ACCESS_COARSE_LOCATION.equals(permissions[0])
                || results[0] != PackageManager.PERMISSION_GRANTED
                || activity.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED)
            finish(unavailable("permission_denied"));
        else locate();
        return true;
    }

    private void armTimeout(long millis, String reason) {
        if (timeout != null) main.removeCallbacks(timeout);
        timeout = () -> finish(unavailable(reason));
        main.postDelayed(timeout, millis);
    }

    private void locate() {
        try {
            manager = (LocationManager) context.getSystemService(Context.LOCATION_SERVICE);
            List<String> providers = manager.getProviders(true);
            String provider = providers.contains("fused") ? "fused"
                    : providers.contains(LocationManager.NETWORK_PROVIDER) ? LocationManager.NETWORK_PROVIDER : null;
            if (provider == null) { finish(unavailable("location_disabled")); return; }
            Location previous = manager.getLastKnownLocation(provider);
            if (previous != null && SystemClock.elapsedRealtimeNanos() - previous.getElapsedRealtimeNanos() < TimeUnit.MINUTES.toNanos(20)) {
                located(previous); return;
            }
            armTimeout(15000, "location_timeout");
            final int requestEpoch = epoch;
            if (Build.VERSION.SDK_INT >= 30) {
                cancellation = new CancellationSignal();
                manager.getCurrentLocation(provider, cancellation, activity.getMainExecutor(), location -> {
                    if (epoch == requestEpoch && pending != null) located(location);
                });
            } else {
                listener = new LocationListener() {
                    @Override public void onLocationChanged(Location location) { if (epoch == requestEpoch && pending != null) located(location); }
                    @Override public void onStatusChanged(String provider, int status, Bundle extras) { }
                    @Override public void onProviderEnabled(String provider) { }
                    @Override public void onProviderDisabled(String provider) { if (epoch == requestEpoch) finish(unavailable("location_disabled")); }
                };
                manager.requestSingleUpdate(provider, listener, Looper.getMainLooper());
            }
        } catch (SecurityException denied) { finish(unavailable("permission_denied")); }
        catch (RuntimeException unavailable) { finish(unavailable("location_unavailable")); }
    }

    private void located(Location fix) {
        stopLocation();
        if (fix == null || !Double.isFinite(fix.getLatitude()) || !Double.isFinite(fix.getLongitude())) {
            finish(unavailable("location_unavailable")); return;
        }
        double latitude = Math.round(fix.getLatitude() * 100) / 100.0;
        double longitude = Math.round(fix.getLongitude() * 100) / 100.0;
        Map<String, Object> value = new HashMap<>();
        value.put("available", true);
        value.put("latitude", latitude);
        value.put("longitude", longitude);
        value.put("region", "所在地区");
        if (!Geocoder.isPresent()) { finish(value); return; }
        int requestEpoch = epoch;
        timeout = () -> finish(value);
        main.postDelayed(timeout, 1800);
        try {
            geocoding.execute(() -> {
                String name = "";
                try {
                    List<Address> matches = new Geocoder(context, Locale.SIMPLIFIED_CHINESE).getFromLocation(latitude, longitude, 1);
                    if (matches != null && !matches.isEmpty()) {
                        Address address = matches.get(0);
                        name = address.getLocality();
                        if (name == null || name.isEmpty()) name = address.getSubAdminArea();
                        if (name == null || name.isEmpty()) name = address.getAdminArea();
                    }
                } catch (Exception unavailable) { }
                final String region = name;
                main.post(() -> {
                    if (epoch != requestEpoch || pending == null) return;
                    if (region != null && !region.isEmpty()) value.put("region", region.substring(0, Math.min(region.length(), 48)));
                    finish(value);
                });
            });
        } catch (RuntimeException busy) { finish(value); }
    }

    private void stopLocation() {
        if (timeout != null) main.removeCallbacks(timeout);
        timeout = null;
        if (cancellation != null) cancellation.cancel();
        cancellation = null;
        if (manager != null && listener != null) {
            try { manager.removeUpdates(listener); } catch (RuntimeException ignored) { }
        }
        listener = null;
        manager = null;
    }

    private void finish(Map<String, Object> value) {
        permissionCode = -1;
        stopLocation();
        MethodChannel.Result callback = pending;
        pending = null;
        activity = null;
        epoch++;
        if (callback != null) callback.success(value);
    }

    void cancel() { finish(unavailable("cancelled")); }
    void dispose() { cancel(); geocoding.shutdownNow(); }

    static Map<String, Object> settings(Activity host, boolean service) {
        if (host == null) return unavailable("activity_unavailable");
        try {
            host.startActivity(service ? new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)
                    : new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + host.getPackageName())));
            Map<String, Object> result = new HashMap<>();
            result.put("available", true);
            return result;
        } catch (RuntimeException unavailable) { return unavailable("settings_unavailable"); }
    }
}
