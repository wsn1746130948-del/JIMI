// 维护说明（职责与约束）
// 安装更新文件的私有目录、尺寸与复制校验工具。
// 规范化路径后再确认目录归属，防止越界或链接绕过；未完成副本不能作为已验证安装包使用。

package com.jimi.updatenative;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InterruptedIOException;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Locale;

/** Android-independent safety policy, so boundary tests require no Android VM. */
public final class UpdateFiles {
    // Mirror jimi_update_protocol.MAX_APK_SIZE for packages containing offline model assets.
    public static final long MAX_APK_BYTES = 1024L * 1024L * 1024L;

    private UpdateFiles() {}

    public interface LinkChecker { boolean isLink(File file) throws IOException; }

    public static String sha256Argument(String value) {
        if (value == null || !value.matches("[0-9a-fA-F]{64}")) {
            throw new SecurityException("invalid_sha256");
        }
        return value.toLowerCase(Locale.ROOT);
    }

    public static File privateApk(File dataDir, String path) throws IOException {
        return privateApk(dataDir, path,
                file -> !file.getAbsoluteFile().equals(file.getCanonicalFile()));
    }

    // 审阅说明：拒绝路径折叠、越界及任意一级符号链接；只接受应用私有 jimi_updates/apk 内普通文件。
    public static File privateApk(File dataDir, String path, LinkChecker links) throws IOException {
        if (path == null || path.indexOf('\0') >= 0) {
            throw new SecurityException("invalid_path");
        }
        File candidate = new File(path);
        if (!candidate.isAbsolute()) throw new SecurityException("absolute_path_required");
        // Android filenames containing a backslash have no role in this API.
        // Windows accepts its normal separator only for the standalone helper tests.
        String normalized = File.separatorChar == '\\' ? path.replace('\\', '/') : path;
        if (File.separatorChar != '\\' && path.indexOf('\\') >= 0) {
            throw new SecurityException("invalid_path");
        }
        for (String part : normalized.split("/", -1)) {
            if (part.equals(".") || part.equals("..")) {
                throw new SecurityException("path_traversal");
            }
        }
        File root = dataDir.getCanonicalFile();
        File absolute = candidate.getAbsoluteFile();
        File canonical = candidate.getCanonicalFile();
        String absoluteText = File.separatorChar == '\\'
                ? absolute.getPath().replace('\\', '/') : absolute.getPath();
        if (!normalized.equals(absoluteText)) {
            throw new SecurityException("symlink_or_noncanonical_path");
        }
        // Canonical mismatch detects a symlink in any candidate path component.
        if (!absolute.equals(canonical)) throw new SecurityException("symlink_or_noncanonical_path");
        String rootPrefix = root.getPath() + File.separator;
        if (!canonical.getPath().startsWith(rootPrefix)) {
            throw new SecurityException("outside_app_data");
        }
        // Android supplies lstat (available on API 21+) instead of java.nio.file,
        // whose Android API level is 26. Tests supply the host OS's link detector.
        File component = absolute;
        while (component != null && !component.equals(root)) {
            if (links.isLink(component)) throw new SecurityException("symlink_or_noncanonical_path");
            component = component.getParentFile();
        }
        if (component == null) throw new SecurityException("outside_app_data");
        String relative = canonical.getPath().substring(rootPrefix.length());
        String[] parts = relative.split(File.separatorChar == '\\' ? "\\\\" : "/");
        boolean updateDirectory = false;
        for (int i = 0; i + 2 < parts.length; i++) {
            if (parts[i].equals("jimi_updates") && parts[i + 1].equals("apk")) {
                updateDirectory = true;
                break;
            }
        }
        if (!updateDirectory) throw new SecurityException("outside_update_apk_directory");
        if (!canonical.getName().endsWith(".apk") || !canonical.isFile()) {
            throw new SecurityException("regular_apk_required");
        }
        if (canonical.length() <= 0 || canonical.length() > MAX_APK_BYTES) {
            throw new SecurityException("apk_size_limit");
        }
        return canonical;
    }

    public static long copyVerified(File source, OutputStream output, String expected)
            throws IOException {
        try (InputStream input = new FileInputStream(source)) {
            return copyVerified(input, output, expected, MAX_APK_BYTES);
        }
    }

    // 审阅说明：逐块复制同时检查中断、体积及 SHA-256；调用者负责失败时丢弃未完成目标。
    public static long copyVerified(InputStream input, OutputStream output,
            String expected, long limit) throws IOException {
        String hash = sha256Argument(expected);
        if (limit <= 0 || limit > MAX_APK_BYTES) throw new SecurityException("apk_size_limit");
        MessageDigest digest;
        try {
            digest = MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
        byte[] buffer = new byte[64 * 1024];
        long count = 0;
        int size;
        while ((size = input.read(buffer)) != -1) {
            if (Thread.currentThread().isInterrupted()) {
                throw new InterruptedIOException("update_cancelled");
            }
            if (size == 0) continue;
            if (size > limit - count) throw new SecurityException("apk_size_limit");
            count += size;
            digest.update(buffer, 0, size);
            output.write(buffer, 0, size);
        }
        if (count == 0) throw new SecurityException("empty_apk");
        byte[] expectedBytes = new byte[32];
        for (int i = 0; i < expectedBytes.length; i++) {
            expectedBytes[i] = (byte) Integer.parseInt(hash.substring(i * 2, i * 2 + 2), 16);
        }
        if (!MessageDigest.isEqual(digest.digest(), expectedBytes)) {
            throw new SecurityException("sha256_mismatch");
        }
        return count;
    }
}
