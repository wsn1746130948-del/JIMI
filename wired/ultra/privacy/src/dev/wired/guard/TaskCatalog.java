package dev.wired.guard;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** One foreground snapshot. The privileged process only returns a narrow record
 * of task identity. No caller-supplied arguments, intent text, activity names,
 * extras, URLs or task descriptions cross into the app. */
final class TaskCatalog {
    // Android 13 (LineageOS 20). Require a real list header even for an empty
    // list. Each header and end marker prevent joining unrelated records.
    private static final String COMMAND =
            "/system/bin/dumpsys activity recents"
            + " | /system/bin/grep -E '^(  Recent tasks:|  \\* Recent #[0-9]+:|    (userId|intent|mActivityComponent|taskId)=)'"
            + " | /system/bin/sed -nE '"
            + "s/^  Recent tasks:.*/READY/p;"
            + "s/^  \\* Recent #[0-9]+: Task\\{[^ ]+ #([0-9]+) type=([a-z]+).*/T \\1 \\2/p;"
            + "s/^    userId=0 effectiveUid=([a-z0-9]+) .*mUserSetupComplete=true.*/U \\1/p;"
            + "s/^    intent=\\{.*flg=0x([0-9A-Fa-f]+) .*cmp=([A-Za-z0-9_.]+)\\/.*/F \\1 \\2/p;"
            + "s/^    mActivityComponent=([A-Za-z0-9_.]+)\\/.*/P \\1/p;"
            + "s/^    taskId=([0-9]+) .*/E \\1/p'";
    private static final Pattern RECORD = Pattern.compile(
            "(?m)^T ([1-9][0-9]{0,4}) standard\\n"
            + "U (u0a[0-9]{1,5}|[0-9]{1,5})\\n"
            + "F ([0-9a-fA-F]{1,8}) ([a-zA-Z][a-zA-Z0-9_]*(?:\\.[a-zA-Z][a-zA-Z0-9_]*)+)\\n"
            + "P \\4\\nE \\1$");
    private static final int EXCLUDE_FROM_RECENTS = 0x00800000;
    private static final int MAX_BYTES = 32768;

    final int taskId, uid;
    final String pkg;

    private TaskCatalog(int taskId, int uid, String pkg) {
        this.taskId = taskId;
        this.uid = uid;
        this.pkg = pkg;
    }

    boolean sameTask(TaskCatalog other) {
        return taskId == other.taskId && uid == other.uid && pkg.equals(other.pkg);
    }

    static List<TaskCatalog> parse(String records) throws IOException {
        if (!records.startsWith("READY\n") || records.length() > MAX_BYTES
                || !records.endsWith("\n") || records.contains("\nREADY\n")) {
            throw new IOException();
        }
        List<TaskCatalog> result = new ArrayList<>();
        Set<Integer> seen = new HashSet<>();
        Matcher match = RECORD.matcher(records);
        while (match.find()) {
            int id = Integer.parseInt(match.group(1));
            String owner = match.group(2);
            int uid = owner.startsWith("u0a")
                    ? 10000 + Integer.parseInt(owner.substring(3)) : Integer.parseInt(owner);
            long flags = Long.parseLong(match.group(3), 16);
            String pkg = match.group(4);
            if (!seen.add(id)) throw new IOException();
            if (uid < 1000 || uid >= 100000 || (flags & EXCLUDE_FROM_RECENTS) != 0
                    || pkg.length() > 255 || pkg.equals("dev.wired.guard")) continue;
            result.add(new TaskCatalog(id, uid, pkg));
        }
        return result;
    }

    static List<TaskCatalog> read(BooleanSupplier active) throws IOException, InterruptedException {
        if (!active.getAsBoolean() || Thread.currentThread().isInterrupted()) throw new InterruptedException();
        Process process = new ProcessBuilder("su", "-c", COMMAND).start();
        try (InputStream input = process.getInputStream()) {
            process.getOutputStream().close();
            process.getErrorStream().close();
            if (!process.waitFor(4, TimeUnit.SECONDS) || process.exitValue() != 0) throw new IOException();
            if (!active.getAsBoolean()) throw new InterruptedException();
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            byte[] block = new byte[1024];
            int count;
            while ((count = input.read(block)) != -1) {
                if (bytes.size() + count > MAX_BYTES) throw new IOException();
                bytes.write(block, 0, count);
            }
            return parse(new String(bytes.toByteArray(), StandardCharsets.US_ASCII));
        } finally {
            if (process.isAlive()) process.destroy();
        }
    }
}
