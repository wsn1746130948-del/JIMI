package dev.wired.guard;

import android.Manifest;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.Signature;
import android.os.Looper;
import android.provider.Settings;
import android.provider.Telephony;
import android.telecom.TelecomManager;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.EnumSet;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Local, owner-user only. Only confirm() may prompt for elevated access. */
final class ContactShield {
    private static final Object LOCK = new Object();
    private static final Pattern PACKAGE = Pattern.compile("[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z][A-Za-z0-9_]*)+");
    private static final Pattern OP = Pattern.compile(
            "(Uid mode: )?([A-Z_]+): (allow|ignore|deny|default|foreground)(?:; [^\\r\\n]*| \\(running\\))?");

    enum Group {
        CAMERA("相机", "应用可能无法打开相机或收到空画面。"),
        AUDIO("麦克风", "应用可能录到静音，或收到录音失败。"),
        LOCATION("定位", "同时限制已授权的精确和大致位置。可能无新位置，旧位置仍可见。"),
        CONTACTS("通讯录", "常规联系人查询通常返回空列表，单独分享的联系人仍可能可见。"),
        CALENDAR("日历", "日程查询可能返回空列表或被拒绝。"),
        PHONE("电话", "系统可能隐藏号码、返回空值或拒绝查询。"),
        CALLS("通话记录", "查询可能返回空列表或被拒绝。"),
        SMS("短信", "读取可能返回空列表，限制接收可能让这个应用漏掉新消息。"),
        IMAGES("照片与视频", "媒体查询可能为空或被拒绝。手选文件和应用自己的文件仍可见。"),
        MUSIC("音乐与音频", "媒体访问可能被拒绝，手选文件和应用自己的文件仍可见。"),
        FILES("文件", "仅限制旧版共享存储读取。所有文件访问和单独分享的文件需另行管理。"),
        NEARBY("附近设备", "扫描可能无结果，连接或广播可能失败。"),
        ACTIVITY("身体活动", "计步和活动识别可能无新数据或被拒绝。"),
        SENSORS("身体传感器", "心率等传感器可能无新数据或被拒绝。");

        final String title, effect;
        Group(String title, String effect) { this.title = title; this.effect = effect; }
    }

    // Android 13 operation names only. No input from activities or preferences is shell syntax.
    enum Access {
        CAMERA(Group.CAMERA, "使用相机"),
        RECORD_AUDIO(Group.AUDIO, "录音"),
        COARSE_LOCATION(Group.LOCATION, "大致位置"),
        FINE_LOCATION(Group.LOCATION, "精确位置"),
        READ_CONTACTS(Group.CONTACTS, "读取联系人"),
        GET_ACCOUNTS(Group.CONTACTS, "获取账户列表"),
        READ_CALENDAR(Group.CALENDAR, "读取日程"),
        READ_PHONE_STATE(Group.PHONE, "读取电话状态"),
        READ_PHONE_NUMBERS(Group.PHONE, "读取本机号码"),
        READ_CALL_LOG(Group.CALLS, "读取通话记录"),
        READ_SMS(Group.SMS, "读取短信"),
        RECEIVE_SMS(Group.SMS, "接收短信"),
        RECEIVE_MMS(Group.SMS, "接收彩信"),
        RECEIVE_WAP_PUSH(Group.SMS, "接收 WAP 推送"),
        READ_MEDIA_IMAGES(Group.IMAGES, "读取照片"),
        READ_MEDIA_VIDEO(Group.IMAGES, "读取视频"),
        ACCESS_MEDIA_LOCATION(Group.IMAGES, "读取媒体位置信息"),
        READ_MEDIA_AUDIO(Group.MUSIC, "读取音频"),
        READ_EXTERNAL_STORAGE(Group.FILES, "读取共享存储"),
        BLUETOOTH_SCAN(Group.NEARBY, "扫描蓝牙设备"),
        BLUETOOTH_CONNECT(Group.NEARBY, "连接蓝牙设备"),
        BLUETOOTH_ADVERTISE(Group.NEARBY, "蓝牙广播"),
        NEARBY_WIFI_DEVICES(Group.NEARBY, "附近的无线网络"),
        UWB_RANGING(Group.NEARBY, "超宽带测距"),
        ACTIVITY_RECOGNITION(Group.ACTIVITY, "识别身体活动"),
        BODY_SENSORS(Group.SENSORS, "使用身体传感器");

        final Group group;
        final String label, permission;
        Access(Group group, String label) {
            this.group = group;
            this.label = label;
            permission = "android.permission." + (group == Group.LOCATION ? "ACCESS_" : "") + name();
        }
        boolean supportsForeground() {
            return group == Group.LOCATION || this == BODY_SENSORS || this == CAMERA || this == RECORD_AUDIO;
        }
    }

    static String[] permissions() {
        String[] names = new String[Access.values().length];
        for (Access access : Access.values()) names[access.ordinal()] = access.permission;
        return names;
    }

    private final Context context;
    private final PackageManager pm;
    private final SharedPreferences records;

    ContactShield(Context context) {
        this.context = context.getApplicationContext();
        pm = this.context.getPackageManager();
        records = this.context.getSharedPreferences("contact_shield_v1", Context.MODE_PRIVATE);
    }

    private static boolean valid(String pkg) {
        return pkg != null && pkg.length() <= 255 && PACKAGE.matcher(pkg).matches();
    }

    private boolean protectedRole(String pkg) {
        if (pkg.equals(context.getPackageName()) || pkg.equals("dev.wired.jimirig")
                || pkg.equals("com.topjohnwu.magisk") || pkg.equals(Telephony.Sms.getDefaultSmsPackage(context))
                || pm.checkSignatures("android", pkg) == PackageManager.SIGNATURE_MATCH) return true;
        TelecomManager calls = context.getSystemService(TelecomManager.class);
        if (calls != null && pkg.equals(calls.getDefaultDialerPackage())) return true;
        ResolveInfo home = pm.resolveActivity(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME),
                PackageManager.MATCH_DEFAULT_ONLY);
        if (home != null && home.activityInfo != null && pkg.equals(home.activityInfo.packageName)) return true;
        String input = Settings.Secure.getString(context.getContentResolver(), Settings.Secure.DEFAULT_INPUT_METHOD);
        if (input != null && input.startsWith(pkg + "/")) return true;
        DevicePolicyManager policy = context.getSystemService(DevicePolicyManager.class);
        List<ComponentName> admins = policy == null ? null : policy.getActiveAdmins();
        if (admins != null) for (ComponentName admin : admins) if (pkg.equals(admin.getPackageName())) return true;
        return false;
    }

    private static final class Snapshot {
        final String pkg, identity;
        final long update;
        final EnumSet<Access> granted = EnumSet.noneOf(Access.class);
        final boolean backgroundLocation, backgroundSensors;

        Snapshot(PackageManager pm, PackageInfo info) throws NoSuchAlgorithmException {
            pkg = info.packageName;
            update = info.lastUpdateTime;
            Signature[] keys = info.signingInfo.getApkContentsSigners();
            if (keys == null || keys.length == 0) throw new IllegalArgumentException();
            String[] digests = new String[keys.length];
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            for (int i = 0; i < keys.length; i++) digests[i] = Arrays.toString(sha.digest(keys[i].toByteArray()));
            Arrays.sort(digests);
            identity = info.applicationInfo.uid + ":" + info.firstInstallTime + ":" + Arrays.toString(digests);
            for (int i = 0; i < info.requestedPermissions.length; i++) {
                if ((info.requestedPermissionsFlags[i] & PackageInfo.REQUESTED_PERMISSION_GRANTED) == 0) continue;
                for (Access access : Access.values()) {
                    if (access.permission.equals(info.requestedPermissions[i])
                            && pm.checkPermission(access.permission, pkg) == PackageManager.PERMISSION_GRANTED) {
                        granted.add(access);
                    }
                }
            }
            backgroundLocation = pm.checkPermission("android.permission.ACCESS_BACKGROUND_LOCATION", pkg)
                    == PackageManager.PERMISSION_GRANTED;
            backgroundSensors = pm.checkPermission("android.permission.BODY_SENSORS_BACKGROUND", pkg)
                    == PackageManager.PERMISSION_GRANTED;
        }
    }

    private enum State {
        ALLOWED("allow"), FOREGROUND("foreground"), IGNORED("ignore"), OTHER("");
        final String mode;
        State(String mode) { this.mode = mode; }
    }

    static final class Target {
        final String pkg, label;
        final Group group;
        final boolean restore;
        private final String key, identity;
        private final long update;
        private final Access[] ops;
        private final State[] original;

        private Target(Snapshot app, Access access, SharedPreferences records) {
            pkg = app.pkg;
            update = app.update;
            group = access.group;
            // Location shares one background permission. Snapshot and verify both gates together.
            boolean paired = group == Group.LOCATION && app.granted.contains(Access.COARSE_LOCATION)
                    && app.granted.contains(Access.FINE_LOCATION);
            ops = paired ? new Access[]{Access.COARSE_LOCATION, Access.FINE_LOCATION} : new Access[]{access};
            label = paired ? "精确与大致位置" : access.label;
            // The original contacts key and value remain byte-for-byte compatible.
            key = access == Access.READ_CONTACTS ? pkg : pkg + ":" + (group == Group.LOCATION ? "LOCATION" : access.name());
            String suffix = group == Group.LOCATION ? ":" + Arrays.toString(ops) + ":" + app.backgroundLocation
                    : group == Group.SENSORS ? ":" + app.backgroundSensors : "";
            identity = app.identity + suffix;
            String value = records.getString(key, null);
            restore = value != null;
            original = restore ? decode(value) : null;
        }

        private String encode(State[] states) {
            String first = states[0].mode;
            if (states.length == 2) first += "," + states[1].mode;
            return first + ":" + identity;
        }

        private State[] decode(String saved) {
            int split = saved.indexOf(':');
            if (split < 0 || !saved.substring(split + 1).equals(identity)) return null;
            String[] names = saved.substring(0, split).split(",", -1);
            if (names.length != ops.length) return null;
            State[] states = new State[ops.length];
            for (int i = 0; i < names.length; i++) {
                if ("allow".equals(names[i])) states[i] = State.ALLOWED;
                else if ("foreground".equals(names[i]) && ops[i].supportsForeground()) states[i] = State.FOREGROUND;
                else return null;
            }
            return states;
        }

        private boolean matches(Target other) {
            return other != null && update == other.update && key.equals(other.key) && identity.equals(other.identity);
        }

        private String effect() {
            if (ops[0] == Access.GET_ACCOUNTS) return "账户列表可能为空或查询被拒绝，应用自己的账户仍可能可见。";
            if (ops[0] == Access.ACCESS_MEDIA_LOCATION) return "读取照片或视频时，系统可能移除原始位置信息。";
            return group.effect;
        }

        String explanation() {
            return restore ? "仅恢复此前保存的访问策略，不会重新授予已撤销的权限。"
                    : "保留系统授权，限制此项访问。" + effect();
        }
    }

    List<Target> reviewAll(String pkg) {
        List<Target> result = new ArrayList<>();
        if (!valid(pkg)) return result;
        try {
            if (context.checkSelfPermission(Manifest.permission.QUERY_ALL_PACKAGES)
                    != PackageManager.PERMISSION_GRANTED) return result;
            PackageInfo info = pm.getPackageInfo(pkg, PackageManager.GET_PERMISSIONS
                    | PackageManager.GET_SIGNING_CERTIFICATES);
            ApplicationInfo app = info.applicationInfo;
            if (!pkg.equals(info.packageName) || app.uid < 10000 || app.uid > 19999
                    || (app.flags & (ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP
                    | ApplicationInfo.FLAG_PERSISTENT)) != 0 || info.sharedUserId != null
                    || info.firstInstallTime <= 0 || info.requestedPermissions == null) return result;
            String[] packages = pm.getPackagesForUid(app.uid);
            if (packages == null || packages.length != 1 || !pkg.equals(packages[0]) || protectedRole(pkg)) return result;
            Snapshot appInfo = new Snapshot(pm, info);
            for (Access access : appInfo.granted) {
                if (access == Access.FINE_LOCATION && appInfo.granted.contains(Access.COARSE_LOCATION)) continue;
                Target target = new Target(appInfo, access, records);
                if (!target.restore || target.original != null) result.add(target);
            }
        } catch (PackageManager.NameNotFoundException | NoSuchAlgorithmException | RuntimeException unavailable) {
            result.clear();
        }
        return result;
    }

    Target review(String pkg, Access access) {
        for (Target target : reviewAll(pkg)) if (target.ops[0] == access) return target;
        return null;
    }

    // In Android 13 a UID mode overrides the package. Reject package restrictions, explicit
    // MODE_DEFAULT and unknown/ambiguous output instead of changing another policy.
    private static State parse(String output, Access access) throws IOException {
        if ("No operations.\nDefault mode: allow".equals(output)) return State.ALLOWED;
        String uid = null, pkg = null;
        for (String line : output.split("\n")) {
            Matcher match = OP.matcher(line);
            if (!match.matches() || !access.name().equals(match.group(2))) throw new IOException();
            if (match.group(1) != null && uid == null) uid = match.group(3);
            else if (match.group(1) == null && pkg == null) pkg = match.group(3);
            else throw new IOException();
        }
        if (pkg != null && !"allow".equals(pkg)) return State.OTHER;
        if ("ignore".equals(uid)) return State.IGNORED;
        if ("foreground".equals(uid) && access.supportsForeground()) return State.FOREGROUND;
        return uid == null && "allow".equals(pkg) ? State.ALLOWED : State.OTHER;
    }

    private static String appOp(String pkg, Access access, State mode) throws IOException, InterruptedException {
        if (!valid(pkg) || mode == State.OTHER) throw new IOException();
        if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
        String command = mode == null
                ? "/system/bin/cmd appops get --user 0 " + pkg + " " + access.name()
                : "/system/bin/cmd appops set --user 0 --uid " + pkg + " " + access.name() + " " + mode.mode;
        Process process = new ProcessBuilder("su", "-c", command).redirectErrorStream(true).start();
        try (InputStream input = process.getInputStream()) {
            process.getOutputStream().close();
            if (!process.waitFor(25, TimeUnit.SECONDS) || process.exitValue() != 0) throw new IOException();
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            byte[] buffer = new byte[512];
            int n;
            while ((n = input.read(buffer)) != -1) {
                if (bytes.size() + n > 4096) throw new IOException();
                bytes.write(buffer, 0, n);
            }
            String result = new String(bytes.toByteArray(), StandardCharsets.UTF_8).trim();
            if (mode != null && !result.isEmpty()) throw new IOException();
            return result;
        } finally {
            if (process.isAlive()) process.destroyForcibly();
        }
    }

    private static State read(Target target, int index) throws IOException, InterruptedException {
        Access op = target.ops[index];
        return parse(appOp(target.pkg, op, null), op);
    }

    private boolean unchanged(Target target) {
        return target.matches(review(target.pkg, target.ops[0]));
    }

    String confirm(Target target, BooleanSupplier foreground) {
        if (Looper.myLooper() == Looper.getMainLooper()) return "请在后台线程执行";
        synchronized (LOCK) {
            if (!foreground.getAsBoolean()) return "页面已离开，操作取消";
            Target now = review(target.pkg, target.ops[0]);
            if (!target.matches(now) || !Arrays.equals(target.original, now.original)) return "应用或权限已变化，请重新选择";
            try {
                State[] current = new State[target.ops.length];
                boolean change = false;
                for (int i = 0; i < current.length; i++) {
                    if (!foreground.getAsBoolean()) return "请回到当前页面重新确认";
                    current[i] = read(target, i);
                    if (target.restore) {
                        if (current[i] == State.IGNORED) change = true;
                        else if (current[i] != target.original[i]) return "系统策略已变化，未覆盖";
                    } else {
                        if (current[i] != State.ALLOWED && current[i] != State.FOREGROUND) return "已有其他访问策略，未覆盖";
                        change = true;
                    }
                }
                if (!unchanged(target)) return "应用或权限发生变化，已停止";
                if (!foreground.getAsBoolean()) return "请回到当前页面重新确认";
                if (!target.restore && !records.edit().putString(target.key, target.encode(current)).commit()) {
                    return "无法保存恢复记录，未更改";
                }
                for (int i = 0; i < current.length; i++) {
                    State desired = target.restore ? target.original[i] : State.IGNORED;
                    if (current[i] == desired) continue;
                    if (!unchanged(target) || !foreground.getAsBoolean()) return "操作中断，已保留恢复记录";
                    appOp(target.pkg, target.ops[i], desired);
                }
                for (int i = 0; i < current.length; i++) {
                    State desired = target.restore ? target.original[i] : State.IGNORED;
                    if (read(target, i) != desired) return "未能核实全部策略，已保留恢复记录";
                }
                if (!unchanged(target)) return "授权已变化，已保留恢复记录";
                if (!target.restore) return "已限制" + target.label;
                if (!records.edit().remove(target.key).commit()) return "已恢复，记录清理失败";
                return change ? "已恢复" + target.label : "原策略已生效，未更改系统设置";
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return records.contains(target.key) ? "操作中断，已保留恢复记录" : "操作已取消";
            } catch (IOException | RuntimeException unavailable) {
                return records.contains(target.key) ? "未完成核验，已保留恢复记录" : "未获授权或无法核实访问策略，未更改";
            }
        }
    }
}
