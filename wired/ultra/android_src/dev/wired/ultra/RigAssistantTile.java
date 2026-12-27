package dev.wired.ultra;

import android.content.Intent;

public final class RigAssistantTile extends RigShortcutTile {
    @Override boolean available() {
        return !"ultra".equals(RigModes.current(this));
    }

    @Override Intent destination() {
        // No power-button invocation extras. The user taps the mic to begin.
        return new Intent(this, RigAssistActivity.class).setAction(Intent.ACTION_ASSIST);
    }
}
