// 测试阅读说明：本文件覆盖“Launcher Icon Choice”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.updatenative;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** No Android installation: exercise transitions, restart persistence and recovery. */
public final class LauncherIconChoiceTest {
    private static int checks;
    private static void check(boolean value) {
        if (!value) throw new AssertionError("failed launcher check " + checks);
        checks++;
    }

    private static final class FakeBackend implements LauncherIconChoice.Backend {
        boolean classic = true;
        boolean cat;
        boolean failDisableClassic;
        final List<String> writes = new ArrayList<>();

        @Override public boolean isEnabled(String icon) {
            return LauncherIconChoice.CLASSIC.equals(icon) ? classic : cat;
        }
        @Override public void setEnabled(String icon, boolean enabled) {
            writes.add(icon + "=" + enabled);
            if (failDisableClassic && "classic".equals(icon) && !enabled) {
                failDisableClassic = false;
                throw new IllegalStateException("synthetic_pm_failure");
            }
            if ("classic".equals(icon)) classic = enabled;
            else cat = enabled;
            if (!classic && !cat) throw new AssertionError("lost all launcher entries");
        }
    }

    public static void main(String[] args) {
        FakeBackend backend = new FakeBackend();
        check("classic".equals(LauncherIconChoice.state(backend).get("icon")));
        check(Boolean.FALSE.equals(LauncherIconChoice.select(backend, "classic").get("changed")));
        check(backend.writes.isEmpty());

        Map<String, Object> selected = LauncherIconChoice.select(backend, "cat");
        check(Boolean.TRUE.equals(selected.get("changed")));
        check(Boolean.TRUE.equals(selected.get("launcher_refresh_pending")));
        check(backend.writes.equals(List.of("cat=true", "classic=false")));
        check("cat".equals(LauncherIconChoice.state(backend).get("icon")));
        check(Boolean.TRUE.equals(LauncherIconChoice.state(backend).get("consistent")));

        backend.writes.clear();
        LauncherIconChoice.select(backend, "classic");
        check(backend.writes.equals(List.of("classic=true", "cat=false")));
        backend.writes.clear();
        backend.failDisableClassic = true;
        try {
            LauncherIconChoice.select(backend, "cat");
            throw new AssertionError("did not surface failed selection");
        } catch (IllegalStateException expected) {
            check("synthetic_pm_failure".equals(expected.getMessage()));
        }
        check(backend.classic && !backend.cat);
        check(backend.writes.equals(List.of("cat=true", "classic=false", "classic=true", "cat=false")));

        backend.cat = true; // Interrupted older Android selection: repair duplicate.
        backend.writes.clear();
        check(Boolean.FALSE.equals(LauncherIconChoice.state(backend).get("consistent")));
        check(Boolean.TRUE.equals(LauncherIconChoice.select(backend, "cat").get("changed")));
        check(!backend.classic && backend.cat);
        backend.writes.clear();
        try {
            LauncherIconChoice.select(backend, "unknown");
            throw new AssertionError("accepted unknown icon");
        } catch (IllegalArgumentException expected) { checks++; }
        check(backend.writes.isEmpty());
        System.out.println("Launcher icon policy: " + checks + " checks passed");
    }
}
