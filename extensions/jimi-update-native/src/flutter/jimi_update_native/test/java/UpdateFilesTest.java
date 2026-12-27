// 测试阅读说明：本文件覆盖“Update Files”的回归场景。
// 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;

/** Synthetic bytes only: this suite neither builds nor installs an APK. */
public final class UpdateFilesTest {
    private static int checks;
    private static final String ABC_HASH =
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";

    interface Checked { void run() throws Exception; }
    private static void rejected(String expected, Checked run) throws Exception {
        try { run.run(); throw new AssertionError("accepted " + expected); }
        catch (SecurityException error) {
            if (!expected.equals(error.getMessage())) throw new AssertionError(error);
        }
        checks++;
    }
    private static void check(boolean value) {
        if (!value) throw new AssertionError("failed check " + checks);
        checks++;
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 1) throw new IllegalArgumentException("requires non-C test output directory");
        Path output = Path.of(args[0]).toAbsolutePath().normalize();
        if (output.toString().toUpperCase().startsWith("C:")) {
            throw new IllegalArgumentException("test fixtures must stay off C:");
        }
        Files.createDirectories(output);
        Path root = Files.createTempDirectory(output, "native-files-");
        Path data = Files.createDirectories(root.resolve("app-data"));
        Path apkDir = Files.createDirectories(data.resolve("files/jimi_updates/apk"));
        Path source = apkDir.resolve("synthetic.apk");
        Files.write(source, new byte[] {97, 98, 99});
        check(UpdateFiles.privateApk(data.toFile(), source.toString()).equals(source.toFile().getCanonicalFile()));
        rejected("absolute_path_required", () -> UpdateFiles.privateApk(data.toFile(), "jimi_updates/apk/a.apk"));
        rejected("path_traversal", () -> UpdateFiles.privateApk(data.toFile(), apkDir + "/../apk/synthetic.apk"));
        rejected("path_traversal", () -> UpdateFiles.privateApk(data.toFile(), apkDir + "/./synthetic.apk"));
        rejected("symlink_or_noncanonical_path", () -> UpdateFiles.privateApk(data.toFile(), apkDir + "//synthetic.apk"));
        Path sibling = Files.createDirectories(root.resolve("app-data-other/jimi_updates/apk")).resolve("a.apk");
        Files.write(sibling, new byte[] {1});
        rejected("outside_app_data", () -> UpdateFiles.privateApk(data.toFile(), sibling.toString()));
        Path wrong = data.resolve("files/a.apk");
        Files.write(wrong, new byte[] {1});
        rejected("outside_update_apk_directory", () -> UpdateFiles.privateApk(data.toFile(), wrong.toString()));
        Path empty = apkDir.resolve("empty.apk"); Files.createFile(empty);
        rejected("apk_size_limit", () -> UpdateFiles.privateApk(data.toFile(), empty.toString()));
        Path badSuffix = apkDir.resolve("fake.zip"); Files.write(badSuffix, new byte[] {1});
        rejected("regular_apk_required", () -> UpdateFiles.privateApk(data.toFile(), badSuffix.toString()));
        Path directory = Files.createDirectories(apkDir.resolve("directory.apk"));
        rejected("regular_apk_required", () -> UpdateFiles.privateApk(data.toFile(), directory.toString()));
        Path huge = apkDir.resolve("sparse-size-only.apk");
        try (RandomAccessFile file = new RandomAccessFile(huge.toFile(), "rw")) {
            file.setLength(UpdateFiles.MAX_APK_BYTES);
            check(UpdateFiles.privateApk(data.toFile(), huge.toString()).length() == UpdateFiles.MAX_APK_BYTES);
            file.setLength(UpdateFiles.MAX_APK_BYTES + 1);
        }
        rejected("apk_size_limit", () -> UpdateFiles.privateApk(data.toFile(), huge.toString()));
        Files.delete(huge);
        try {
            Path link = Files.createSymbolicLink(apkDir.resolve("symlink.apk"), source);
            rejected("symlink_or_noncanonical_path", () -> UpdateFiles.privateApk(data.toFile(), link.toString(), file -> Files.isSymbolicLink(file.toPath())));
            Files.delete(link);
            Path dirLink = Files.createSymbolicLink(data.resolve("linked"), data.resolve("files"));
            rejected("symlink_or_noncanonical_path", () -> UpdateFiles.privateApk(data.toFile(), dirLink.resolve("jimi_updates/apk/synthetic.apk").toString(), file -> Files.isSymbolicLink(file.toPath())));
            Files.delete(dirLink);
        } catch (java.nio.file.FileSystemException | UnsupportedOperationException denied) {
            System.out.println("SYMLINK TEST UNAVAILABLE: " + denied.getClass().getSimpleName());
        }
        check(UpdateFiles.sha256Argument(ABC_HASH.toUpperCase()).equals(ABC_HASH));
        rejected("invalid_sha256", () -> UpdateFiles.sha256Argument(null));
        rejected("invalid_sha256", () -> UpdateFiles.sha256Argument("g".repeat(64)));
        rejected("invalid_sha256", () -> UpdateFiles.sha256Argument(ABC_HASH + "\n"));
        ByteArrayOutputStream copied = new ByteArrayOutputStream();
        check(UpdateFiles.copyVerified(source.toFile(), copied, ABC_HASH) == 3);
        check(Arrays.equals(copied.toByteArray(), new byte[] {97, 98, 99}));
        rejected("sha256_mismatch", () -> UpdateFiles.copyVerified(source.toFile(), new ByteArrayOutputStream(), "0".repeat(64)));
        rejected("apk_size_limit", () -> UpdateFiles.copyVerified(new ByteArrayInputStream(new byte[] {97, 98, 99}), new ByteArrayOutputStream(), ABC_HASH, 2));
        rejected("empty_apk", () -> UpdateFiles.copyVerified(new ByteArrayInputStream(new byte[0]), new ByteArrayOutputStream(), ABC_HASH, 1));
        check(UpdateFiles.MAX_APK_BYTES == 1073741824L);
        System.out.println("UpdateFilesTest passed " + checks + " checks; fixtures=" + root);
    }
}
