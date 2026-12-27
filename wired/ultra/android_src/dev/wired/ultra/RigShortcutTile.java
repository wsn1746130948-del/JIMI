package dev.wired.ultra;

import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.os.Build;
import android.service.quicksettings.Tile;
import android.service.quicksettings.TileService;

/** Non-toggle shortcuts. Opening the shade only reads state, never starts an activity. */
abstract class RigShortcutTile extends TileService {
    boolean available() { return true; }
    String subtitle() { return null; }
    abstract Intent destination();

    @Override public final void onStartListening() {
        super.onStartListening();
        Tile tile = getQsTile();
        if (tile == null) return;
        boolean ready = available();
        tile.setState(ready ? Tile.STATE_INACTIVE : Tile.STATE_UNAVAILABLE);
        if (Build.VERSION.SDK_INT >= 29) tile.setSubtitle(ready ? subtitle() : null);
        tile.updateTile();
    }

    @Override public final void onClick() {
        super.onClick();
        if (isLocked()) unlockAndRun(this::open);
        else open();
    }

    @SuppressWarnings("deprecation")
    private void open() {
        // A mode or package can change while the keyguard is on screen.
        if (isLocked() || !available()) return;
        Intent intent = destination().addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
            } else {
                startActivityAndCollapse(intent);
            }
        } catch (ActivityNotFoundException | SecurityException unavailable) {
            // A failed launch must not turn the next HOME gesture into a picker.
            if (this instanceof RigPowerTile) RigHomeEntry.takeEntry();
            // The optional guard app may be removed between a check and launch.
            Tile tile = getQsTile();
            if (tile != null) {
                tile.setState(Tile.STATE_UNAVAILABLE);
                tile.updateTile();
            }
        }
    }

    abstract static class Guard extends RigShortcutTile {
        abstract String page();

        @Override final boolean available() {
            return RigModes.trusted(this) &&
                    getPackageManager().resolveActivity(destination(), 0) != null;
        }

        @Override final Intent destination() {
            return new Intent(Intent.ACTION_MAIN).setClassName("dev.wired.guard", page());
        }
    }
}
