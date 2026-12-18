package dev.wired.ultra;

import android.accessibilityservice.AccessibilityService;
import android.app.KeyguardManager;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Rect;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * One explicit foreground request, one short-lived selection. The host calls
 * click only after local confirmation and after dismissing its assistant.
 * No view references, coordinates or window identifiers leave this process.
 */
final class RigScreenTargets {
    private static final String SETTINGS = "com.android.settings";
    private static final String CLOCK = "com.android.deskclock";
    private static final long TTL_MS = 90_000L;
    private static final int MAX_ITEMS = 12;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable expire = this::clear;
    private String token;
    private String windowKey;
    private final List<String> choices = new ArrayList<>();
    private long until;

    void clear() {
        main.removeCallbacks(expire);
        token = null;
        windowKey = null;
        choices.clear();
        until = 0;
    }

    private static boolean unlocked(AccessibilityService service) {
        if (service == null) return false;
        KeyguardManager lock = service.getSystemService(KeyguardManager.class);
        PowerManager power = service.getSystemService(PowerManager.class);
        return lock != null && !lock.isKeyguardLocked() && !lock.isDeviceLocked()
                && power != null && power.isInteractive();
    }

    private static Map<String, Object> failure(String reason) {
        Map<String, Object> result = new HashMap<>();
        result.put("ok", false);
        result.put("error", reason);
        return result;
    }

    Map<String, Object> scan(AccessibilityService service) {
        clear();
        try {
            if (!unlocked(service)) return failure("locked");
            Page page = read(service, false);
            if (page == null) return failure("unsupported");
            if (page.rows.isEmpty()) return failure("empty");
            List<Map<String, String>> items = new ArrayList<>();
            for (Row row : page.rows) {
                Map<String, String> item = new HashMap<>();
                item.put("id", Integer.toString(items.size() + 1));
                item.put("label", row.label);
                items.add(item);
            }
            if (!unlocked(service)) return failure("locked");
            token = UUID.randomUUID().toString();
            windowKey = page.key();
            for (Row row : page.rows) choices.add(row.key());
            until = SystemClock.elapsedRealtime() + TTL_MS;
            main.postDelayed(expire, TTL_MS);
            Map<String, Object> result = new HashMap<>();
            result.put("ok", true);
            result.put("app", CLOCK.equals(page.pkg) ? "时钟" : "设置");
            result.put("token", token);
            result.put("items", items);
            return result;
        } catch (RuntimeException unavailable) {
            clear();
            return failure("unavailable");
        }
    }

    private Page recheck(AccessibilityService service, String ticket, boolean focused) {
        if (token == null || !token.equals(ticket) || SystemClock.elapsedRealtime() >= until
                || !unlocked(service)) return null;
        Page page = read(service, focused);
        if (page == null || !windowKey.equals(page.key())) return null;
        // Dismissing the assistant can uncover more rows. Bind IDs to their
        // original labels and geometry, never to an index in the new tree.
        for (String key : choices) {
            if (page.find(key) == null) return null;
        }
        return SystemClock.elapsedRealtime() < until && unlocked(service) ? page : null;
    }

    boolean stillValid(AccessibilityService service, String ticket) {
        try {
            if (recheck(service, ticket, false) != null) return true;
        } catch (RuntimeException unavailable) {
            // The service or the target activity may already have closed.
        }
        clear();
        return false;
    }

    boolean click(AccessibilityService service, String ticket, String id) {
        try {
            Page page = recheck(service, ticket, true);
            if (page == null) return false;
            for (int i = 0; i < choices.size(); i++) {
                if (!Integer.toString(i + 1).equals(id)) continue;
                Row row = page.find(choices.get(i));
                if (row == null) return false;
                AccessibilityNodeInfo active = Build.VERSION.SDK_INT >= 33
                        ? service.getRootInActiveWindow(0) : service.getRootInActiveWindow();
                if (active == null || active.getWindowId() != page.window
                        || !page.pkg.contentEquals(active.getPackageName())
                        || !row.node.refresh() || !safe(row.node, page)
                        || !row.node.isClickable() || !bounds(row.node).equals(row.bounds)
                        || !row.key().equals(choices.get(i))
                        || (SETTINGS.equals(page.pkg) && !plainRow(row.node, page, 0))
                        || !unlocked(service) || SystemClock.elapsedRealtime() >= until) return false;
                clear();
                return row.node.performAction(AccessibilityNodeInfo.ACTION_CLICK);
            }
        } catch (RuntimeException unavailable) {
            return false;
        } finally {
            clear();
        }
        return false;
    }

    private static final class Row {
        final String label;
        final Rect bounds;
        final AccessibilityNodeInfo node;

        Row(String label, AccessibilityNodeInfo node) {
            this.label = label;
            this.node = node;
            this.bounds = bounds(node);
        }

        String key() {
            return label + ":" + bounds + ":" + node.getViewIdResourceName() + ":" + node.getClassName();
        }
    }

    private static final class Page {
        final int window;
        final String pkg;
        final String title;
        final Rect frame = new Rect();
        final List<Row> rows = new ArrayList<>();

        Page(AccessibilityWindowInfo source, String pkg, String title) {
            this.window = source.getId();
            this.pkg = pkg;
            this.title = title;
            source.getBoundsInScreen(frame);
        }

        String key() {
            return pkg + "/" + window + "/" + title + "/" + frame;
        }

        Row find(String key) {
            for (Row row : rows) if (key.equals(row.key())) return row;
            return null;
        }
    }

    private static boolean trusted(AccessibilityService service, String pkg) {
        if (!SETTINGS.equals(pkg) && !CLOCK.equals(pkg)) return false;
        try {
            ApplicationInfo app = service.getPackageManager().getApplicationInfo(pkg, 0);
            return (app.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
        } catch (PackageManager.NameNotFoundException absent) {
            return false;
        }
    }

    // getWindows() is ordered front to back. Never fish through another app,
    // a focused system dialog or an unidentifiable window for a usable target.
    private static Page read(AccessibilityService service, boolean focused) {
        boolean skippedAssistant = false;
        for (AccessibilityWindowInfo w : service.getWindows()) {
            if (w.getType() == AccessibilityWindowInfo.TYPE_INPUT_METHOD) continue;
            if (w.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) {
                if (w.isFocused() || w.isActive()) return null;
                continue;
            }
            // On Android 13 avoid prefetching descendant nodes just to learn
            // which package owns the window.
            AccessibilityNodeInfo root = Build.VERSION.SDK_INT >= 33 ? w.getRoot(0) : w.getRoot();
            if (root == null || root.getPackageName() == null) return null;
            String pkg = root.getPackageName().toString();
            if (!focused && !skippedAssistant && service.getPackageName().equals(pkg)) {
                skippedAssistant = true;
                continue;
            }
            if ((focused && !w.isFocused()) || !trusted(service, pkg)
                    || w.isInPictureInPictureMode()
                    || root.getWindowId() != w.getId()) return null;
            String title = w.getTitle() == null ? "" : w.getTitle().toString();
            if (SETTINGS.equals(pkg)) {
                String homepage = homepage(root, w.getId());
                if (homepage != null) title = homepage;
            }
            Page page = new Page(w, pkg, title);
            if (SETTINGS.equals(pkg)) {
                List<String> labels = navigation(title);
                if (labels.isEmpty()) return null;
                settings(root, page, labels);
            } else {
                if (!title.isEmpty() && !"时钟".equals(title) && !"Clock".equals(title)) return null;
                clock(root, page);
            }
            return page;
        }
        return null;
    }

    // A Settings homepage can have a null window title. Its dedicated title
    // view is unambiguous, unlike a generic toolbar title on an account page.
    private static String homepage(AccessibilityNodeInfo root, int window) {
        List<AccessibilityNodeInfo> titles = root.findAccessibilityNodeInfosByViewId(
                SETTINGS + ":id/homepage_title");
        if (titles.size() != 1) return null;
        AccessibilityNodeInfo title = titles.get(0);
        if (title.getWindowId() != window || !title.isVisibleToUser() || title.isEditable()
                || title.isPassword() || !SETTINGS.contentEquals(title.getPackageName())) return null;
        String text = String.valueOf(title.getText());
        return "设置".equals(text) || "Settings".equals(text) ? text : null;
    }

    // Strictly page-specific. No switches, permission prompts, payment,
    // credentials, account names, paired-device lists or Wi-Fi rows.
    private static List<String> navigation(String page) {
        switch (page) {
            case "设置": case "Settings":
                return Arrays.asList("网络和互联网", "已连接的设备", "应用", "电池", "存储", "存储空间",
                        "声音和振动", "声音与振动", "显示", "壁纸和样式", "系统",
                        "Network & internet", "Connected devices", "Apps", "Battery", "Storage",
                        "Sound & vibration", "Display", "Wallpaper & style", "System");
            case "显示": case "Display":
                return Arrays.asList("屏幕超时", "显示大小和文字", "显示大小和文本", "字体大小",
                        "屏幕保护程序", "颜色", "Screen timeout", "Display size and text",
                        "Font size", "Screen saver", "Colors");
            case "系统": case "System":
                return Arrays.asList("语言和输入法", "手势", "日期和时间", "Languages & input",
                        "Gestures", "Date & time");
            case "声音和振动": case "声音与振动": case "Sound & vibration":
                return Arrays.asList("振动和触感", "振动和触觉反馈", "媒体", "Vibration & haptics", "Media");
            case "电池": case "Battery":
                return Arrays.asList("电池用量", "电池使用情况", "耗电量", "Battery usage");
            case "网络和互联网": case "Network & internet":
                return Arrays.asList("互联网", "热点和网络共享", "Internet", "Hotspot & tethering");
            default: return Collections.emptyList();
        }
    }

    private static Rect bounds(AccessibilityNodeInfo node) {
        Rect rect = new Rect();
        node.getBoundsInScreen(rect);
        return rect;
    }

    private static boolean safe(AccessibilityNodeInfo node, Page page) {
        return node != null && node.isVisibleToUser() && node.isEnabled() && !node.isEditable()
                && !node.isPassword() && node.getWindowId() == page.window
                && node.getPackageName() != null && page.pkg.contentEquals(node.getPackageName());
    }

    private static boolean plainRow(AccessibilityNodeInfo node, Page page, int depth) {
        if (!safe(node, page) || node.isCheckable() || node.isScrollable()
                || node.getChildCount() > 10 || depth > 4) return false;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child == null || child.isClickable() || !plainRow(child, page, depth + 1)) return false;
        }
        return true;
    }

    private static void settings(AccessibilityNodeInfo root, Page page, List<String> labels) {
        // Read labels only from Android preference titles, never their summaries.
        for (String id : Arrays.asList("android:id/title", SETTINGS + ":id/title")) {
            List<AccessibilityNodeInfo> titles = root.findAccessibilityNodeInfosByViewId(id);
            if (titles.size() > 48) return;
            for (AccessibilityNodeInfo title : titles) {
                if (!safe(title, page) || title.isCheckable() || title.getClassName() == null
                        || !"android.widget.TextView".contentEquals(title.getClassName())) continue;
                CharSequence text = title.getText();
                if (text == null || text.length() > 32 || !labels.contains(text.toString())) continue;
                AccessibilityNodeInfo row = title;
                for (int n = 0; n < 4 && safe(row, page) && !row.isClickable(); n++) row = row.getParent();
                if (!safe(row, page) || !row.isClickable() || !plainRow(row, page, 0)) continue;
                add(page, text.toString(), row);
            }
        }
    }

    private static void add(Page page, String label, AccessibilityNodeInfo node) {
        Row row = new Row(label, node);
        if (row.bounds.isEmpty() || !page.frame.contains(row.bounds)) return;
        for (Row other : page.rows) {
            if (other.label.equals(label) || other.bounds.equals(row.bounds)) {
                throw new IllegalStateException("ambiguous target");
            }
        }
        if (page.rows.size() < MAX_ITEMS) page.rows.add(row);
    }

    @SuppressWarnings("deprecation") // isChecked() works on Android 13.
    private static void clock(AccessibilityNodeInfo root, Page page) {
        // LineageOS 20 DeskClock uses checkable BottomNavigationView items.
        // Match only the four tab resource IDs. Never read alarm or timer text.
        String[] keys = {"page_alarm", "page_clock", "page_timer", "page_stopwatch"};
        String[] labels = {"闹钟", "时钟", "计时器", "秒表"};
        for (int i = 0; i < keys.length; i++) {
            String id = CLOCK + ":id/" + keys[i];
            List<AccessibilityNodeInfo> matches = root.findAccessibilityNodeInfosByViewId(id);
            if (matches.size() != 1) continue;
            AccessibilityNodeInfo tab = matches.get(0);
            if (safe(tab, page) && id.equals(tab.getViewIdResourceName()) && tab.isClickable()
                    && !tab.isSelected() && !tab.isChecked()) add(page, labels[i], tab);
        }
    }
}
