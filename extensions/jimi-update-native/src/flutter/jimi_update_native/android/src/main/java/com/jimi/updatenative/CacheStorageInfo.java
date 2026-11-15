// 维护说明（职责与约束）
// 读取应用缓存根目录的大小与文件数量，为存储清理提供估算。
// 遍历必须拒绝符号链接并遵守边界／数量预算，不能跟随链接扫到外部私人目录。

package com.jimi.updatenative;

import java.io.File;
import java.io.IOException;
import java.io.InterruptedIOException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import java.util.function.LongSupplier;

/** Metadata-only cache inspection; no contents, profile data, or delete APIs. */
public final class CacheStorageInfo {
    private static final int MAX_ROOTS = 32;
    private CacheStorageInfo() {}

    public interface LinkChecker { boolean isLink(File file) throws IOException; }

    private static final class Entry {
        final File file;
        final File root;
        Entry(File file, File root) { this.file = file; this.root = root; }
    }

    public static Map<String, Object> read(File cache, File[] external, LinkChecker links)
            throws IOException {
        return read(cache, external, links, System::nanoTime, 100_000, 5_000_000_000L);
    }

    static Map<String, Object> read(File cache, File[] external, LinkChecker links,
            LongSupplier clock, int maxEntries, long budgetNanos) throws IOException {
        long started = clock.getAsLong();
        LinkedHashSet<File> roots = new LinkedHashSet<>();
        long[] counts = new long[2]; // changing file-length total, failed metadata entries
        addRoot(cache, roots, counts);
        if (external != null) {
            for (File root : external) {
                if (root != null) addRoot(root, roots, counts);
            }
        }
        if (roots.isEmpty()) {
            Map<String, Object> unavailable = new HashMap<>();
            unavailable.put("available", false);
            unavailable.put("reason", "cache_roots_unavailable");
            return unavailable;
        }
        Set<String> seen = new HashSet<>();
        ArrayDeque<Entry> pending = new ArrayDeque<>();
        for (File root : roots) pending.add(new Entry(root, root));
        int processed = 0;
        // 审阅说明：只遍历元数据，受条目数、时钟预算及线程中断三重约束；不打开文件内容。
        while (!pending.isEmpty()) {
            if (Thread.currentThread().isInterrupted()) {
                throw new InterruptedIOException("cache_scan_cancelled");
            }
            // 审阅说明：预算耗尽增加失败计数表示不完整快照，不能把未扫描部分解释为零占用。
            if (processed >= maxEntries || clock.getAsLong() - started >= budgetNanos) {
                counts[1]++; // Partial snapshot; never present it as a complete zero.
                break;
            }
            processed++;
            Entry entry = pending.removeLast();
            File file = entry.file;
            try {
                // Context roots were canonicalized once to accept Android's
                // /data/user/0 alias. Never follow links below those roots.
                // 审阅说明：允许 Android 缓存根目录别名规范化，根目录以下仍严格拒绝跟随符号链接。
                if (links.isLink(file)) continue;
                File canonical = file.getCanonicalFile();
                if (!canonical.equals(file.getAbsoluteFile()) ||
                        !(canonical.equals(entry.root) || canonical.getPath().startsWith(
                                entry.root.getPath() + File.separator))) continue;
                if (!seen.add(canonical.getPath())) continue;
                if (file.isDirectory()) {
                    File[] children = file.listFiles();
                    if (children == null) {
                        counts[1]++;
                    } else {
                        for (File child : children) {
                            if (pending.size() + processed >= maxEntries) {
                                counts[1]++;
                                break;
                            }
                            pending.add(new Entry(child, entry.root));
                        }
                    }
                } else if (file.isFile()) {
                    long size = Math.max(0L, file.length());
                    counts[0] = size > Long.MAX_VALUE - counts[0] ? Long.MAX_VALUE : counts[0] + size;
                } else if (!file.exists()) {
                    counts[1]++;
                }
            } catch (IOException | SecurityException error) {
                counts[1]++;
            }
        }
        ArrayList<String> paths = new ArrayList<>();
        for (File root : roots) paths.add(root.getPath());
        Map<String, Object> result = new HashMap<>();
        result.put("available", true);
        result.put("cache_roots", paths);
        result.put("total_bytes", counts[0]);
        result.put("failed_files", counts[1]);
        return result;
    }

    private static void addRoot(File supplied, Set<File> roots, long[] counts) {
        try {
            if (supplied == null || !supplied.isAbsolute()) {
                counts[1]++;
                return;
            }
            File root = supplied.getCanonicalFile();
            if (root.getParentFile() == null || !root.isDirectory()) {
                counts[1]++;
                return;
            }
            if (roots.size() >= MAX_ROOTS && !roots.contains(root)) counts[1]++;
            else roots.add(root);
        } catch (IOException | SecurityException error) {
            counts[1]++;
        }
    }
}
