"""Hermes sends gateway lifecycle commands to s6 slots when s6 is PID 1.

The add-on supervises its gateways itself and registers no ``gateway-<profile>``
slots, so ``hermes -p default gateway restart`` (run by the mobile app's
notification setup, among others) failed with ``no such gateway 'default'``.
The launcher must switch that dispatch off unless the slot directory exists.
"""

import importlib.util
import tempfile
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "hermes_agent" / "gateway-launcher.py"


def load_launcher():
    spec = importlib.util.spec_from_file_location("ha_gateway_launcher", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_importer(module):
    def import_module(name):
        if module is None:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return module

    return import_module


class DisableS6DispatchTests(unittest.TestCase):
    def setUp(self):
        self.launcher = load_launcher()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.missing_scandir = Path(self.tmp.name) / "absent"

    def test_s6_probe_reports_not_running_without_slot_directory(self):
        manager = types.SimpleNamespace(_s6_running=lambda: True)

        replaced = self.launcher._disable_unregistered_s6_dispatch(
            fake_importer(manager), self.missing_scandir
        )

        self.assertTrue(replaced)
        self.assertFalse(manager._s6_running())

    def test_slot_directory_keeps_s6_dispatch(self):
        manager = types.SimpleNamespace(_s6_running=lambda: True)

        replaced = self.launcher._disable_unregistered_s6_dispatch(
            fake_importer(manager), Path(self.tmp.name)
        )

        self.assertFalse(replaced)
        self.assertTrue(manager._s6_running())

    def test_hermes_without_service_manager_is_left_alone(self):
        replaced = self.launcher._disable_unregistered_s6_dispatch(
            fake_importer(None), self.missing_scandir
        )

        self.assertFalse(replaced)

    def test_unimportable_service_manager_never_stops_startup(self):
        def broken_import(name):
            raise ImportError("cannot import name 'profile_layout_root'")

        replaced = self.launcher._disable_unregistered_s6_dispatch(
            broken_import, self.missing_scandir
        )

        self.assertFalse(replaced)

    def test_hermes_without_s6_probe_is_left_alone(self):
        manager = types.SimpleNamespace()

        replaced = self.launcher._disable_unregistered_s6_dispatch(
            fake_importer(manager), self.missing_scandir
        )

        self.assertFalse(replaced)
        self.assertFalse(hasattr(manager, "_s6_running"))

    def test_main_installs_the_guard_after_importing_hermes_main(self):
        source = LAUNCHER.read_text(encoding="utf-8")
        main_body = source[source.index("def main()"):]

        self.assertLess(
            main_body.index("_import_fixed_profile_main()"),
            main_body.index("_disable_unregistered_s6_dispatch()"),
        )
        self.assertLess(
            main_body.index("_disable_unregistered_s6_dispatch()"),
            main_body.index("hermes_main()"),
        )


if __name__ == "__main__":
    unittest.main()
