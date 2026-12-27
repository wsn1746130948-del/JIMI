"""Offline guard navigation, privilege lifetime and appearance checks."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / 'privacy'
JAVA = GUARD / 'src/dev/wired/guard'
PAGE = (JAVA / 'GuardPage.java').read_text(encoding='utf-8')
RECENT = (JAVA / 'RecentActivity.java').read_text(encoding='utf-8')


class GuardPages(unittest.TestCase):
    def test_same_surface_on_start_and_after_focus(self):
        settings = (ROOT / 'lib/os_settings.dart').read_text(encoding='utf-8')
        for folder, light in [('values', True), ('values-night', False)]:
            theme = ET.parse(GUARD / 'res' / folder / 'theme.xml')
            bg = theme.find("color[@name='guardSurface']").text
            color = '0xff' + bg[1:].lower()
            self.assertIn(color, PAGE)
            self.assertIn(color, settings)
            self.assertEqual(theme.find("bool[@name='guardLightBars']").text, str(light).lower())
        for name in ['GuardActivity', 'DesktopActivity', 'RecentActivity']:
            code = (JAVA / (name + '.java')).read_text(encoding='utf-8')
            self.assertIn('extends GuardPage', code)
            self.assertIn('edgeToEdge(root)', code)
            self.assertIn('heading(root,', code)
            self.assertIn('FLAG_SECURE', code)
            self.assertIn('setHideOverlayWindows(true)', code)
            self.assertNotIn('RADIAL_GRADIENT', code)
        self.assertIn('setNavigationBarContrastEnforced(false)', PAGE)
        self.assertIn('window.getDecorView().getWindowInsetsController()', PAGE)
        self.assertNotIn('window.getInsetsController()', PAGE)
        self.assertIn('new LinearLayout.LayoutParams(0, compact ? WRAP_CONTENT : 0, 1)', PAGE)
        self.assertIn('setNavigationBarDividerColor(Color.TRANSPARENT)', PAGE)
        self.assertIn('if (focus) applyBars(getWindow())', PAGE)
        self.assertIn('bars.hide(WindowInsets.Type.navigationBars())', PAGE)
        self.assertNotIn('bars.hide(WindowInsets.Type.systemBars())', PAGE)
        self.assertIn('getInsetsIgnoringVisibility', PAGE)
        self.assertNotIn('ProcessBuilder', PAGE)

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK unavailable')
    def test_interrupted_permission_dialog_does_not_request_privileges_again(self):
        # Run the real foreground decision with a synthetic activity and no system APIs.
        source = RECENT[RECENT.index('    private void resumePanel()'):RECENT.index('    private void load(')]
        self.assertIn('readOnFocus = state == null;', RECENT)
        self.assertIn('if (hasFocus) {\n            resumePanel();', RECENT)
        self.assertIn('if (busy) return;\n        clear();\n        readOnFocus = true;', RECENT)
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as work:
            path = Path(work) / 'Check.java'
            path.write_text(CHECK.replace('// ACTUAL_GATE', source), encoding='utf-8')
            subprocess.run(['javac', '-encoding', 'UTF-8', '--release', '8', 'Check.java'],
                           cwd=work, check=True, timeout=30)
            subprocess.run(['java', '-ea', '-cp', '.', 'Check'], cwd=work, check=True, timeout=15)


CHECK = """
class Check {
    boolean resumed, focused, busy, locked, retry, readOnFocus = true;
    int generation, reads;
    Check grid = this, status = this;
    int getChildCount() { return 0; }
    String getText() { return ""; }
    boolean isFinishing() { return false; }
    boolean isDestroyed() { return false; }
    boolean active(int id) { return !locked; }
    void load(Object task) { reads++; busy=true; }
    void notice(String label, boolean canRetry) { retry = canRetry; }
    // ACTUAL_GATE
    public static void main(String[] args) {
        Check p = new Check();
        p.resumed = true;
        p.resumePanel();
        assert p.reads == 0;
        p.focused = true;
        p.resumePanel();
        p.resumePanel();
        assert p.reads == 1 && p.busy;
        p.focused = false;
        p.busy = false;
        p.resumePanel();
        p.focused = true;
        p.resumePanel();
        p.resumePanel();
        assert p.reads == 1 && p.retry;
        p.readOnFocus = true;
        p.locked = true;
        p.resumePanel();
        p.locked = false;
        p.resumePanel();
        assert p.reads == 1;
        p.readOnFocus = true;
        p.resumePanel();
        assert p.reads == 2;
    }
}
"""


if __name__ == '__main__':
    unittest.main()
