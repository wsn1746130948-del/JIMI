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
import java.util.Arrays;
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
            "(Uid mode: )?READ_CONTACTS: (allow|ignore|deny|default|foreground)(?:; [^\\r\\n]*| \\(running\\))?");
    private static final String READ = Manifest.permission.READ_CONTACTS;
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

    // Never offer a stale record to a reinstallation or package with a different signing key.
    Target review(String pkg) {
        Target target = inspect(pkg);
        if (target == null || (target.restore && !target.record.equals(records.getString(pkg, null)))) return null;
        return target;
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

    static final class Target {
        final String pkg;
        final boolean restore;
        private final String record;
        private final long update;

        private Target(PackageInfo info, boolean restore) throws NoSuchAlgorithmException {
            pkg = info.packageName;
            this.restore = restore;
            // A normal same-key update may be restored, but never continue a write across an update.
            Signature[] keys = info.signingInfo.getApkContentsSigners();
            if (keys == null || keys.length == 0) throw new IllegalArgumentException();
            String[] digests = new String[keys.length];
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            for (int i = 0; i < keys.length; i++) digests[i] = Arrays.toString(sha.digest(keys[i].toByteArray()));
            Arrays.sort(digests);
            record = "allow:" + info.applicationInfo.uid + ":" + info.firstInstallTime + ":" + Arrays.toString(digests);
            update = info.lastUpdateTime;
        }

        private boolean matches(Target other) {
            return other != null && update == other.update && record.equals(other.record);
        }
    }

    private Target inspect(String pkg) {
        if (!valid(pkg)) return null;
        try {
            if (context.checkSelfPermission(Manifest.permission.QUERY_ALL_PACKAGES)
                    != PackageManager.PERMISSION_GRANTED) return null;
            PackageInfo info = pm.getPackageInfo(pkg, PackageManager.GET_PERMISSIONS
                    | PackageManager.GET_SIGNING_CERTIFICATES);
            ApplicationInfo app = info.applicationInfo;
            if (!pkg.equals(info.packageName) || app.uid < 10000 || app.uid > 19999
                    || (app.flags & (ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP
                    | ApplicationInfo.FLAG_PERSISTENT)) != 0 || info.sharedUserId != null
                    || info.firstInstallTime <= 0 || info.requestedPermissions == null
                    || pm.checkPermission(READ, pkg) != PackageManager.PERMISSION_GRANTED) return null;
            String[] packages = pm.getPackagesForUid(app.uid);
            if (packages == null || packages.length != 1 || !pkg.equals(packages[0]) || protectedRole(pkg)) return null;
            for (int i = 0; i < info.requestedPermissions.length; i++) {
                if (READ.equals(info.requestedPermissions[i])
                        && (info.requestedPermissionsFlags[i] & PackageInfo.REQUESTED_PERMISSION_GRANTED) != 0) {
                    return new Target(info, records.contains(pkg));
                }
            }
        } catch (PackageManager.NameNotFoundException | NoSuchAlgorithmException | RuntimeException unavailable) {
            // Incomplete package metadata is never sufficient to change a UID.
        }
        return null;
    }

    private enum State { ALLOWED, IGNORED, OTHER }

    // Android 13 get <package> includes any UID override, which takes priority over package mode.
    // READ_CONTACTS's factory mode is "allow". An explicit "default" is a distinct AppOp mode.
    private static State parse(String output) throws IOException {
        if ("No operations.\nDefault mode: allow".equals(output)) return State.ALLOWED;
        String uid = null;
        String pkg = null;
        for (String line : output.split("\n")) {
            Matcher match = OP.matcher(line);
            if (!match.matches()) throw new IOException();
            if (match.group(1) != null && uid == null) uid = match.group(2);
            else if (match.group(1) == null && pkg == null) pkg = match.group(2);
            else throw new IOException();
        }
        if (pkg != null && !"allow".equals(pkg)) return State.OTHER;
        if ("ignore".equals(uid)) return State.IGNORED;
        return uid == null && "allow".equals(pkg) ? State.ALLOWED : State.OTHER;
    }

    private enum Operation { GET, SHIELD, RESTORE }

    private static String appOp(String pkg, Operation op) throws IOException, InterruptedException {
        if (!valid(pkg)) throw new IOException();
        if (Thread.currentThread().isInterrupted()) throw new InterruptedException();
        String command = op == Operation.GET
                ? "/system/bin/cmd appops get --user 0 " + pkg + " READ_CONTACTS"
                : "/system/bin/cmd appops set --user 0 --uid " + pkg + " READ_CONTACTS "
                    + (op == Operation.SHIELD ? "ignore" : "allow");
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
            if (op != Operation.GET && !result.isEmpty()) throw new IOException();
            return result;
        } finally {
            if (process.isAlive()) process.destroyForcibly();
        }
    }

    private String clear(String pkg, String message) {
        return records.edit().remove(pkg).commit() ? message : "当前已允许读取，恢复记录清理失败";
    }

    String confirm(Target target, BooleanSupplier foreground) {
        if (Looper.myLooper() == Looper.getMainLooper()) return "请在后台线程执行";
        String pkg = target.pkg;
        boolean restore = target.restore;
        synchronized (LOCK) {
            if (!foreground.getAsBoolean()) return "页面已离开，操作取消";
            Target now = review(pkg);
            if (!target.matches(now) || restore != now.restore) return "应用或权限发生变化，请重新选择";
            try {
                State current = parse(appOp(pkg, Operation.GET));
                if (!target.matches(inspect(pkg))) return "应用或权限发生变化，已停止";
                if (!foreground.getAsBoolean()) return "请回到当前页面重新确认";
                if (restore && current == State.ALLOWED) return clear(pkg, "当前已允许读取，未更改系统设置");
                if (current != (restore ? State.IGNORED : State.ALLOWED)) return "已有其他读取策略，未覆盖";

                // Persist before mutation, including the case where su exits before we can verify.
                if (!restore && !records.edit().putString(pkg, target.record).commit()) return "无法保存恢复记录，未更改";
                if (!foreground.getAsBoolean()) return "操作中断，已保留恢复记录";
                appOp(pkg, restore ? Operation.RESTORE : Operation.SHIELD);
                State actual = parse(appOp(pkg, Operation.GET));
                if (!target.matches(inspect(pkg)) || actual != (restore ? State.ALLOWED : State.IGNORED)) {
                    return "未能核实读取策略，已保留恢复记录";
                }
                return restore ? clear(pkg, "已恢复通讯录读取策略") : "已限制通讯录读取";
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return records.contains(pkg) ? "操作中断，已保留恢复记录" : "操作已取消";
            } catch (IOException | RuntimeException unavailable) {
                return records.contains(pkg) ? "未完成核验，已保留恢复记录" : "未获授权或无法核实读取策略，未更改";
            }
        }
    }
}
