"""Drive the real PCM endpoint detector without a microphone or Android runtime."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class RigSpeechGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        source = root / "android_src/dev/wired/ultra/RigSpeechGate.java"
        scratch = root / "build"
        scratch.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=scratch)
        cls.addClassCleanup(folder.cleanup)
        cls.cwd = Path(folder.name)
        harness = cls.cwd / "Check.java"
        harness.write_text(HARNESS, encoding="utf-8")
        subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "-d", ".",
                        str(source), harness.name], cwd=cls.cwd, check=True, timeout=30)

    def run_case(self, name):
        subprocess.run(["java", "-ea", "-cp", ".", "dev.wired.ultra.Check", name],
                       cwd=self.cwd, check=True, timeout=10)

    def test_no_speech_and_clicks(self):
        self.run_case("quiet")

    def test_steady_noise_and_speech(self):
        self.run_case("noise")

    def test_immediate_speech_and_split_samples(self):
        self.run_case("immediate")

    def test_pause_resume_and_endpoint(self):
        self.run_case("pause")

    def test_continuous_speech_has_no_early_endpoint(self):
        self.run_case("continuous")

    def test_late_start_is_not_cut_off(self):
        self.run_case("late")

    def test_low_gain_and_interrupted_soft_voice(self):
        self.run_case("soft")

    def test_voice_after_changing_background(self):
        self.run_case("changing")

    def test_steady_hum_with_hiss_and_isolated_pop(self):
        self.run_case("hum")

    def test_muted_near_zero_and_peak_when_split(self):
        self.run_case("muted")


HARNESS = r"""
package dev.wired.ultra;

class Check {
    private static final java.util.Random random = new java.util.Random(42);
    private static final RigSpeechGate gate = new RigSpeechGate();

    // Nonzero offset and deliberately odd chunks across PCM sample boundaries.
    static boolean feed(int ms, int amplitude, int hz, int noise) {
        int end = 7 + ms * 32;
        byte[] pcm = new byte[end + 7];
        for (int i = 7; i < end; i += 2) {
            double phase = Math.PI * hz * (i - 7) / 16000;
            int x = (int) (amplitude * Math.sin(phase))
                  + random.nextInt(2 * noise + 1) - noise;
            pcm[i] = (byte) x;
            pcm[i + 1] = (byte) (x >> 8);
        }
        for (int i = 7; i < end;) {
            int count = Math.min(end - i, random.nextInt(1519) + 1);
            if (gate.accept(pcm, i, count)) return true;
            i += count;
        }
        return false;
    }

    static boolean silence(int ms) { return feed(ms, 0, 0, 0); }
    static boolean speak(int ms) { return feed(ms, 1800, 225, 75); }

    public static void main(String[] args) {
        switch (args[0]) {
            case "soft":
                // No calibration period. Two soft syllables separated by
                // 60 ms qualify even though neither is 120 ms long.
                assert !feed(80, 38, 200, 5);
                assert !silence(60);
                assert !gate.heardSpeech();
                assert !feed(80, 42, 250, 5);
                assert gate.heardSpeech();
                assert gate.speechFrames() == 8 && gate.hasSignal();
                assert !silence(760);
                assert !feed(120, 22, 180, 3);
                assert gate.speechFrames() == 14;
                assert !silence(899);
                assert silence(1);
                break;
            case "changing":
                assert !feed(850, 0, 0, 510);
                assert !feed(190, 0, 0, 55);
                assert gate.hasSignal() && !gate.heardSpeech();
                // A steady background and voice of comparable energy.
                assert !feed(400, 58, 225, 55);
                assert gate.heardSpeech();
                assert !feed(880, 0, 0, 55);
                assert feed(20, 0, 0, 55);
                break;
            case "hum":
                assert !feed(2000, 240, 60, 92);
                assert !feed(40, 24000, 400, 0);
                assert !feed(2440, 90, 50, 45);
                assert gate.hasSignal() && !gate.heardSpeech();
                assert feed(20, 90, 50, 45);
                assert !gate.heardSpeech();
                break;
            case "muted":
                assert !silence(200);
                assert !gate.hasSignal() && gate.peak() == 0;
                assert !feed(1000, 0, 0, 2);
                assert !gate.hasSignal() && gate.peak() == 2;
                byte[] clip = {0, (byte) 128};
                assert !gate.accept(clip, 0, 1);
                assert gate.peak() == 2;
                assert !gate.accept(clip, 1, 1);
                assert gate.peak() == 32768;
                assert silence(3300);
                assert gate.speechFrames() == 0;
                assert !gate.hasSignal() && !gate.heardSpeech();
                break;
            case "quiet":
                assert !silence(300);
                assert !feed(60, 30000, 800, 0);
                assert !silence(4139);
                assert !gate.heardSpeech();
                assert silence(1);
                assert speak(500);
                assert !gate.heardSpeech();
                break;
            case "noise":
                assert !feed(1300, 600, 50, 85);
                assert !feed(1500, 0, 0, 530);
                assert !gate.heardSpeech();
                assert !feed(600, 1800, 170, 530);
                assert gate.heardSpeech();
                assert !feed(880, 0, 0, 530);
                assert feed(20, 0, 0, 530);
                break;
            case "immediate":
                assert !speak(119);
                assert !gate.heardSpeech();
                assert !speak(181);
                assert gate.heardSpeech();
                assert !silence(899);
                assert silence(1);
                break;
            case "pause":
                assert !silence(2400);
                assert !speak(400);
                assert !silence(670);
                assert !speak(550);
                assert !silence(400);
                assert !feed(40, 9000, 400, 0);
                assert !silence(459);
                assert silence(1);
                assert gate.heardSpeech();
                break;
            case "continuous":
                assert !speak(10000);
                assert gate.heardSpeech();
                break;
            case "late":
                assert !silence(4460);
                assert !speak(400);
                assert gate.heardSpeech();
                assert silence(900);
                break;
            default: throw new AssertionError(args[0]);
        }
    }
}
"""
