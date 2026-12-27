// 测试阅读说明：本文件覆盖“Cache Storage Info”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import java.io.File;
import java.io.IOException;
import java.io.InterruptedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

/** Uses synthetic roots supplied by the offline test runner, never app data. */
public final class CacheStorageInfoTest {
    public static void main(String[] args) throws Exception {
        Path fixture = Path.of(args[0]);
        Path internal = Files.createDirectories(fixture.resolve("cache"));
        Path nested = Files.createDirectories(internal.resolve("nested"));
        Path external = Files.createDirectories(fixture.resolve("external-cache"));
        Path outside = Files.createDirectories(fixture.resolve("files"));
        Path code = Files.createDirectories(fixture.resolve("code_cache"));
        Files.write(internal.resolve("a.bin"), new byte[11]);
        Files.write(nested.resolve("b.bin"), new byte[7]);
        Files.write(external.resolve("c.bin"), new byte[5]);
        Files.write(outside.resolve("private.bin"), new byte[100]);
        Files.write(code.resolve("shader.bin"), new byte[200]);
        CacheStorageInfo.LinkChecker links = file -> Files.isSymbolicLink(file.toPath());
        Map<String, Object> value = CacheStorageInfo.read(internal.toFile(),
                new File[] {external.toFile(), internal.resolve(".").toFile(), nested.toFile(), null}, links);
        require(Boolean.TRUE.equals(value.get("available")));
        require(((Number) value.get("total_bytes")).longValue() == 23);
        require(((Number) value.get("failed_files")).longValue() == 0);
        List<?> roots = (List<?>) value.get("cache_roots");
        require(roots.size() == 3);
        require(roots.contains(internal.toFile().getCanonicalPath()));
        require(!roots.contains(code.toFile().getCanonicalPath()));
        require(!roots.contains(outside.toFile().getCanonicalPath()));
        require(Files.size(internal.resolve("a.bin")) == 11); // inspection never deletes

        // A link checker spy proves an excluded subtree is never traversed,
        // even on hosts where real symlink creation requires extra privileges.
        Path denied = Files.createDirectories(internal.resolve("link-like"));
        Files.write(denied.resolve("secret.bin"), new byte[300]);
        value = CacheStorageInfo.read(internal.toFile(), null, file -> {
            if (file.getName().equals("secret.bin")) throw new AssertionError("followed a link");
            return file.getName().equals("link-like") || links.isLink(file);
        });
        require(((Number) value.get("total_bytes")).longValue() == 18);
        value = CacheStorageInfo.read(external.toFile(), null, file -> {
            if (file.getName().equals("c.bin")) throw new IOException("metadata denied");
            return false;
        });
        require(((Number) value.get("total_bytes")).longValue() == 0);
        require(((Number) value.get("failed_files")).longValue() == 1);

        boolean actualLink = false;
        try {
            Files.createSymbolicLink(external.resolve("escape"), outside);
            Files.createSymbolicLink(external.resolve("loop"), external);
            actualLink = true;
        } catch (IOException | UnsupportedOperationException | SecurityException ignored) { }
        value = CacheStorageInfo.read(external.toFile(), null, links);
        require(((Number) value.get("total_bytes")).longValue() == 5);
        require(Files.size(outside.resolve("private.bin")) == 100);
        value = CacheStorageInfo.read(new File(File.separator), new File[] {new File("relative-cache")}, links);
        require(Boolean.FALSE.equals(value.get("available")));
        require(!value.containsKey("cache_roots"));
        AtomicLong clock = new AtomicLong();
        value = CacheStorageInfo.read(external.toFile(), null, links,
                () -> clock.getAndAdd(10), 100_000, 5);
        require(Boolean.TRUE.equals(value.get("available")));
        require(((Number) value.get("failed_files")).longValue() > 0);
        require(((Number) value.get("total_bytes")).longValue() == 0);
        value = CacheStorageInfo.read(external.toFile(), null, links, () -> 0L, 1, 1000);
        require(((Number) value.get("failed_files")).longValue() > 0);
        require(((Number) value.get("total_bytes")).longValue() == 0);
        Thread.currentThread().interrupt();
        try {
            CacheStorageInfo.read(internal.toFile(), null, links);
            throw new AssertionError("interrupted scan continued");
        } catch (InterruptedIOException expected) {
            require(Thread.interrupted());
        }
        System.out.println("CacheStorageInfo fixtures passed; real symlinks=" + actualLink);
    }

    private static void require(boolean value) {
        if (!value) throw new AssertionError("Cache storage inspection contract failed");
    }
}
