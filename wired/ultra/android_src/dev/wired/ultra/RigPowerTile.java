package dev.wired.ultra;

import android.content.Intent;

public final class RigPowerTile extends RigShortcutTile {
    @Override String subtitle() {
        switch (RigModes.current(this)) {
            case "ultra": return "超级省电";
            case "save": return "省电";
            case "performance": return "性能";
            case "boost": return "Boost";
            default: return "普通";
        }
    }

    @Override Intent destination() {
        return RigHomeEntry.powerIntent(this);
    }
}
