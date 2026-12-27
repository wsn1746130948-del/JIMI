package com.jimi.updatenative;

import android.content.Context;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.widget.TextView;

/** Renders the same MaterialIcons glyphs as the Flutter chat UI from the shared APK asset. */
final class SecureGroupIcons {
    private static final String FONT = "flutter_assets/fonts/MaterialIcons-Regular.otf";
    private final Typeface typeface;
    private final Paint glyphCheck = new Paint();

    SecureGroupIcons(Context context) {
        Typeface loaded;
        try {
            loaded = Typeface.createFromAsset(context.getAssets(), FONT);
        } catch (RuntimeException missingFont) {
            loaded = null;
        }
        typeface = loaded;
        glyphCheck.setTypeface(typeface);
    }

    boolean apply(TextView button, String icon, String fallbackText) {
        button.setContentDescription(fallbackText);
        int codepoint = codepoint(icon);
        if (typeface != null && codepoint != 0) {
            String glyph = new String(Character.toChars(codepoint));
            if (glyphCheck.hasGlyph(glyph)) {
                button.setTypeface(typeface);
                button.setText(glyph);
                return true;
            }
        }
        button.setText(fallbackText);
        return false;
    }

    private static int codepoint(String icon) {
        switch (icon) {
            case "back": return 0xf572; // arrow_back_rounded
            case "group": return 0xf0db; // groups_outlined
            case "add": return 0xf537; // add_rounded
            case "send": return 0xf0147; // send_rounded
            case "settings": return 0xf0164; // settings_rounded
            case "file": return 0xf12d; // insert_drive_file_outlined
            case "lock": return 0xf888; // lock_outline_rounded
            case "history": return 0xf7ef; // history_rounded
            case "join": return 0xf88a; // login_rounded
            case "key": return 0xf0343; // key_rounded
            default: return 0;
        }
    }
}
