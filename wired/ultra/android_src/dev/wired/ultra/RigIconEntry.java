package dev.wired.ultra;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/** Alias-only, windowless entry. No external data, extras or route values pass through. */
public final class RigIconEntry extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        try {
            Intent request = getIntent();
            boolean icon = request != null && Intent.ACTION_MAIN.equals(request.getAction())
                    && request.getData() == null && !request.hasCategory(Intent.CATEGORY_HOME)
                    && (request.hasCategory(Intent.CATEGORY_LAUNCHER)
                        || request.hasCategory(Intent.CATEGORY_LEANBACK_LAUNCHER));
            // Recreating an entry from history is not a new shortcut or icon tap.
            if (icon && state == null && (request.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) == 0) {
                if (RigRoutes.ordinary(this)) return;
            }
            RigRoutes.restore(this);
        } finally {
            finish();
        }
    }
}
