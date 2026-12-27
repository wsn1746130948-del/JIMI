"""Exercise the packaged MIX 2 shell program against disposable, offline nodes."""
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
SHELL = (shutil.which("bash", path=r"C:\Program Files\Git\bin") if os.name == "nt"
         else shutil.which("bash"))
P0 = "cpu/cpufreq/policy0/"
P4 = "cpu/cpufreq/policy4/"
MIN = "scaling_min_freq"
MAX = "scaling_max_freq"
STUNE = "top/schedtune.boost"
IDLE = "top/schedtune.prefer_idle"
VOTES = "cpu_max_freq"


def votes(little=4294967295, big=2361600):
    return f"0:{little} 1:4294967295 2:4294967295 3:4294967295 4:{big} 5:2361600 6:2361600 7:2361600 "


# Emulate the two per-CPU slots merged by the Qualcomm driver. The kernel
# accepts partial updates and exposes the whole table with a trailing space.
DRIVER = r"""
write_votes() {
    read_votes || return 1
    for pair in $1; do
        case "$pair" in
            0:*) v0=$pair; freq=${pair#*:}
                 if [ "$freq" = 4294967295 ]; then freq=1900800; fi
                 echo "$freq" > "$p0/scaling_max_freq" ;;
            4:*) v4=$pair; echo "${pair#*:}" > "$p4/scaling_max_freq" ;;
            *) return 1 ;;
        esac
    done
    echo "$v0 $v1 $v2 $v3 $v4 $v5 $v6 $v7 " > "$limits"
}
"""


@unittest.skipUnless(SHELL, "bash or Git Bash is required")
class Mix2ScheduleTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "build").mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=ROOT / "build")
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.stock = {
            "cpu/online": "0-7", STUNE: 0, IDLE: 0, VOTES: votes(),
            "bat/present": 1, "bat/health": "Good", "bat/voltage_now": 3897695,
            "bat/temp": 240, "bat/capacity": 44,
            P0 + "related_cpus": "0 1 2 3", P4 + "related_cpus": "4 5 6 7",
            P0 + "scaling_governor": "interactive", P4 + "scaling_governor": "interactive",
            P0 + MIN: 300000, P4 + MIN: 300000, P0 + MAX: 1900800, P4 + MAX: 2361600,
        }
        for zone, sensor in enumerate([*range(5), *range(7, 22)], 10):
            prefix = f"therm/thermal_zone{zone}/"
            self.stock[prefix + "type"] = f"tsens_tz_sensor{sensor}"
            self.stock[prefix + "temp"] = 305
        for key, value in self.stock.items():
            self.put(key, value)
        self.script = (ROOT / "privacy/assets/mix2.sh").read_text(encoding="utf-8")
        self.script = self.script.replace('write_votes() { echo "$1" > "$limits"; }', DRIVER)
        self.script = self.script.replace("limits=/sys/module/msm_performance/parameters/cpu_max_freq",
                                          "limits=./cpu_max_freq")
        for var in ("cpu", "top", "bat", "therm"):
            assignment, = [line for line in self.script.splitlines() if line.startswith(var + "=")]
            self.script = self.script.replace(assignment, f"{var}=./{var}")
        self.script = self.script.replace("PATH=/system/bin", "PATH=/usr/bin:/bin")
        for path in ("/sys/", "/dev/stune", "/system/bin"):
            self.assertNotIn(path, self.script)

    def put(self, key, value):
        path = self.dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{value}\n", encoding="ascii", newline="\n")

    def check_nodes(self, overrides=None):
        for key, value in (self.stock | (overrides or {})).items():
            self.assertEqual((self.dir / key).read_text().strip(), str(value).strip(), key)

    def start(self, mode, script=None, device="chiron"):
        # Git Bash lacks toybox flock. Use exclusive creation on that platform.
        prelude = f"""
mode={mode}
getprop() {{
    case "$1" in ro.product.device) echo {device} ;; ro.board.platform) echo msm8998 ;; esac
}}
if ! command -v flock >/dev/null; then
    flock() {{
        (set -C; : > .lock) || return 1
        trap 'rm -f .lock' EXIT
    }}
fi
"""
        # MSYS may truncate a long bash -c argument on Windows. Keep stdin
        # dedicated to the real go/live/stop protocol just like the phone.
        with tempfile.NamedTemporaryFile(mode="w", dir=self.dir, suffix=".sh",
                                         encoding="utf-8", newline="\n", delete=False) as source:
            source.write(prelude + (script or self.script))
        process = subprocess.Popen(
            [SHELL, "--noprofile", "--norc", Path(source.name).name],
            cwd=self.dir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env={k: v for k, v in os.environ.items()
                                           if k not in {"BASH_ENV", "ENV"}},
        )
        messages = queue.Queue()

        def pump():
            for line in process.stdout:
                messages.put(line.decode().strip())
            messages.put(None)

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()

        def clean():
            process.stdin.close()
            if process.poll() is None:
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            reader.join(3)
            process.stdout.close()

        self.addCleanup(clean)
        process.messages = messages
        return process

    def exchange(self, process, request, expected):
        if request is not None:
            process.stdin.write((request + "\n").encode())
            process.stdin.flush()
        self.assertEqual(process.messages.get(timeout=5), expected)
        if expected != "READY":
            self.assertIsNone(process.messages.get(timeout=3))
            self.assertEqual(process.wait(timeout=3) == 0, expected == "STOPPED")

    def test_unconfirmed_exit_rechecks_every_node_without_repairing(self):
        p = self.start("normal")
        p.stdin.write(b"verify\n")
        p.stdin.flush()
        self.assertEqual(p.messages.get(timeout=5), "CLEAN")
        self.check_nodes()
        self.exchange(p, "stop", "STOPPED")
        for key, value, original in [(VOTES, votes(960000, 1190400), votes()),
                                     (IDLE, 1, 0), (STUNE, 12, 0), (P4 + MAX, 1804800, 2361600)]:
            self.put(key, value)
            self.exchange(self.start("boost"), "verify", "ERROR")
            self.check_nodes({key: value})
            self.put(key, original)

    def test_all_profiles_round_trip(self):
        for mode, changes in [
            ("ultra", {P0 + MAX: 960000, P4 + MAX: 1190400, VOTES: votes(960000, 1190400)}),
            ("save", {P0 + MAX: 1478400, P4 + MAX: 1804800, VOTES: votes(1478400, 1804800)}),
            ("performance", {STUNE: 12, IDLE: 1}),
            ("boost", {P0 + MIN: 1900800, P4 + MIN: 2361600}),
        ]:
            with self.subTest(mode=mode):
                p = self.start(mode)
                self.exchange(p, "go", "READY")
                self.check_nodes(changes)
                self.exchange(p, "live\nstop", "STOPPED")
                self.check_nodes()

    def test_input_boost_floor_is_not_a_conflict(self):
        for mode in ("save", "ultra", "performance"):
            with self.subTest(mode=mode):
                self.put(P0 + MIN, 1036800)
                self.put(P4 + MIN, 1056000)
                p = self.start(mode)
                self.exchange(p, "go", "READY")
                self.exchange(p, "live\nstop", "STOPPED")
                self.check_nodes({P0 + MIN: 1036800, P4 + MIN: 1056000})

    def test_boost_does_not_capture_an_input_hint_as_baseline(self):
        self.put(P0 + MIN, 1036800)
        self.put(P4 + MIN, 1056000)
        p = self.start("boost")
        self.exchange(p, "go\nstop", "STOPPED")
        self.check_nodes({P0 + MIN: 1036800, P4 + MIN: 1056000})
        program = self.script.replace("tries=$((tries + 1))",
                                      'echo 300000 > "$p0/scaling_min_freq"\n'
                                      'echo 300000 > "$p4/scaling_min_freq"\ntries=$((tries + 1))')
        p = self.start("boost", program)
        self.exchange(p, "go", "READY")
        self.exchange(p, "stop", "STOPPED")
        self.check_nodes()

    def test_max_slots_are_conditional_and_independent(self):
        self.put(VOTES, votes(big=2208000))
        self.exchange(self.start("save"), "go", "ERROR")
        self.check_nodes({VOTES: votes(big=2208000)})
        self.put(VOTES, votes())
        p = self.start("save")
        self.exchange(p, "go", "READY")
        self.put(VOTES, votes(1478400, 1574400))
        self.put(P4 + MAX, 1574400)
        self.exchange(p, "live", "ERROR")
        self.check_nodes({VOTES: votes(big=1574400), P4 + MAX: 1574400})

    def test_partial_max_vote_is_withdrawn(self):
        program = self.script.replace('write_votes "0:$new_a 4:$new_b"',
                                      'write_votes "0:$new_a"')
        self.exchange(self.start("ultra", program), "go", "ERROR")
        self.check_nodes()

    def test_gate_and_exclusive_lease(self):
        self.exchange(self.start("boost"), "stop", "STOPPED")
        self.exchange(self.start("boost"), "live", "ERROR")
        self.exchange(self.start("boost", device="other"), "go", "ERROR")
        self.exchange(self.start("unknown"), "go", "ERROR")
        self.check_nodes()
        first = self.start("performance")
        self.exchange(first, "go", "READY")
        self.exchange(self.start("boost"), "go", "ERROR")
        self.check_nodes({STUNE: 12, IDLE: 1})
        self.exchange(first, "stop", "STOPPED")
        self.check_nodes()

    def test_missing_guard_and_battery_nodes(self):
        for key in ("bat/health", P0 + "scaling_governor"):
            with self.subTest(key=key):
                (self.dir / key).unlink()
                self.exchange(self.start("boost"), "go", "ERROR")
                self.put(key, self.stock[key])
                self.check_nodes()

    def test_refuse_changed_platform_or_untrusted_telemetry(self):
        for key, value, expected in [
            (P4 + MAX, 2457600, "ERROR"), (P0 + MAX, 960000, "ERROR"),
            (P4 + "scaling_governor", "powersave", "ERROR"), ("cpu/online", "0-6", "ERROR"),
            ("therm/thermal_zone29/type", "other", "ERROR"),
            ("therm/thermal_zone10/temp", "x", "ERROR"), ("bat/temp", 0, "ERROR"),
            ("bat/temp", 400, "HOT"), ("bat/capacity", 20, "LOW"),
            ("bat/voltage_now", 3600000, "LOW"), ("bat/health", "Dead", "LOW"),
        ]:
            with self.subTest(key=key, value=value):
                self.put(key, value)
                self.exchange(self.start("boost"), "go", expected)
                self.check_nodes({key: value})
                self.put(key, self.stock[key])

    def test_low_power_modes_do_not_require_thermal_access(self):
        (self.dir / "therm/thermal_zone10/temp").unlink()
        self.exchange(self.start("performance"), "go", "ERROR")
        p = self.start("save")
        self.exchange(p, "go", "READY")
        self.exchange(p, "stop", "STOPPED")

    def test_live_sensor_and_oem_changes(self):
        for key, value, expected in [
            ("therm/thermal_zone29/temp", 700, "HOT"), ("bat/present", 0, "LOW"),
            (P4 + MIN, 652800, "ERROR"), (P4 + MAX, 1900800, "ERROR"),
        ]:
            with self.subTest(key=key):
                p = self.start("boost")
                self.exchange(p, "go", "READY")
                self.put(key, value)
                self.exchange(p, "live", expected)
                self.check_nodes({key: value})
                self.put(key, self.stock[key])

    def test_pipe_eof_and_heartbeat_timeout(self):
        p = self.start("performance")
        self.exchange(p, "go", "READY")
        p.stdin.close()
        self.exchange(p, None, "ERROR")
        self.check_nodes()
        fast = self.script.replace('"$missed" -lt 8', '"$missed" -lt 1')
        p = self.start("boost", fast)
        self.exchange(p, "go", "READY")
        self.exchange(p, None, "ERROR")
        self.check_nodes()

    def test_partial_write_and_writer_death(self):
        for injection in ['b=./absent/node', 'kill -KILL "$BASHPID"', 'kill -TERM "$BASHPID"']:
            with self.subTest(injection=injection):
                program = self.script.replace("    armed_b=yes\n", "    armed_b=yes\n    " + injection + "\n")
                self.exchange(self.start("performance", program), "go", "ERROR")
                self.check_nodes()

    def test_restore_failure_still_restores_other_cluster(self):
        p = self.start("performance")
        self.exchange(p, "go", "READY")
        (self.dir / IDLE).unlink()
        self.exchange(p, "stop", "RESTORE_ERROR")
        self.assertEqual((self.dir / STUNE).read_text().strip(), "0")
