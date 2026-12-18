"""Offline launcher checks. No phone, app inventory or account is needed."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android_src/dev/wired/ultra"
HOME = (SOURCE / "RigHomeActivity.java").read_text(encoding="utf-8")
ROUTES = (SOURCE / "RigRoutes.java").read_text(encoding="utf-8")


class LaunchMotionTests(unittest.TestCase):
    def test_only_private_launch_methods_supply_rectangles(self):
        launch = HOME.split('case "launch":', 1)[1].split('case "control":', 1)[0]
        self.assertIn("apps.launchable(id)", launch)
        self.assertIn("component != null && open(this, Intent.makeMainActivity(component), call.arguments)", launch)
        self.assertIn("launchOrigin(this, call.arguments)", launch)
        self.assertIn("origin == null ? launchJimi(this)", launch)
        self.assertIn("RigRoutes.ordinary(this, origin) || RigRoutes.restore(this, origin)", launch)
        self.assertIn("RigRoutes.Origin.apply(intent, launchOrigin(context, bounds))", HOME)
        self.assertNotIn("getSourceBounds(", HOME)
        self.assertNotIn("getSourceBounds(", ROUTES)

    def test_options_follow_existing_private_routes(self):
        self.assertIn("ordinary(context, null)", ROUTES)
        self.assertIn("restore(context, null)", ROUTES)
        self.assertIn('deliver(context, "jimi", origin)', ROUTES)
        self.assertIn("deliver(context, (String) raw, null)", ROUTES)
        self.assertIn("!returnFromPlayer(context, origin) && !restore(context, origin)", ROUTES)
        self.assertIn("context.startActivity(launch, Origin.apply(launch, origin))", ROUTES)
        self.assertIn("task.startActivity(context, launch, Origin.apply(launch, origin))", ROUTES)
        self.assertIn("Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP", ROUTES)
        self.assertIn("if (origin == null) return null;", ROUTES)
        self.assertIn("intent.setSourceBounds(origin.screen)", ROUTES)
        self.assertIn("Intent.FLAG_ACTIVITY_NO_ANIMATION", ROUTES)
        self.assertNotIn(".putExtra(", ROUTES)
        self.assertNotIn('.put("origin"', ROUTES)

    def test_android_coordinates_and_reduced_motion(self):
        method = HOME.split("private static RigRoutes.Origin launchOrigin(", 1)[1].split(
            "private static boolean open(", 1)[0]
        self.assertIn("ValueAnimator.areAnimatorsEnabled()", method)
        self.assertIn("view.getLocationOnScreen(location)", method)
        self.assertLess(method.index("makeScaleUpAnimation(view, rect.left, rect.top,"),
                        method.index("rect.offset(location[0], location[1])"))
        self.assertIn("return new RigRoutes.Origin(rect, options)", method)

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_real_geometry_clips_partial_icons_and_rejects_invalid_coordinates(self):
        methods = HOME[HOME.index("private static double pixels("):
                       HOME.index("private static RigRoutes.Origin launchOrigin(")]
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            path = Path(tmp) / "Check.java"
            path.write_text(HARNESS.replace("// METHODS", methods), encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                           cwd=tmp, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "Check"], cwd=tmp, check=True, timeout=10)


HARNESS = """
import java.util.Map;
class Check {
    static final class Rect {
        final int l, t, r, b;
        Rect(int l, int t, int r, int b) { this.l=l; this.t=t; this.r=r; this.b=b; }
        boolean isEmpty() { return l >= r || t >= b; }
    }
    // METHODS
    static Rect icon(Object x, Object y, Object w, Object h) {
        return iconRect(Map.of("x", x, "y", y, "w", w, "h", h), 2.5f, 1080, 2160);
    }
    public static void main(String[] args) {
        Rect a = icon(12, 40, 52, 52);
        assert a.l == 30 && a.t == 100 && a.r == 160 && a.b == 230;
        Rect b = icon(-8, 840, 52, 52);
        assert b.l == 0 && b.t == 2100 && b.r == 110 && b.b == 2160;
        assert icon(432, 500, 52, 52) == null;
        assert icon(-60, 44, 52, 52) == null;
        assert icon(0, 0, 1, 1) == null;
        assert icon(0, 0, 52, -1) == null;
        assert icon(0, 0, Double.MAX_VALUE, 52) == null;
        assert icon(Float.NaN, 0, 52, 52) == null;
        assert icon(0, Double.POSITIVE_INFINITY, 52, 52) == null;
        assert icon(0, 0, 52, "52") == null;
        assert iconRect(Map.of(), 2.5f, 1080, 2160) == null;
    }
}
"""
