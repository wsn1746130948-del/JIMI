package com.jimi.updatenative;

import android.app.Activity;
import android.graphics.Color;
import java.util.Collections;
import java.util.Map;
import java.util.regex.Pattern;

/** A presentation snapshot for one protected window. No account or conversation data. */
final class SecureGroupAppearance {
    private static final Pattern COLOR = Pattern.compile("#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?");
    static final SecureGroupAppearance DEFAULT = new SecureGroupAppearance(Collections.emptyMap());

    final boolean dark;
    final int bg, card, input, text, subtext, border, accent, onAccent, pressed, active;

    private SecureGroupAppearance(Map<?, ?> colors) {
        // The fallback follows the built-in Classic palette and its default blue accent.
        dark = Boolean.TRUE.equals(colors.get("dark"));
        bg = color(colors, "bg", dark ? 0xff0e1116 : 0xfff1f4f8);
        card = color(colors, "card", dark ? 0xff181c23 : 0xfffcfdfe);
        input = color(colors, "input", dark ? 0xff20252e : 0xfff7f9fc);
        text = color(colors, "text", dark ? 0xfff5f7fa : 0xff111827);
        subtext = color(colors, "subtext", dark ? 0xffaab2c0 : 0xff667085);
        border = color(colors, "border", dark ? 0xff2a303a : 0xffc5d0df);
        accent = color(colors, "accent", 0xff2563eb);
        onAccent = color(colors, "on_accent", Color.WHITE);
        pressed = color(colors, "pressed", dark ? 0xff242a34 : 0xffedf1f7);
        active = color(colors, "active", dark ? 0xff152b54 : 0xffe7eefd);
    }

    static SecureGroupAppearance from(Object value) {
        return value instanceof Map ? new SecureGroupAppearance((Map<?, ?>) value) : DEFAULT;
    }

    static SecureGroupAppearance forWindow(Activity host) {
        return host instanceof SecureGroupActivity ? ((SecureGroupActivity) host).appearance() : DEFAULT;
    }

    private static int color(Map<?, ?> colors, String key, int fallback) {
        Object value = colors.get(key);
        return value instanceof String && COLOR.matcher((String) value).matches()
                ? Color.parseColor((String) value) : fallback;
    }
}
