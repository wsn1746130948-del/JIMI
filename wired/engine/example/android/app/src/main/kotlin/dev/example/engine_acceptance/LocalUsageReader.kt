package dev.example.engine_acceptance

import android.app.AppOpsManager
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Process
import android.os.UserManager
import java.util.Calendar

/** One explicit query. No listener, raw events, on-disk state or automatic refresh. */
internal class LocalUsageReader(private val context: Context) {
    fun hasAccess(): Boolean {
        val ops = context.getSystemService(AppOpsManager::class.java) ?: return false
        val op = AppOpsManager.OPSTR_GET_USAGE_STATS
        val uid = Process.myUid()
        return try {
            val mode = ops.checkOpNoThrow(op, uid, context.packageName)
            mode == AppOpsManager.MODE_ALLOWED
        } catch (_: SecurityException) {
            false
        }
    }

    fun query(): Map<String, Any> {
        val calendar = Calendar.getInstance()
        val end = calendar.timeInMillis
        calendar.add(Calendar.DAY_OF_YEAR, -6)
        calendar.set(Calendar.HOUR_OF_DAY, 0)
        calendar.set(Calendar.MINUTE, 0)
        calendar.set(Calendar.SECOND, 0)
        calendar.set(Calendar.MILLISECOND, 0)
        val start = calendar.timeInMillis
        fun response(status: String, apps: List<Map<String, Any?>> = emptyList()) = mapOf(
            "status" to status, "windowStartMs" to start, "windowEndMs" to end, "apps" to apps
        )

        if (!hasAccess()) return response("denied")
        return try {
            val users = context.getSystemService(UserManager::class.java)
            if (users?.isUserUnlocked != true) return response("unavailable")
            val manager = context.getSystemService(UsageStatsManager::class.java)
                ?: return response("unavailable")
            // Android may return whole daily bins overlapping the requested calendar window.
            val stats = manager.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, end)
                ?: return response(if (hasAccess()) "unavailable" else "denied")
            val excluded = ignoredPackages()
            val labels = launchableLabels(excluded)
            val daily = mutableMapOf<Pair<String, Long>, Long>()
            for (stat in stats) {
                val pkg = stat.packageName ?: continue
                val millis = stat.totalTimeInForeground
                if (pkg in excluded || !packageId.matches(pkg) || millis <= 0 ||
                    stat.lastTimeStamp <= start || stat.firstTimeStamp >= end) continue
                val key = Pair(pkg, stat.firstTimeStamp)
                daily[key] = maxOf(daily[key] ?: 0L, millis)
            }
            val totals = mutableMapOf<String, Long>()
            for ((key, millis) in daily) {
                totals[key.first] = (totals[key.first] ?: 0L) + millis
            }
            val apps = (labels.keys + totals.keys).sorted().map { pkg ->
                mapOf("packageName" to pkg, "label" to labels[pkg], "foregroundMs" to (totals[pkg] ?: 0L))
            }
            // A switch to Settings can revoke access during a query. Discard all rows in that case.
            if (hasAccess()) response("ok", apps) else response("denied")
        } catch (_: SecurityException) {
            response(if (hasAccess()) "unavailable" else "denied")
        } catch (_: RuntimeException) {
            // OEMs may expose the settings toggle without a functioning usage service.
            response("unavailable")
        }
    }

    private fun launchableLabels(excluded: Set<String>): Map<String, String> {
        val pm = context.packageManager
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val labels = mutableMapOf<String, String>()
        @Suppress("DEPRECATION")
        val entries = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.queryIntentActivities(launcher, PackageManager.ResolveInfoFlags.of(0))
        } else {
            pm.queryIntentActivities(launcher, 0)
        }
        for (entry in entries) {
            val activity = entry.activityInfo ?: continue
            val pkg = activity.packageName
            if (pkg in excluded || pkg in labels || !activity.enabled || !activity.exported) continue
            val app = activity.applicationInfo
            if (!app.enabled) continue
            val label = app.loadLabel(pm).toString().trim()
            labels[pkg] = label.ifEmpty { pkg }
        }
        return labels
    }

    private fun ignoredPackages(): Set<String> {
        val home = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
        val pm = context.packageManager
        @Suppress("DEPRECATION")
        val resolved = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.resolveActivity(home, PackageManager.ResolveInfoFlags.of(PackageManager.MATCH_DEFAULT_ONLY.toLong()))
        } else {
            pm.resolveActivity(home, PackageManager.MATCH_DEFAULT_ONLY)
        }
        val defaultHome = resolved?.activityInfo?.packageName
        return systemNoise + listOfNotNull(context.packageName, defaultHome)
    }

    companion object {
        private val packageId = Regex("[a-zA-Z][a-zA-Z0-9_]*(\\.[a-zA-Z][a-zA-Z0-9_]*)+")
        // Exact names: preinstalled browsers, cameras and other regular apps still qualify.
        private val systemNoise = setOf(
            "android", "com.android.systemui", "com.android.settings", "com.android.shell",
            "com.android.permissioncontroller", "com.google.android.permissioncontroller",
            "com.android.packageinstaller", "com.google.android.packageinstaller",
            "com.android.launcher", "com.android.launcher2", "com.android.launcher3",
            "com.google.android.apps.nexuslauncher", "com.android.intentresolver"
        )
    }
}
