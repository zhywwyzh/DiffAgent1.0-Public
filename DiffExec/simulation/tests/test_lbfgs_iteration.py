"""Exercise the pinned solver and the actual build overlay in separate binaries."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
DEPS = ROOT / ".simulation/deps"
MANIFEST = DEPS / "SHA256SUMS.json"
HEADER = Path("traj_opt/include/optimizer/lbfgs.hpp")


def stage(source):
    script = (ROOT / "simulation/scripts/build.sh").read_text()
    program = script.split('"$BUILD_ROOT/src" <<\'PY\'\n', 1)[1].split('\nPY\n', 1)[0]
    subprocess.run([sys.executable, "-c", program, ROOT, source], check=True, stdout=subprocess.PIPE)


def run_solver(work, name, root):
    binary = work / name
    subprocess.run(["g++", "-std=c++14", "-O2", "-I", root / "traj_opt/include",
                    Path(__file__).with_suffix(".cpp"), "-o", binary], check=True)
    output = subprocess.check_output([binary], text=True)
    return dict(line.split(" ", 1) for line in output.splitlines())


@unittest.skipUnless((DEPS / HEADER).is_file(), "requires prepared navigation dependencies")
class LbfgsIterationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        cls.source = work / "src"
        cls.source.mkdir()
        cls.generated = work / "generated"
        cls.manifest = MANIFEST.read_bytes()
        # Exercise migration from the original dependency link on incremental builds.
        (cls.source / "traj_opt").symlink_to(DEPS / "traj_opt")
        stage(cls.source)
        cls.original = run_solver(work, "original", DEPS)
        cls.patched = run_solver(work, "patched", cls.generated)

    def test_iteration_limit_counts_skipped_updates(self):
        # Each row records the exit reason, outer iterations and evaluations.
        self.assertEqual(self.original["limit"], "gradient 216 217")
        self.assertEqual(self.patched["limit"], "limit 200 201")
        self.assertEqual(self.patched["one"], "limit 1 2")
        self.assertEqual(self.patched["unlimited"], "gradient 216 217")

    def test_past_uses_actual_iterations(self):
        self.assertEqual(self.original["past"], "gradient 216 217")
        self.assertEqual(self.patched["past"], "past 4 5")

    def test_skip_then_accept(self):
        self.assertEqual(self.patched["mixed"], "gradient 3 4 SA")

    def test_full_ring_skip_and_wrap(self):
        self.assertEqual(self.patched["wrap"], "gradient 5 6 AASA")

    def test_ordinary_optimization_matches_original(self):
        self.assertEqual(self.patched["normal"], self.original["normal"])

    def test_repeated_stage_and_dependency_integrity(self):
        link = self.source / "traj_opt"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), self.generated / "traj_opt")
        header = self.generated / HEADER
        first = header.read_bytes(), header.stat().st_mtime_ns
        self.assertNotEqual(first[0], (DEPS / HEADER).read_bytes())
        stage(self.source)
        self.assertEqual(link.resolve(), self.generated / "traj_opt")
        self.assertEqual(first, (header.read_bytes(), header.stat().st_mtime_ns))
        self.assertEqual(self.manifest, MANIFEST.read_bytes())
        actual = {str(p.relative_to(DEPS)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in DEPS.rglob("*") if p.is_file() and p != MANIFEST}
        self.assertEqual(json.loads(self.manifest), actual)
