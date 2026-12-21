"""Hermes sends gateway lifecycle commands to s6 slots when s6 is PID 1.

The add-on supervises its gateways itself and registers no
``gateway-<profile>`` slots, so ``hermes -p default gateway restart`` (spawned
by the dashboard for the mobile app's notification setup, among others) failed
with ``no such gateway 'default'``. The add-on patches only the restart
dispatch: without a slot, ``_cmd_restart`` hands the restart back to the
externally supervised gateway. start, stop and ``--all`` stay upstream's.
"""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PATCH_SCRIPT = ROOT / "hermes_agent" / "dashboard-patches.py"

UPSTREAM_DISPATCH = '''\
def _dispatch_via_service_manager_if_s6(action: str, profile: str | None = None) -> bool:
    """Dispatch start/stop/restart via s6 inside an s6 container."""
    from hermes_cli.service_manager import (
        GatewayNotRegisteredError, detect_service_manager, get_service_manager,
        register_unregistered_profile_gateway,
    )

    if detect_service_manager() != "s6":
        return False
    if profile is None:
        profile = _current_profile_name()  # root home (Docker /opt/data included) is gateway-default
    mgr = get_service_manager()
    if action not in ("start", "stop", "restart"):
        return False
    getattr(mgr, action)(f"gateway-{profile}")
    return True
'''


def load_patcher():
    spec = importlib.util.spec_from_file_location("ha_dashboard_patches", PATCH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakePath:
    """``pathlib.Path`` stand-in with a fixed set of existing slots."""

    existing: set = set()

    def __init__(self, *parts):
        self.value = "/".join([str(parts[0]).rstrip("/"), *map(str, parts[1:])])

    def exists(self):
        return self.value in self.existing


class FakeManager:
    def __init__(self):
        self.calls = []

    def __getattr__(self, action):
        return lambda service: self.calls.append((action, service))


def run_dispatch(source, action, profile, slots):
    manager = FakeManager()
    fake = type("FakePath", (FakePath,), {"existing": set(slots)})
    service_manager = type(sys)("hermes_cli.service_manager")
    service_manager.GatewayNotRegisteredError = RuntimeError
    service_manager.detect_service_manager = lambda: "s6"
    service_manager.get_service_manager = lambda: manager
    service_manager.register_unregistered_profile_gateway = lambda *_: False
    package = type(sys)("hermes_cli")
    package.service_manager = service_manager
    names = ("hermes_cli", "hermes_cli.service_manager")
    saved = {name: sys.modules.get(name) for name in names}
    sys.modules.update({"hermes_cli": package, "hermes_cli.service_manager": service_manager})
    try:
        namespace = {"Path": fake, "_current_profile_name": lambda: "default"}
        exec(compile(source, "gateway.py", "exec"), namespace)
        dispatched = namespace["_dispatch_via_service_manager_if_s6"](action, profile)
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    return dispatched, manager.calls


class S6RestartHandbackPatchTests(unittest.TestCase):
    def setUp(self):
        self.patcher = load_patcher()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.module = Path(self.tmp.name) / "gateway.py"
        self.module.write_text(UPSTREAM_DISPATCH, encoding="utf-8")

    def apply(self):
        text = self.module.read_text(encoding="utf-8")
        return self.patcher.patch_s6_restart_handback(self.module, text)

    def patched(self):
        self.assertTrue(self.apply())
        return self.module.read_text(encoding="utf-8")

    def test_restart_without_slot_is_handed_back_to_the_supervisor(self):
        dispatched, calls = run_dispatch(self.patched(), "restart", None, set())

        self.assertFalse(dispatched)
        self.assertEqual(calls, [])

    def test_restart_with_slot_keeps_the_s6_dispatch(self):
        slots = {"/run/hermes-service/gateway-default"}
        dispatched, calls = run_dispatch(self.patched(), "restart", None, slots)

        self.assertTrue(dispatched)
        self.assertEqual(calls, [("restart", "gateway-default")])

    def test_restart_checks_only_the_requested_profile_slot(self):
        slots = {"/run/hermes-service/gateway-other"}
        source = self.patched()

        self.assertFalse(run_dispatch(source, "restart", "default", slots)[0])
        self.assertTrue(run_dispatch(source, "restart", "other", slots)[0])

    def test_start_and_stop_are_left_to_upstream(self):
        source = self.patched()
        for action in ("start", "stop"):
            with self.subTest(action=action):
                dispatched, calls = run_dispatch(source, action, None, set())
                self.assertTrue(dispatched)
                self.assertEqual(calls, [(action, "gateway-default")])

    def test_patch_is_idempotent(self):
        once = self.patched()

        self.assertFalse(self.apply())
        self.assertEqual(self.module.read_text(encoding="utf-8"), once)
        self.assertEqual(once.count(self.patcher.S6_RESTART_HANDBACK_MARKER), 1)

    def test_changed_upstream_dispatch_warns_and_leaves_the_file(self):
        drifted = UPSTREAM_DISPATCH.replace("get_service_manager()", "service_manager()")
        self.module.write_text(drifted, encoding="utf-8")

        self.assertFalse(self.apply())
        self.assertEqual(self.module.read_text(encoding="utf-8"), drifted)

    def test_patcher_script_patches_gateway_without_requesting_a_web_rebuild(self):
        source = Path(self.tmp.name) / "source"
        target = source / "hermes_cli" / "gateway.py"
        target.parent.mkdir(parents=True)
        target.write_text(UPSTREAM_DISPATCH, encoding="utf-8")
        status = Path(self.tmp.name) / "status"

        subprocess.run(
            [sys.executable, "-B", str(PATCH_SCRIPT), str(source), str(status)],
            check=True,
            capture_output=True,
        )

        self.assertIn(self.patcher.S6_RESTART_HANDBACK_MARKER, target.read_text(encoding="utf-8"))
        self.assertEqual(status.read_text(encoding="utf-8"), "")

    def test_updates_may_restore_the_patched_file(self):
        source_channel = (ROOT / "hermes_agent" / "source-channel.py").read_text(encoding="utf-8")

        self.assertIn('"hermes_cli/gateway.py"', source_channel)


if __name__ == "__main__":
    unittest.main()
