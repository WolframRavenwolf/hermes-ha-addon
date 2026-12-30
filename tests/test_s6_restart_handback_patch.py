"""Hermes sends gateway lifecycle commands to s6 slots when s6 is PID 1.

The add-on supervises its gateways itself and registers no
``gateway-<profile>`` slots, so ``hermes -p default gateway restart`` (spawned
by the dashboard for the mobile app's notification setup, among others) failed
with ``no such gateway 'default'``. The add-on patches only the missing-slot
error of ``restart``: a gateway that declares an external supervisor gets
Hermes' own hand-back; anything else keeps the original error and never enters
the generic manual stop/start restart. start, stop and ``--all`` stay upstream's.
"""

import importlib.util
import io
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tests.test_python_runtime import installation_functions


ROOT = Path(__file__).resolve().parents[1]
PATCH_SCRIPT = ROOT / "hermes_agent" / "dashboard-patches.py"

# Verbatim from Hermes v1.0.8 hermes_cli/gateway.py.
UPSTREAM_DISPATCH = '''\
def _dispatch_via_service_manager_if_s6(action: str, profile: str | None = None) -> bool:
    """Dispatch start/stop/restart via s6 inside an s6 container; True iff dispatched (caller returns).
    Profile defaults to the current one; missing slot / s6 errors become actionable CLI messages."""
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
    service = f"gateway-{profile}"
    try:
        try:
            getattr(mgr, action)(service)
        except GatewayNotRegisteredError:
            # A profile created from the HOST against a bind-mounted home has a directory but no
            # slot (`profile create` cannot reach the container's /run/hermes-service). Only `start`
            # repairs that; stop/restart on a missing slot stay an error.
            if action != "start" or not register_unregistered_profile_gateway(mgr, profile):
                raise
            print(f"✓ registered the s6 gateway slot for profile {profile!r}")
            mgr.start(service)
    except (RuntimeError, ValueError, OSError) as exc:  # S6Error is a RuntimeError
        print(f"✗ {exc}")
        sys.exit(1)
    return True
'''

HELPER_MODULE = '''\
def gateway_declares_external_supervisor(pid, home=None):
    return True


def restart_externally_supervised_gateway(supervised_pid):
    return None
'''


# Definitions the hand-back relies on (hermes_cli/gateway.py and gateway/status.py).
GATEWAY_SUPPORT = '''\

def _get_restart_exit_wait_budget():
    return 1.0


def _graceful_restart_via_sigusr1(pid, budget):
    return True


def _print_lines(*lines):
    pass
'''

STATUS_MODULE = "def get_running_pid():\n    return None\n"


def load_patcher():
    spec = importlib.util.spec_from_file_location("ha_dashboard_patches", PATCH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NotRegistered(RuntimeError):
    pass


class FakeManager:
    """s6 manager whose slots are all missing, like the add-on."""

    def __getattr__(self, action):
        def call(service):
            raise NotRegistered(f"no such gateway {service!r}")

        return call


def make_module(name, **attributes):
    module = type(sys)(name)
    module.__dict__.update(attributes)
    return module


def run_dispatch(source, action, running_pid=None, supervised=False):
    """Run the (patched) dispatch; return (result, output, handback_pids)."""
    handbacks = []
    modules = {
        "hermes_cli": make_module("hermes_cli"),
        "hermes_cli.service_manager": make_module(
            "hermes_cli.service_manager",
            GatewayNotRegisteredError=NotRegistered,
            detect_service_manager=lambda: "s6",
            get_service_manager=FakeManager,
            register_unregistered_profile_gateway=lambda *_: False,
        ),
        "hermes_cli.gateway_supervised_restart": make_module(
            "hermes_cli.gateway_supervised_restart",
            gateway_declares_external_supervisor=lambda pid, home=None: supervised,
            restart_externally_supervised_gateway=handbacks.append,
        ),
        "gateway": make_module("gateway"),
        "gateway.status": make_module("gateway.status", get_running_pid=lambda: running_pid),
    }
    saved = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    output = io.StringIO()
    try:
        namespace = {"sys": sys, "_current_profile_name": lambda: "default"}
        exec(compile(source, "gateway.py", "exec"), namespace)
        with redirect_stdout(output):
            try:
                result = namespace["_dispatch_via_service_manager_if_s6"](action)
            except SystemExit as exit_request:
                result = f"exit {exit_request.code}"
    finally:
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
    return result, output.getvalue(), handbacks


class S6RestartHandbackPatchTests(unittest.TestCase):
    def setUp(self):
        self.patcher = load_patcher()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hermes_cli = Path(self.tmp.name) / "hermes_cli"
        self.hermes_cli.mkdir()
        self.module = self.hermes_cli / "gateway.py"
        self.original = UPSTREAM_DISPATCH + GATEWAY_SUPPORT
        self.module.write_text(self.original, encoding="utf-8")
        self.helper = self.hermes_cli / "gateway_supervised_restart.py"
        self.helper.write_text(HELPER_MODULE, encoding="utf-8")
        self.status_module = Path(self.tmp.name) / "gateway" / "status.py"
        self.status_module.parent.mkdir()
        self.status_module.write_text(STATUS_MODULE, encoding="utf-8")

    def apply(self):
        text = self.module.read_text(encoding="utf-8")
        return self.patcher.patch_s6_restart_handback(self.module, text)

    def patched(self):
        self.assertTrue(self.apply())
        return self.module.read_text(encoding="utf-8")

    def test_supervised_gateway_gets_the_handback(self):
        result, _, handbacks = run_dispatch(self.patched(), "restart", running_pid=42, supervised=True)

        self.assertIs(result, True)
        self.assertEqual(handbacks, [42])

    def test_restart_without_a_running_gateway_keeps_the_error_and_never_falls_back(self):
        result, output, handbacks = run_dispatch(self.patched(), "restart", running_pid=None)

        self.assertEqual(result, "exit 1")
        self.assertIn("no such gateway 'gateway-default'", output)
        self.assertEqual(handbacks, [])

    def test_restart_of_an_unsupervised_gateway_keeps_the_error_and_never_falls_back(self):
        result, output, handbacks = run_dispatch(self.patched(), "restart", running_pid=42, supervised=False)

        self.assertEqual(result, "exit 1")
        self.assertIn("no such gateway", output)
        self.assertEqual(handbacks, [])

    def test_start_and_stop_keep_the_upstream_error(self):
        source = self.patched()
        for action in ("start", "stop"):
            with self.subTest(action=action):
                result, output, handbacks = run_dispatch(source, action, running_pid=42, supervised=True)
                self.assertEqual(result, "exit 1")
                self.assertIn("no such gateway", output)
                self.assertEqual(handbacks, [])

    def test_patch_is_idempotent(self):
        once = self.patched()

        self.assertFalse(self.apply())
        self.assertEqual(self.module.read_text(encoding="utf-8"), once)
        self.assertEqual(once.count(self.patcher.S6_RESTART_HANDBACK_MARKER), 1)

    def test_changed_upstream_dispatch_warns_and_leaves_the_file(self):
        drifted = self.original.replace("register_unregistered_profile_gateway(mgr", "register_gateway(mgr")
        self.module.write_text(drifted, encoding="utf-8")

        with redirect_stdout(io.StringIO()) as output:
            self.assertFalse(self.apply())
        self.assertIn("WARNING", output.getvalue())
        self.assertEqual(self.module.read_text(encoding="utf-8"), drifted)

    def test_release_without_the_handback_contract_is_left_alone(self):
        stale_helper = "def gateway_declares_external_supervisor(pid):\n    return True\n"
        cases = {
            "helper file missing": (self.helper, None),
            "restart helper missing": (self.helper, stale_helper),
            "gateway.py support missing": (self.module, UPSTREAM_DISPATCH),
            "status module missing": (self.status_module, None),
            "get_running_pid missing": (self.status_module, "def other():\n    pass\n"),
        }
        for label, (path, content) in cases.items():
            with self.subTest(label):
                self.module.write_text(self.original, encoding="utf-8")
                self.helper.write_text(HELPER_MODULE, encoding="utf-8")
                self.status_module.write_text(STATUS_MODULE, encoding="utf-8")
                if content is None:
                    path.unlink()
                else:
                    path.write_text(content, encoding="utf-8")
                before = self.module.read_text(encoding="utf-8")

                with redirect_stdout(io.StringIO()) as output:
                    self.assertFalse(self.apply())
                self.assertIn("WARNING", output.getvalue())
                self.assertEqual(self.module.read_text(encoding="utf-8"), before)
                self.assertNotIn(self.patcher.S6_RESTART_HANDBACK_MARKER, before)

    def run_patcher_script(self, **env):
        source = Path(self.tmp.name)
        status = source / "status"
        environment = {k: v for k, v in os.environ.items() if k != self.patcher.SKIP_GATEWAY_PATCH_ENV}
        environment.update(env)
        subprocess.run(
            [sys.executable, "-B", str(PATCH_SCRIPT), str(source), str(status)],
            check=True,
            capture_output=True,
            env=environment,
        )
        return status

    def test_patcher_script_patches_gateway_without_requesting_a_web_rebuild(self):
        status = self.run_patcher_script()

        self.assertIn(self.patcher.S6_RESTART_HANDBACK_MARKER, self.module.read_text(encoding="utf-8"))
        self.assertEqual(status.read_text(encoding="utf-8"), "")

    def test_patcher_script_skips_gateway_for_explicit_branch_sources(self):
        self.run_patcher_script(**{self.patcher.SKIP_GATEWAY_PATCH_ENV: "1"})

        self.assertEqual(self.module.read_text(encoding="utf-8"), self.original)

    def test_enabling_branch_updates_after_an_offline_boot(self):
        """Use one persistent checkout for both boots, including switches from the official channel."""
        official = "https://github.com/NousResearch/hermes-agent.git"

        def boot(source, url, ref, auto_update):
            functions = installation_functions().replace("/usr/bin/python3", shlex.quote(sys.executable))
            functions = functions.replace("/usr/local/lib/hermes-source-channel.py",
                                          str(PATCH_SCRIPT.with_name("source-channel.py")))
            functions = functions.replace("/usr/local/bin/hermes-dashboard-patches",
                                          f"{shlex.quote(sys.executable)} -B {shlex.quote(str(PATCH_SCRIPT))}")
            script = functions + """
set -euo pipefail
SRC_DIR=$1; GIT_URL=$2; GIT_REF=$3; AUTO_UPDATE=$4
PROFILE_HOMES=("$SRC_DIR"); VENV_DIR="$SRC_DIR/venv"
required_python_version() { echo 3.14; }
hermes_runtime_works() { return 0; }
install_needed() { return 1; }
install_hermes_core
"""
            result = subprocess.run(["bash", "-c", script, "test", str(source), url, ref, auto_update],
                                    cwd=source, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)

        def git(cwd, *args, check=True):
            return subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                cwd=cwd, check=check, capture_output=True, text=True,
            )

        def updated_checkout(name, url, ref, edited=False):
            origin = Path(self.tmp.name) / f"{name}-origin"
            work = Path(self.tmp.name) / f"{name}-work"
            clone = Path(self.tmp.name) / f"{name}-clone"
            for path in (origin, work):
                path.mkdir()
            git(origin, "init", "-q", "--bare", "-b", "main")
            git(work, "init", "-q", "-b", "main")
            (work / "hermes_cli").mkdir()
            (work / "gateway").mkdir()
            (work / "web").mkdir()
            (work / "web/package.json").write_text("{}")
            (work / "hermes_cli" / "gateway.py").write_text(self.original, encoding="utf-8")
            (work / "hermes_cli" / "gateway_supervised_restart.py").write_text(HELPER_MODULE, encoding="utf-8")
            (work / "gateway" / "status.py").write_text(STATUS_MODULE, encoding="utf-8")
            if name == "submodule":
                sub = Path(self.tmp.name) / "dep"
                git(work, "init", "-q", "-b", "main", str(sub))
                (sub / "data").write_text("base")
                git(sub, "add", "data")
                git(sub, "commit", "-qm", "fixture")
                git(work, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "dep")
            git(work, "add", "-A")
            git(work, "commit", "-qm", "base")
            git(work, "push", "-q", str(origin), "main")
            git(Path(self.tmp.name), "clone", "-q", str(origin), str(clone))

            (clone / "node_modules/agent-browser").mkdir(parents=True)
            (clone / "hermes_cli/web_dist/assets").mkdir(parents=True)
            boot(clone, url, ref, "false")
            gateway = clone / "hermes_cli/gateway.py"
            marked = self.patcher.S6_RESTART_HANDBACK_MARKER in gateway.read_text()
            self.assertEqual(marked, url == official and not ref)
            if edited:
                gateway.write_text(gateway.read_text() + "# local edit\n")
            before = gateway.read_bytes()
            prior = None
            if name == "submodule":
                git(clone, "-c", "protocol.file.allow=always", "submodule", "update", "--init")
                (clone / "web/package.json").write_text('{"local":true}')
                git(clone, "stash", "push", "-q")
                prior = git(clone, "rev-parse", "refs/stash").stdout
                (clone / "dep/data").write_text("local")
            elif name == "tracked":
                (clone / "web/package.json").write_text('{"local":true}')

            # Upstream rewrites the very line the patch anchors on.
            upstream = (work / "hermes_cli" / "gateway.py").read_text(encoding="utf-8").replace(
                "if action != \"start\" or not register_unregistered_profile_gateway(mgr, profile):",
                "if action != \"start\" or not register_unregistered_profile_gateway(mgr, profile, True):")
            (work / "hermes_cli" / "gateway.py").write_text(upstream, encoding="utf-8")
            git(work, "commit", "-qam", "upstream")
            git(work, "push", "-q", str(origin), "main")

            boot(clone, url, "main" if url == official else ref, "true")
            self.assertEqual(git(clone, "ls-files", "-u").stdout, "")
            if edited:
                self.assertEqual(gateway.read_bytes(), before)
            elif name == "submodule":
                self.assertEqual(gateway.read_text(), upstream)
                self.assertEqual((clone / "dep/data").read_text(), "local")
                self.assertEqual((clone / "web/package.json").read_text(), "{}")
                self.assertEqual(git(clone, "rev-parse", "refs/stash").stdout, prior)
            elif name == "tracked":
                self.assertEqual(gateway.read_text(), upstream)
                self.assertEqual((clone / "web/package.json").read_text(), '{"local":true}')
                self.assertEqual(git(clone, "stash", "list").stdout, "")
            else:
                self.assertEqual(gateway.read_text(), upstream)
                self.assertEqual(git(clone, "status", "--porcelain").stdout, "")

        for name, url, ref in [("branch", official, "main"), ("custom", "https://example.invalid/repo", ""),
                               ("submodule", official, "main"), ("tracked", official, "main"),
                               ("switch", official, ""), ("edited", official, "")]:
            with self.subTest(name=name):
                updated_checkout(name, url, ref, edited=name == "edited")

    def test_official_channel_update_restores_the_patched_gateway_file(self):
        spec = importlib.util.spec_from_file_location("source_channel", ROOT / "hermes_agent" / "source-channel.py")
        source_channel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(source_channel)
        source = Path(self.tmp.name)

        def git(*args):
            return subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                cwd=source, check=True, capture_output=True, text=True,
            ).stdout

        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "base")
        self.run_patcher_script()
        (source / "status").unlink()
        self.assertEqual(git("status", "--porcelain"), " M hermes_cli/gateway.py\n")

        source_channel.DASHBOARD_PATCHERS = (PATCH_SCRIPT,)  # not a patcher installed on the host
        self.assertTrue(source_channel.restore_dashboard_patches(source))
        self.assertEqual(git("status", "--porcelain"), "")

    def test_updates_may_restore_the_patched_file(self):
        source_channel = (ROOT / "hermes_agent" / "source-channel.py").read_text(encoding="utf-8")

        self.assertIn('"hermes_cli/gateway.py"', source_channel)


if __name__ == "__main__":
    unittest.main()
