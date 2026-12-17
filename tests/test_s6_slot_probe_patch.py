"""Hermes sends gateway lifecycle commands to s6 slots when s6 is PID 1.

The add-on supervises its gateways itself and registers no
``gateway-<profile>`` slots, so ``hermes -p default gateway restart`` (spawned
by the dashboard for the mobile app's notification setup, among others) failed
with ``no such gateway 'default'``. That command runs in its own
``hermes_cli.main`` process, so the add-on patches the s6 probe in the Hermes
source instead of guarding one launcher.
"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH_SCRIPT = ROOT / "hermes_agent" / "dashboard-patches.py"

UPSTREAM_PROBE = '''\
def _s6_running() -> bool:
    """True when s6-svscan is PID 1 in this container."""
    try:
        comm = Path("/proc/1/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return comm == "s6-svscan" and Path("/run/s6/basedir").is_dir()
'''


def load_patcher():
    spec = importlib.util.spec_from_file_location("ha_dashboard_patches", PATCH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakePath:
    """``pathlib.Path`` stand-in with a fixed set of existing directories."""

    comm = "s6-svscan"
    directories: set = set()

    def __init__(self, value):
        self.value = value

    def read_text(self, encoding="utf-8"):
        return self.comm + "\n"

    def is_dir(self):
        return self.value in self.directories


def run_probe(source, directories):
    fake = type("FakePath", (FakePath,), {"directories": set(directories)})
    namespace = {"Path": fake}
    exec(compile(source, "service_manager.py", "exec"), namespace)
    return namespace["_s6_running"]()


class S6SlotProbePatchTests(unittest.TestCase):
    def setUp(self):
        self.patcher = load_patcher()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.module = Path(self.tmp.name) / "service_manager.py"
        self.module.write_text(UPSTREAM_PROBE, encoding="utf-8")

    def apply(self):
        text = self.module.read_text(encoding="utf-8")
        return self.patcher.patch_s6_slot_probe(self.module, text)

    def test_upstream_probe_reports_s6_without_the_patch(self):
        self.assertTrue(run_probe(UPSTREAM_PROBE, {"/run/s6/basedir"}))

    def test_without_slot_directory_s6_dispatch_is_off(self):
        self.assertTrue(self.apply())

        patched = self.module.read_text(encoding="utf-8")
        self.assertFalse(run_probe(patched, {"/run/s6/basedir"}))

    def test_with_slot_directory_s6_dispatch_stays_on(self):
        self.assertTrue(self.apply())

        patched = self.module.read_text(encoding="utf-8")
        self.assertTrue(run_probe(patched, {"/run/s6/basedir", "/run/hermes-service"}))

    def test_patch_is_idempotent(self):
        self.assertTrue(self.apply())
        once = self.module.read_text(encoding="utf-8")

        self.assertFalse(self.apply())
        self.assertEqual(self.module.read_text(encoding="utf-8"), once)
        self.assertEqual(once.count(self.patcher.S6_SLOT_PROBE_MARKER), 1)

    def test_changed_upstream_probe_warns_and_leaves_the_file(self):
        drifted = UPSTREAM_PROBE.replace("/run/s6/basedir", "/run/s6/other")
        self.module.write_text(drifted, encoding="utf-8")

        self.assertFalse(self.apply())
        self.assertEqual(self.module.read_text(encoding="utf-8"), drifted)

    def test_missing_module_is_ignored(self):
        self.module.unlink()

        self.assertFalse(self.patcher.patch_s6_slot_probe(self.module, ""))

    def test_patcher_script_patches_the_probe_without_requesting_a_web_rebuild(self):
        source = Path(self.tmp.name) / "source"
        target = source / "hermes_cli" / "service_manager.py"
        target.parent.mkdir(parents=True)
        target.write_text(UPSTREAM_PROBE, encoding="utf-8")
        status = Path(self.tmp.name) / "status"

        subprocess.run(
            [sys.executable, "-B", str(PATCH_SCRIPT), str(source), str(status)],
            check=True,
            capture_output=True,
        )

        self.assertIn(self.patcher.S6_SLOT_PROBE_MARKER, target.read_text(encoding="utf-8"))
        self.assertEqual(status.read_text(encoding="utf-8"), "")

    def test_updates_may_restore_the_patched_file(self):
        source_channel = (ROOT / "hermes_agent" / "source-channel.py").read_text(encoding="utf-8")

        self.assertIn('"hermes_cli/service_manager.py"', source_channel)


if __name__ == "__main__":
    unittest.main()
