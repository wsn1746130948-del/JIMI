"""Reversible Android 13 resource overlays for the JimiRig MIX 2.

    python tools/system_style.py inspect
    python tools/system_style.py apply --scope recents
    python tools/system_style.py verify --scope recents
    python tools/system_style.py restore

The default apply/verify profile targets three packages. Explicit --scope
palette (or --scope all) also changes framework dynamic colors, which other
apps may use. Android 13 retains disabled FRRO entries after restore. This
tool never replaces a package, changes night mode or disables another theme.
"""
import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time


TARGETS = {
    "recents": "com.android.launcher3",
    "settings": "com.android.settings",
    "systemui": "com.android.systemui",
    "palette": "android",
}
OWNER = "com.android.shell"
PREFIX = "JimiRigV1"


@dataclass(frozen=True)
class Resource:
    scope: str
    label: str
    resource: str
    value: int

    @property
    def target(self):
        return TARGETS[self.scope]

    @property
    def name(self):
        return PREFIX + self.label

    @property
    def key(self):
        return OWNER + ":" + self.name

    @property
    def dimen(self):
        return self.resource.startswith("dimen/")

    @property
    def data(self):
        # Android complex value, integer mantissa at bit 8, DIP unit 1.
        return self.value << 8 | 1 if self.dimen else self.value

    @property
    def rendered(self):
        return f"{self.value}.0dip" if self.dimen else f"#{self.value:08x}"

    def fabricate(self):
        return ("fabricate", "--target", self.target, "--name", self.name,
                self.target + ":" + self.resource, "0x05" if self.dimen else "0x1c",
                f"0x{self.data:08x}")


# Verified names from TrebuchetQuickStep, Settings, SystemUI and framework-res
# on chiron LineageOS 20. Keep text, secure task images and privacy indicators
# under Android control. Both Quickstep radius paths are used on Android 13.
RESOURCES = (
    Resource("recents", "TaskRadius", "dimen/task_corner_radius_override", 28),
    Resource("recents", "TaskRadiusSmall", "dimen/task_corner_radius_small", 24),
    Resource("recents", "TaskSpacing", "dimen/overview_page_spacing", 20),
    Resource("recents", "TaskLight", "color/overview_scrim", 0xFFDCEAF9),
    Resource("recents", "TaskDark", "color/overview_scrim_dark", 0xFF1E3048),
    Resource("settings", "PageLight", "color/settingslib_background_device_default_light", 0xFFF0F6FF),
    Resource("settings", "PageDark", "color/settingslib_background_device_default_dark", 0xFF101B2C),
    Resource("settings", "TopLight", "color/settingslib_primary_device_default_settings_light", 0xFFF0F6FF),
    Resource("settings", "TopDark", "color/settingslib_primary_dark_device_default_settings", 0xFF101B2C),
    Resource("settings", "AccentLight", "color/settingslib_accent_device_default_light", 0xFF19578C),
    Resource("settings", "AccentDark", "color/settingslib_accent_device_default_dark", 0xFFBBD9FF),
    Resource("systemui", "IconInk", "color/dark_mode_icon_color_single_tone", 0xDA101B2C),
    Resource("systemui", "IconPearl", "color/light_mode_icon_color_single_tone", 0xFFF1F7FF),
    Resource("systemui", "Bar", "color/system_bar_background_opaque", 0xFF101B2C),
    Resource("systemui", "NoticeRadius", "dimen/notification_corner_radius", 24),
    Resource("systemui", "ShadeRadius", "dimen/notification_scrim_corner_radius", 30),
    Resource("systemui", "TileRadius", "dimen/qs_corner_radius", 24),
    Resource("systemui", "NoticeRipple", "color/notification_ripple_tinted_color", 0x38A1FFF1),
    Resource("palette", "Canvas", "color/system_neutral1_900", 0xFF101B2C),
    Resource("palette", "Panel", "color/system_neutral1_800", 0xFF1E3048),
    Resource("palette", "Mist", "color/system_neutral1_50", 0xFFF0F6FF),
    Resource("palette", "Glass", "color/system_neutral1_100", 0xFFDCEAF9),
    Resource("palette", "Ice", "color/system_accent1_100", 0xFFBBD9FF),
    Resource("palette", "Ink", "color/system_accent1_600", 0xFF19578C),
    Resource("palette", "Mint", "color/system_accent2_100", 0xFFA1FFF1),
)


class StyleError(RuntimeError):
    pass


class Device:
    def __init__(self, serial=None):
        adb = shutil.which("adb")
        if not adb:
            sdk = Path(os.environ.get("ANDROID_HOME", Path.home() / "AppData/Local/Android/Sdk"))
            adb = str(sdk / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb"))
        self.adb = [adb] + (["-s", serial] if serial else [])

    def run(self, *argv, root=False):
        command = shlex.join(argv)
        if root:
            command = "su -c " + shlex.quote(command)
        result = subprocess.run([*self.adb, "shell", command], capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=35)
        output = result.stdout.strip()
        if result.returncode or re.search(r"(?im)^(error:|exception|securityexception)", output):
            detail = (result.stderr.strip() or output or "ADB failure").splitlines()[0]
            raise StyleError(f"{argv[0]} {argv[1]} failed: {detail[:160]}")
        return output

    def overlay(self, *args, root=False):
        return self.run("cmd", "overlay", *args, root=root)

    def check(self, scopes, restoring):
        if self.run("am", "get-current-user") != "0":
            raise StyleError("The active Android user must be 0")
        if restoring:
            return
        if (self.run("getprop", "ro.product.device") != "chiron"
                or self.run("getprop", "ro.build.version.sdk") != "33"):
            raise StyleError("This profile is for MIX 2 chiron on Android 13")
        if "recents" in scopes:
            current = self.overlay("lookup", "--user", "0", "android",
                                   "android:string/config_recentsComponentName")
            if current != "com.android.launcher3/com.android.quickstep.RecentsActivity":
                raise StyleError("Unexpected recents component")

    def inventory(self):
        raw = self.overlay("list", "--user", "0")
        return set(re.findall(r"(?m)^(?:\[[x ]\]|---) (com\.android\.shell:JimiRigV1\w+)\s*$", raw))

    def enabled(self, item):
        # Require the exact owner, target, resource, type and encoded value
        # before touching an existing ID. Never overwrite a same-name record.
        raw = self.overlay("dump", "--user", "0", item.key)
        fields = dict(re.findall(r"(?m)^[ \t]*(m\w+)\.+:[ \t]*(\S+)", raw))
        expected = {"mPackageName": OWNER, "mOverlayName": item.name, "mUserId": "0",
                    "mTargetPackageName": item.target, "mIsFabricated": "true"}
        mappings = re.findall(r"(?m)^\s*0x\w+ -> (\w+) (0x[0-9a-fA-F]+) \(([^)]+)\)", raw)
        kind = "dimension" if item.dimen else "color"
        if (any(fields.get(k) != v for k, v in expected.items()) or len(mappings) != 1
                or len(re.findall(r"(?m)^\s*0x\w+ -> ", raw)) != 1
                or mappings[0][0] != kind or int(mappings[0][1], 16) != item.data
                or mappings[0][2] != item.resource):
            raise StyleError("Unrecognized overlay or idmap: " + item.key)
        if fields.get("mState") not in ("STATE_ENABLED", "STATE_DISABLED"):
            raise StyleError("Unsupported overlay state: " + item.key)
        return fields["mState"] == "STATE_ENABLED"

    def lookup(self, item):
        raw = self.overlay("lookup", "--user", "0", "--verbose", item.target,
                           item.target + ":" + item.resource)
        if not raw:
            raise StyleError("Resource not found: " + item.resource)
        value = raw.splitlines()[-1].rsplit(" -> ", 1)[-1].lower()
        own = "Overlaid inline: /data/resource-cache/" + OWNER + "-" + item.name + "-" in raw
        return value, own

    def toggle(self, item, enable):
        self.overlay("enable" if enable else "disable", "--user", "0", item.key, root=True)


def verify(device, item, enabled):
    for _ in range(4):
        value, own = device.lookup(item)
        if own == enabled and (not enabled or value == item.rendered):
            return value
        time.sleep(0.12)
    raise StyleError(f"{item.key} lookup mismatch: {value}, active={own}")


def restore(device, items):
    errors = []
    for item in reversed(items):
        try:
            if device.enabled(item):
                device.toggle(item, False)
                if device.enabled(item):
                    raise StyleError("Still enabled: " + item.key)
            print("restored", item.key, verify(device, item, False))
        except (StyleError, OSError, subprocess.SubprocessError) as error:
            errors.append(str(error))
    if errors:
        raise StyleError("Restore incomplete: " + " | ".join(errors))


def execute(device, action, scopes):
    if action not in ("inspect", "apply", "verify", "restore") or not scopes or set(scopes) - TARGETS.keys():
        raise StyleError("Unknown action or scope")
    device.check(scopes, action == "restore")
    selected = [item for item in RESOURCES if item.scope in scopes]
    existing = device.inventory()
    if action == "restore":
        return restore(device, [item for item in selected if item.key in existing])
    # Validate every target before the first change. A missing resource on a
    # different ROM is a refusal, not permission to substitute a related one.
    pending = []
    for item in selected:
        active = item.key in existing and device.enabled(item)
        if action == "inspect":
            value, own = device.lookup(item)
            print(item.scope, item.resource, value, "->", item.rendered,
                  "active" if active and own else "inactive")
        elif active:
            print("verified", item.key, verify(device, item, True))
        elif action == "verify":
            raise StyleError("Inactive: " + item.key)
        else:
            device.lookup(item)
            pending.append(item)
    changed = []
    try:
        for item in pending:
            if item.key not in existing:
                device.overlay(*item.fabricate(), root=True)
            if device.enabled(item):
                raise StyleError("Unexpected concurrent activation: " + item.key)
            changed.append(item)
            device.toggle(item, True)
            if not device.enabled(item):
                raise StyleError("Activation failed: " + item.key)
            print("applied", item.key, verify(device, item, True), flush=True)
    except (Exception, KeyboardInterrupt):
        restore(device, changed)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("inspect", "apply", "verify", "restore"))
    parser.add_argument("--scope", choices=(*TARGETS, "all"), action="append")
    parser.add_argument("--serial", help="ADB serial if more than one device is connected")
    args = parser.parse_args()
    scopes = args.scope or (["all"] if args.action == "restore" else ["recents", "settings", "systemui"])
    if "all" in scopes:
        scopes = list(TARGETS)
    try:
        execute(Device(args.serial), args.action, scopes)
    except (StyleError, OSError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
