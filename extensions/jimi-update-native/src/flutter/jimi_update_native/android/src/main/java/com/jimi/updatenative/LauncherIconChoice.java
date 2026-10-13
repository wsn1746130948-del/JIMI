package com.jimi.updatenative;

import java.util.HashMap;
import java.util.Map;

/** Launcher selection policy, independent of Android so failure paths can be tested. */
final class LauncherIconChoice {
    static final String CLASSIC = "classic";
    static final String CAT = "cat";

    interface Backend {
        boolean isEnabled(String icon);
        void setEnabled(String icon, boolean enabled);

        default void selectExclusive(String icon) {
            boolean classic = isEnabled(CLASSIC);
            boolean cat = isEnabled(CAT);
            try {
                // Older Android versions cannot apply both changes atomically.
                // Always add the new entry before removing the old launcher.
                setEnabled(icon, true);
                setEnabled(CLASSIC.equals(icon) ? CAT : CLASSIC, false);
            } catch (RuntimeException error) {
                try {
                    // Restore visible entries first, so recovery cannot hide both.
                    if (classic) setEnabled(CLASSIC, true);
                    if (cat) setEnabled(CAT, true);
                    if (!classic) setEnabled(CLASSIC, false);
                    if (!cat) setEnabled(CAT, false);
                } catch (RuntimeException recoveryError) {
                    error.addSuppressed(recoveryError);
                }
                throw error;
            }
        }
    }

    static boolean valid(String icon) {
        return CLASSIC.equals(icon) || CAT.equals(icon);
    }

    static Map<String, Object> state(Backend backend) {
        boolean classic = backend.isEnabled(CLASSIC);
        boolean cat = backend.isEnabled(CAT);
        Map<String, Object> value = new HashMap<>();
        value.put("available", true);
        value.put("icon", cat && !classic ? CAT : CLASSIC);
        value.put("consistent", classic != cat);
        return value;
    }

    static Map<String, Object> select(Backend backend, String icon) {
        if (!valid(icon)) throw new IllegalArgumentException("invalid_icon");
        String other = CLASSIC.equals(icon) ? CAT : CLASSIC;
        boolean changed = !backend.isEnabled(icon) || backend.isEnabled(other);
        if (changed) backend.selectExclusive(icon);
        if (!backend.isEnabled(icon) || backend.isEnabled(other)) {
            throw new IllegalStateException("launcher_icon_not_applied");
        }
        Map<String, Object> value = state(backend);
        value.put("changed", changed);
        value.put("launcher_refresh_pending", changed);
        return value;
    }
}
