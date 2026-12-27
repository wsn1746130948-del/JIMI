"""Offline checks for the Android 13 FRRO CLI. No adb, root or APK required."""
from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch

try:
    from . import system_style as style
except ImportError:
    import system_style as style


class Device(style.Device):
    """Use the real parser against Android 13 list, dump and lookup formats."""
    def __init__(self):
        self.state = {"com.android.systemui:accent": True, "com.android.systemui:neutral": True}
        self.writes = []
        self.collision = self.fail = self.interrupt = self.blocked = None
        self.user = "0"
        self.model = "chiron"

    def run(self, *args, root=False):
        if args == ("am", "get-current-user"):
            return self.user
        if args == ("getprop", "ro.product.device"):
            return self.model
        if args == ("getprop", "ro.build.version.sdk"):
            return "33"
        assert args[:2] == ("cmd", "overlay")
        op = args[2]
        assert root == (op in {"fabricate", "enable", "disable"})
        if args[-1] == "android:string/config_recentsComponentName":
            return "com.android.launcher3/com.android.quickstep.RecentsActivity"
        if op == "list":
            return "\n".join(("[x] " if v else "[ ] ") + k for k, v in self.state.items())
        item = next(r for r in style.RESOURCES
                    if args[-1] in {r.key, r.target + ":" + r.resource}
                    or (op == "fabricate" and args[2:] == r.fabricate()))
        if root:
            self.writes.append((op, item.key))
        if op == "fabricate":
            assert item.key not in self.state
            self.state[item.key] = False
        elif op in {"enable", "disable"}:
            assert args[3:5] == ("--user", "0")
            assert item.key in self.state
            self.state[item.key] = op == "enable"
            if op == "enable" and item.key == self.interrupt:
                raise KeyboardInterrupt
        elif op == "lookup":
            if item.key == self.fail:
                raise style.StyleError("Missing resource")
            if self.state.get(item.key) and item.key != self.blocked:
                return (f"  Overlaid inline: /data/resource-cache/com.android.shell-{item.name}-de6H.frro\n"
                        "Best matching is from default configuration of FRRO created by com.android.shell\n"
                        + item.rendered)
            return "-1.0dip" if item.dimen else "@17170463 -> #fff1f0f4"
        elif op == "dump":
            active = self.state[item.key]
            kind = "dimension" if item.dimen else "color"
            data = 101 if item.key == self.collision else item.data
            return f"""{item.key}:0 {{
  mPackageName...........: com.android.shell
  mOverlayName...........: {item.name}
  mUserId................: 0
  mTargetPackageName.....: {item.target}
  mTargetOverlayableName.:
  mState.................: STATE_{'ENABLED' if active else 'DISABLED'}
  mIsFabricated..........: true
}}
Mapping:
    0x7f07042b -> {kind} 0x{data:08x} ({item.resource})
"""
        else:
            raise AssertionError(args)
        return ""


class SystemStyleTest(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.first, self.second, self.third = style.RESOURCES[:3]
        stdout = redirect_stdout(StringIO())
        stdout.__enter__()
        self.addCleanup(stdout.__exit__, None, None, None)

    def test_resource_encoding_and_read_only_inspection(self):
        self.assertEqual(self.first.fabricate()[-2:], ("0x05", "0x00001c01"))
        self.assertEqual(len(style.RESOURCES), len({r.key for r in style.RESOURCES}))
        self.assertEqual(len(style.RESOURCES), len({(r.target, r.resource) for r in style.RESOURCES}))
        for item in style.RESOURCES:
            self.assertTrue(item.resource.startswith(("color/", "dimen/")))
        style.execute(self.device, "inspect", style.TARGETS)
        with self.assertRaises(style.StyleError):
            style.execute(self.device, "verify", ["recents"])
        self.assertEqual(self.device.writes, [])

    def test_round_trip_with_existing_disabled_record(self):
        self.device.state[self.first.key] = False
        style.execute(self.device, "apply", style.TARGETS)
        self.assertNotIn(("fabricate", self.first.key), self.device.writes)
        self.device.writes.clear()
        style.execute(self.device, "verify", style.TARGETS)
        style.execute(self.device, "apply", style.TARGETS)
        self.assertEqual(self.device.writes, [])
        style.execute(self.device, "restore", style.TARGETS)
        self.assertEqual({key for key, on in self.device.state.items() if on},
                         {"com.android.systemui:accent", "com.android.systemui:neutral"})
        self.device.writes.clear()
        style.execute(self.device, "restore", style.TARGETS)
        self.assertEqual(self.device.writes, [])

    def test_scoped_apply_never_mutates_the_framework_palette(self):
        style.execute(self.device, "apply", ["systemui", "settings", "recents"])
        for item in style.RESOURCES:
            self.assertEqual(bool(self.device.state.get(item.key)), item.scope != "palette")

    def test_missing_resource_and_identifier_collision_are_not_replaced(self):
        self.device.fail = self.third.key
        with self.assertRaises(style.StyleError):
            style.execute(self.device, "apply", ["recents"])
        self.device.fail = None
        self.device.state[self.second.key] = True
        self.device.collision = self.second.key
        for action in ("apply", "restore"):
            with self.assertRaises(style.StyleError):
                style.execute(self.device, action, ["recents"])
        self.assertEqual(self.device.writes, [])

    @patch.object(style.time, "sleep")
    def test_rollback_preserves_previously_active_resources(self, _):
        self.device.state[self.first.key] = True
        self.device.blocked = self.third.key
        with self.assertRaises(style.StyleError):
            style.execute(self.device, "apply", ["recents"])
        self.assertTrue(self.device.state[self.first.key])
        self.assertFalse(self.device.state[self.second.key])
        self.assertFalse(self.device.state[self.third.key])

    def test_interrupt_during_enable_and_foreign_device(self):
        self.device.interrupt = self.second.key
        with self.assertRaises(KeyboardInterrupt):
            style.execute(self.device, "apply", ["recents"])
        self.assertFalse(self.device.state[self.first.key])
        self.assertFalse(self.device.state[self.second.key])
        self.device.writes.clear()
        self.device.model = "other"
        with self.assertRaises(style.StyleError):
            style.execute(self.device, "apply", ["recents"])
        self.assertEqual(self.device.writes, [])


if __name__ == "__main__":
    unittest.main()
