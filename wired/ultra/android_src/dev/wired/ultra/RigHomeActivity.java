package dev.wired.ultra;

import android.animation.ValueAnimator;
import android.app.Activity;
import android.app.ActivityOptions;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PersistableBundle;
import android.provider.AlarmClock;
import android.provider.MediaStore;
import android.provider.Settings;
import android.view.MotionEvent;
import android.view.View;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.android.FlutterActivity;
import io.flutter.embedding.android.FlutterSurfaceView;
import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;

/** Separate Flutter entry point. This process must never boot Flet or register its plugins. */
public class RigHomeActivity extends FlutterActivity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService inventory = Executors.newSingleThreadExecutor();
    private final ExecutorService icons = RigWorkers.icons();
    private RigApps apps;
    private RigVoice voice;
    private RigControls controls;
    private RigShade shade;
    private RigNavigation navigation;
    private RigAi ai;
    private RigPanels panels;
    private MethodChannel channel;
    private boolean listening;
    private final BroadcastReceiver changes = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            apps.invalidate();
            if (channel != null) channel.invokeMethod("appsChanged", null);
        }
    };

    @Override public String getDartEntrypointFunctionName() { return "rigHome"; }

    private Map<String, String> appearance() {
        Map<String, String> prefs = RigRoutes.preferences(this, pins());
        prefs.put("customLock", RigLockController.enabled(this) ? "on" : "off");
        prefs.put("sharedArt", RigWallpaper.sharedArt(this));
        prefs.put("profile", RigModes.current(this));
        return prefs;
    }

    // Supply only our own display preferences, never arguments from the
    // incoming HOME intent. No channel round trip before the first frame.
    @Override public List<String> getDartEntrypointArgs() {
        Map<String, String> prefs = appearance();
        String entry = this instanceof RigAssistActivity ? "home" : RigHomeEntry.takeEntry();
        return java.util.Arrays.asList("rig-appearance-v4", prefs.get("left"),
                prefs.get("character"), prefs.get("customLock"), prefs.get("sharedArt"), prefs.get("profile"),
                entry, prefs.get("controlCenter"), prefs.get("guide"));
    }

    @Override public void onFlutterSurfaceViewCreated(FlutterSurfaceView view) {
        // An opaque SurfaceView gets a black resize layer on Android 13. Let
        // the wallpaper show until the first buffer after a HOME transition.
        // Keep the SurfaceView below the decor and on the direct render path.
        view.getHolder().setFormat(PixelFormat.TRANSLUCENT);
    }

    @Override protected void onCreate(Bundle state) {
        // An exported HOME receives intents from other apps. Never forward
        // Flutter engine IDs, shell flags, routes or data from those callers.
        setIntent(homeIntent(getIntent()));
        super.onCreate(state);
        navigation = new RigNavigation(this, !(this instanceof RigAssistActivity));
    }

    @Override public void onPostResume() {
        super.onPostResume();
        if (navigation != null) navigation.apply();
    }

    @Override public boolean dispatchTouchEvent(MotionEvent event) {
        // Quickstep can capture and scale the HOME surface before Flutter
        // resolves a drag. Give the scene an early hint without forwarding
        // coordinates or intercepting any part of the Android gesture.
        if (event.getActionMasked() == MotionEvent.ACTION_DOWN && navigation != null
                && channel != null && navigation.startsAtHomeEdge(event.getY())) {
            channel.invokeMethod("homeEdge", null);
        }
        return super.dispatchTouchEvent(event);
    }

    @Override public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus && navigation != null) navigation.apply();
        if (focus && shade != null && channel != null) channel.invokeMethod("shadeChanged", null);
        if (!focus && voice != null) voice.cancel();
    }

    @Override protected void onDestroy() {
        if (navigation != null) navigation.close();
        super.onDestroy();
    }

    private Intent homeIntent(Intent incoming) {
        if (this instanceof RigAssistActivity) {
            return new Intent(this, RigAssistActivity.class).setAction(Intent.ACTION_ASSIST);
        }
        return new Intent(this, RigHomeActivity.class)
                .setAction(Intent.ACTION_MAIN)
                .addCategory(Intent.CATEGORY_HOME)
                .setFlags(incoming == null ? 0 : incoming.getFlags());
    }

    @Override public void configureFlutterEngine(FlutterEngine engine) {
        // Intentionally skip FlutterActivity's generated registrant for the JIMI engine.
        RigLockController.watch(this);
        apps = new RigApps(getApplicationContext());
        voice = new RigVoice(this, engine);
        controls = new RigControls(this);
        ai = new RigAi(getApplicationContext());
        panels = new RigPanels(this);
        channel = new MethodChannel(engine.getDartExecutor().getBinaryMessenger(), "dev.wired.ultra/host");
        channel.setMethodCallHandler(this::handle);
        IntentFilter filter = new IntentFilter();
        filter.addAction(Intent.ACTION_PACKAGE_ADDED);
        filter.addAction(Intent.ACTION_PACKAGE_REMOVED);
        filter.addAction(Intent.ACTION_PACKAGE_CHANGED);
        filter.addDataScheme("package");
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(changes, filter, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(changes, filter);
        listening = true;
        if (!(this instanceof RigAssistActivity)) {
            RigModes.listen(this, () -> {
                if (channel != null) channel.invokeMethod("profileChanged", null);
            });
            shade = new RigShade(() -> {
                if (channel != null && hasWindowFocus()) channel.invokeMethod("shadeChanged", null);
            });
            shade.attach(this);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        if (this instanceof RigAssistActivity && "ultra".equals(RigModes.current(this))) {
            finish();
            return;
        }
        if (!(this instanceof RigAssistActivity)) RigLockController.homeResumed(this);
    }

    @Override protected void onPause() {
        if (this instanceof RigAssistActivity) RigScreenService.leave(this);
        if (panels != null) panels.cancel();
        if (voice != null) voice.cancel();
        super.onPause();
    }

    @Override protected void onStop() {
        if (panels != null) panels.cancel();
        RigClientService.release(this);
        if (ai != null) ai.cancel();
        super.onStop();
    }

    @Override public void cleanUpFlutterEngine(FlutterEngine engine) {
        RigModes.detach(this);
        if (panels != null) panels.cancel();
        RigClientService.release(this);
        panels = null;
        if (ai != null) ai.cancel();
        ai = null;
        if (voice != null) voice.close();
        voice = null;
        if (controls != null) controls.close();
        controls = null;
        if (listening) unregisterReceiver(changes);
        listening = false;
        if (shade != null) unregisterReceiver(shade);
        shade = null;
        if (channel != null) channel.setMethodCallHandler(null);
        channel = null;
        icons.shutdownNow();
        inventory.shutdownNow();
        main.removeCallbacksAndMessages(null);
        super.cleanUpFlutterEngine(engine);
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(homeIntent(intent));
        if (channel != null && this instanceof RigAssistActivity) {
            channel.invokeMethod("assist", null);
        } else if (channel != null && Intent.ACTION_MAIN.equals(intent.getAction())) {
            String entry = RigHomeEntry.takeEntry();
            channel.invokeMethod("power".equals(entry) ? "openPower"
                    : "shade".equals(entry) ? "openShade" : "home", null);
        }
    }

    private void execute(ExecutorService executor, MethodChannel.Result result, Callable<?> work) {
        MethodChannel active = channel;
        executor.execute(() -> {
            try {
                Object value = work.call();
                main.post(() -> { if (channel == active) result.success(value); });
            } catch (Exception e) {
                main.post(() -> {
                    if (channel == active) result.error("android", e.getClass().getSimpleName(), null);
                });
            }
        });
    }

    private void handle(MethodCall call, MethodChannel.Result result) {
        try {
            switch (call.method) {
                case "copyAnswer": {
                    // Direct tap only. Never read, save or clear the user's clipboard.
                    if (!hasWindowFocus() || isFinishing() || panels == null || !panels.unlocked()
                            || !(call.arguments instanceof String)) {
                        result.error("inactive", "请在解锁后复制", null);
                        return;
                    }
                    String text = (String)call.arguments;
                    if (text.isEmpty() || text.length() > 128 * 1024) {
                        result.error("invalid", "无法复制此回答", null);
                        return;
                    }
                    ClipData clip = ClipData.newPlainText("Jimi", text);
                    PersistableBundle flags = new PersistableBundle();
                    flags.putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true);
                    clip.getDescription().setExtras(flags);
                    getSystemService(ClipboardManager.class).setPrimaryClip(clip);
                    result.success(Build.VERSION.SDK_INT >= 33);
                    return;
                }
                case "getTasks":
                    execute(inventory, result, panels::getTasks);
                    return;
                case "saveTask": {
                    RigPanels store = panels;
                    execute(inventory, result, () -> store.saveTask(call.arguments));
                    return;
                }
                case "removeTask": {
                    RigPanels store = panels;
                    execute(inventory, result, () -> store.removeTask(call.arguments));
                    return;
                }
                case "panelRequest":
                    panels.request(call.arguments, hasWindowFocus() && !isFinishing(), result);
                    return;
                case "panelSession":
                    panels.session(result);
                    return;
                case "panelAvatar":
                    panels.avatars.request(call.arguments,
                            () -> hasWindowFocus() && !isFinishing() && !isDestroyed(), result);
                    return;
                case "panelCancel":
                    panels.cancel();
                    result.success(true);
                    return;
                case "aiStatus":
                    ai.status(result);
                    return;
                case "aiAsk":
                    ai.ask(call.arguments, hasWindowFocus() && !isFinishing() && panels.unlocked(), result);
                    return;
                case "aiCancel":
                    ai.cancel();
                    result.success(true);
                    return;
                case "screenScan": case "screenCheck": case "screenClick": case "screenClear":
                    RigScreenService.handle(this, call.method, call.arguments, result);
                    return;
                case "consumeAssist":
                    if (this instanceof RigAssistActivity) {
                        ((RigAssistActivity) this).consumeAssist(result);
                    } else result.success(false);
                    return;
                case "listenStart":
                    voice.start(result);
                    return;
                case "listenEndpoint":
                    voice.awaitEndpoint(result);
                    return;
                case "listenStop":
                    voice.stop(result);
                    return;
                case "listenCancel":
                    voice.cancel();
                    result.success(null);
                    return;
                case "askJimi":
                    result.success(RigPrompt.deliver(this, (String) call.arguments));
                    return;
                case "route":
                    result.success(RigRoutes.open(this, call.arguments));
                    return;
                case "getPreferences": {
                    result.success(appearance());
                    return;
                }
                case "customLock":
                    result.success(call.arguments instanceof Boolean &&
                            RigLockController.setEnabled(this, Boolean.TRUE.equals(call.arguments)));
                    return;
                case "previewLock":
                    RigLockController.preview(this);
                    result.success(true);
                    return;
                case "sharedArt":
                    result.success(RigWallpaper.sharedArt(this));
                    return;
                case "wallpaperScale":
                    result.success(RigWallpaper.homeScale(this));
                    return;
                case "applyWallpaper":
                    execute(inventory, result, () -> RigWallpaper.apply(getApplicationContext(), call.arguments));
                    return;
                case "preference":
                    result.success(RigRoutes.save(pins(), call.arguments));
                    return;
                case "apps":
                    execute(inventory, result, apps::list);
                    return;
                case "icon":
                    execute(icons, result, () -> apps.icon((String) call.arguments));
                    return;
                case "launch": {
                    String id = call.arguments instanceof Map ? call.argument("id") : (String) call.arguments;
                    ComponentName component = apps.launchable(id);
                    result.success(component != null && open(this, Intent.makeMainActivity(component), call.arguments));
                    return;
                }
                case "jimi": {
                    RigRoutes.Origin origin = launchOrigin(this, call.arguments);
                    result.success(origin == null ? launchJimi(this)
                            : RigRoutes.ordinary(this, origin) || RigRoutes.restore(this, origin));
                    return;
                }
                case "control":
                    if (controls == null || !hasWindowFocus() || isFinishing() || isDestroyed()
                            || panels == null || !panels.unlocked()) {
                        result.error("inactive", "请回到桌面再试", null);
                    } else {
                        String name = call.argument("target");
                        if (RigTuning.handles(name)) {
                            result.success(RigTuning.change(this, name, call.argument("operation"), call.argument("value")));
                        } else {
                            controls.run(name, call.argument("operation"), call.argument("value"), result);
                        }
                    }
                    return;
                case "action":
                    if (!hasWindowFocus() || isFinishing() || isDestroyed()
                            || panels == null || !panels.unlocked()) {
                        result.error("inactive", "请解锁后回到前台", null);
                    } else result.success(action((String) call.arguments));
                    return;
                case "snapshot": {
                    if ("dataProtection".equals(call.arguments)) {
                        if (this instanceof RigAssistActivity || !hasWindowFocus()
                                || isFinishing() || panels == null || !panels.unlocked()) {
                            result.error("inactive", "请在解锁后查看", null);
                            return;
                        }
                        Context app = getApplicationContext();
                        boolean screenReady = RigScreenService.isConnected();
                        execute(inventory, result, () -> {
                            Map<String,Object> data = new RigPrivateTasks(app).inspect(app);
                            data.put("screen", screenReady);
                            return data;
                        });
                        return;
                    }
                    String profile = RigModes.current(this);
                    String policy = RigModes.status;
                    boolean connected = RigGlobalService.isConnected();
                    boolean visible = RigGlobalService.isVisible();
                    RigShade switches = "shade".equals(call.arguments) ? shade : null;
                    boolean foregroundShade = switches != null && hasWindowFocus() && !isFinishing()
                            && !isDestroyed() && panels != null && panels.unlocked();
                    execute(inventory, result, () -> {
                        if ("capabilities".equals(call.arguments)) {
                            Map<String,Object> permissions = new java.util.HashMap<>();
                            permissions.put("writeSettings", Settings.System.canWrite(this));
                            permissions.put("camera", checkSelfPermission(android.Manifest.permission.CAMERA)
                                    == android.content.pm.PackageManager.PERMISSION_GRANTED);
                            return permissions;
                        }
                        Map<String,Object> values = RigDevice.snapshot(getApplicationContext(), connected,
                                call.arguments);
                        if (switches != null) switches.read(getApplicationContext(), values, foregroundShade);
                        values.put("overlayReady", visible);
                        values.put("profile", profile);
                        values.put("policy", policy);
                        return values;
                    });
                    return;
                }
                case "getPins": {
                    String value = pins().getString("order", null);
                    if (value == null) result.success(null);
                    else {
                        List<String> ids = new ArrayList<>();
                        if (!value.isEmpty()) java.util.Collections.addAll(ids, value.split("\n"));
                        result.success(ids);
                    }
                    return;
                }
                case "setPins":
                    result.success(savePins(call.arguments));
                    return;
                default:
                    result.notImplemented();
            }
        } catch (RuntimeException e) {
            result.error("android", e.getClass().getSimpleName(), null);
        }
    }

    private SharedPreferences pins() {
        return getSharedPreferences("wired.ultra.home", MODE_PRIVATE);
    }

    private boolean savePins(Object raw) {
        if (!(raw instanceof List) || ((List<?>) raw).size() > 128) return false;
        List<String> ids = new ArrayList<>();
        for (Object value : (List<?>) raw) {
            if (!(value instanceof String)) return false;
            String id = (String) value;
            if (id.isEmpty() || id.length() > 1024 || id.contains("\n")) return false;
            if (!ids.contains(id)) ids.add(id);
        }
        pins().edit().putString("order", android.text.TextUtils.join("\n", ids)).apply();
        return true;
    }

    static boolean launchJimi(Context context) {
        return RigRoutes.ordinary(context) || RigRoutes.restore(context);
    }

    private boolean action(String name) {
        if (name.startsWith("profile.")) {
            return !(this instanceof RigAssistActivity)
                    && RigModes.select(this, name.substring(8));
        }
        Intent target;
        switch (name) {
            case "recents":
                return RigGlobalService.perform("recents") || RigGlobalService.openTaskCards(this);
            case "wifiNamePermission":
                if (checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION)
                        == android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    return action("location");
                }
                requestPermissions(new String[]{android.Manifest.permission.ACCESS_COARSE_LOCATION,
                        android.Manifest.permission.ACCESS_FINE_LOCATION}, 5046);
                return true;
            case "androidPrivacy": target = new Intent(Settings.ACTION_PRIVACY_SETTINGS); break;
            case "permissionManager": target = new Intent("android.intent.action.MANAGE_PERMISSIONS"); break;
            case "desktopChoice":
                if (!RigModes.trusted(this)) return false;
                target = new Intent().setClassName("dev.wired.guard", "dev.wired.guard.DesktopActivity");
                break;
            case "privacy":
                if (!RigModes.trusted(this)) return false;
                target = new Intent().setClassName("dev.wired.guard", "dev.wired.guard.GuardActivity");
                break;
            case "sms": target = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_APP_MESSAGING); break;
            case "settings": target = new Intent(Settings.ACTION_SETTINGS); break;
            case "permissions": target = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())); break;
            case "dateSettings": target = new Intent(Settings.ACTION_DATE_SETTINGS); break;
            case "language": target = new Intent(Settings.ACTION_LOCALE_SETTINGS); break;
            case "wifi": target = new Intent(Settings.ACTION_WIFI_SETTINGS); break;
            case "bluetooth": target = new Intent(Settings.ACTION_BLUETOOTH_SETTINGS); break;
            case "hotspot": target = new Intent("android.settings.TETHER_SETTINGS"); break;
            case "airplane": target = new Intent(Settings.ACTION_AIRPLANE_MODE_SETTINGS); break;
            case "mobileData": target = new Intent(Settings.ACTION_DATA_ROAMING_SETTINGS); break;
            case "location": target = new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS); break;
            case "nfc": target = new Intent(Settings.ACTION_NFC_SETTINGS); break;
            case "cast": target = new Intent(Settings.ACTION_CAST_SETTINGS); break;
            case "vpn": target = new Intent(Settings.ACTION_VPN_SETTINGS); break;
            case "dnd": target = new Intent("android.settings.ZEN_MODE_SETTINGS"); break;
            case "night": target = new Intent(Settings.ACTION_NIGHT_DISPLAY_SETTINGS); break;
            case "dark": target = new Intent("android.settings.DARK_THEME_SETTINGS"); break;
            case "storage": target = new Intent(Settings.ACTION_INTERNAL_STORAGE_SETTINGS); break;
            case "appsSettings": target = new Intent(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS); break;
            case "notificationSettings": target = new Intent("android.settings.NOTIFICATION_SETTINGS"); break;
            case "security": target = new Intent(Settings.ACTION_SECURITY_SETTINGS); break;
            case "fingerprint":
                String enroll = Build.VERSION.SDK_INT >= 30
                        ? Settings.ACTION_BIOMETRIC_ENROLL : Settings.ACTION_FINGERPRINT_ENROLL;
                return open(this, new Intent(enroll), null) || action("security");
            case "keyboard": target = new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS); break;
            case "display": target = new Intent(Settings.ACTION_DISPLAY_SETTINGS); break;
            case "battery": target = new Intent(Settings.ACTION_BATTERY_SAVER_SETTINGS); break;
            case "sound": target = new Intent(Settings.ACTION_SOUND_SETTINGS); break;
            case "homeSettings": target = new Intent(Settings.ACTION_HOME_SETTINGS); break;
            case "assistantSettings": target = new Intent(Settings.ACTION_VOICE_INPUT_SETTINGS); break;
            case "writeSettings": target = new Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                    Uri.parse("package:" + getPackageName())); break;
            case "accessibility": target = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS); break;
            case "clock": target = new Intent(AlarmClock.ACTION_SHOW_ALARMS); break;
            case "camera": target = new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA); break;
            case "phone": target = new Intent(Intent.ACTION_DIAL, Uri.parse("tel:")); break;
            case "notifications": case "quickSettings":
            case "lock": case "back": case "home":
                return RigGlobalService.perform(name);
            default: return false;
        }
        return open(this, target, null);
    }

    private static double pixels(Map<?, ?> bounds, String key, float density) {
        Object raw = bounds.get(key);
        return raw instanceof Number ? ((Number) raw).doubleValue() * density : Double.NaN;
    }

    // Flutter sends logical coordinates relative to its content, including icons
    // partially clipped by a scrolling grid. Never turn its 1 dp sentinel into a launch.
    private static Rect iconRect(Map<?, ?> bounds, float density, int width, int height) {
        if (!(density > 0) || !Float.isFinite(density) || width <= 0 || height <= 0) return null;
        double x = pixels(bounds, "x", density), y = pixels(bounds, "y", density);
        double w = pixels(bounds, "w", density), h = pixels(bounds, "h", density);
        if (!(w > density && h > density && w <= width + 1d && h <= height + 1d
                && x < width && y < height && x + w > 0 && y + h > 0)) return null;
        Rect local = new Rect((int) Math.round(Math.max(0, x)), (int) Math.round(Math.max(0, y)),
                (int) Math.round(Math.min(width, x + w)), (int) Math.round(Math.min(height, y + h)));
        return local.isEmpty() ? null : local;
    }

    private static RigRoutes.Origin launchOrigin(Context context, Object raw) {
        if (!(context instanceof Activity) || !(raw instanceof Map)) return null;
        Activity activity = (Activity) context;
        if (!activity.hasWindowFocus() || activity.isFinishing() || activity.isDestroyed()) return null;
        View view = activity.findViewById(android.R.id.content);
        if (view == null || !view.isAttachedToWindow()) return null;
        Rect rect = iconRect((Map<?, ?>) raw, view.getResources().getDisplayMetrics().density,
                view.getWidth(), view.getHeight());
        if (rect == null) return null;
        // Scale-up expects coordinates in the source view. Intent bounds are on screen.
        Bundle options = ValueAnimator.areAnimatorsEnabled()
                ? ActivityOptions.makeScaleUpAnimation(view, rect.left, rect.top,
                        rect.width(), rect.height()).toBundle() : null;
        int[] location = new int[2];
        view.getLocationOnScreen(location);
        rect.offset(location[0], location[1]);
        return new RigRoutes.Origin(rect, options);
    }

    private static boolean open(Context context, Intent intent, Object bounds) {
        try {
            Bundle options = RigRoutes.Origin.apply(intent, launchOrigin(context, bounds));
            context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), options);
            return true;
        } catch (ActivityNotFoundException | SecurityException | IllegalArgumentException e) {
            return false;
        }
    }
}
