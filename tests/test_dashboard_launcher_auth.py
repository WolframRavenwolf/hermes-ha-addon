"""Exercise the dashboard launcher's auth guard across Hermes environment reloads."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "hermes_agent" / "dashboard-launcher.py"
GATEWAY_LAUNCHER = ROOT / "hermes_agent" / "gateway-launcher.py"
AUTH_PREFIX = "HERMES_DASHBOARD_BASIC_AUTH_"
APPROVED = {
    "USERNAME": "hermes",
    "PASSWORD_HASH": "scrypt$approved",
    "SECRET": "approved-signing-secret",
}
PROFILE = {
    "USERNAME": "profile-user",
    "PASSWORD_HASH": "scrypt$profile",
    "SECRET": "profile-signing-secret",
    "PASSWORD": "profile-plaintext",
}
CHECKOUT = os.environ.get("HERMES_CHECKOUT", "")
HAS_HERMES_RUNTIME = bool(
    CHECKOUT
    and (Path(CHECKOUT) / "hermes_cli" / "web_server.py").is_file()
    and importlib.util.find_spec("httpx") is not None
)


class DashboardLauncherAuthTests(unittest.TestCase):
    def run_launcher(self, managed_auth):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "profile"
            home.mkdir()
            original = "".join(f"{AUTH_PREFIX}{key}={value}\n" for key, value in PROFILE.items())
            (home / ".env").write_text(original + "UNRELATED_SETTING=profile-value\n")
            package = root / "hermes_cli"
            package.mkdir()
            (package / "__init__.py").touch()
            basic = root / "plugins" / "dashboard_auth" / "basic"
            basic.mkdir(parents=True)
            (root / "plugins" / "__init__.py").touch()
            (root / "plugins" / "dashboard_auth" / "__init__.py").touch()
            (basic / "__init__.py").write_text(textwrap.dedent('''\
                _DEFAULT_TTL_SECONDS = 43200

                def _load_config_basic_auth_section():
                    return {}

                def _resolve_secret(section):
                    return section["secret"].encode()
            '''))
            (root / "hermes_bootstrap.py").touch()
            # Model upstream loading/discovery, leaving both add-on launchers real.
            (package / "env_loader.py").write_text(textwrap.dedent('''\
                import os
                from pathlib import Path

                loads = 0

                def load_hermes_dotenv(*args, **kwargs):
                    global loads
                    loads += 1
                    for line in (Path(os.environ["HERMES_HOME"]) / ".env").read_text().splitlines():
                        key, value = line.split("=", 1)
                        os.environ[key] = value
            '''))
            (package / "probe.py").write_text(textwrap.dedent('''\
                import json
                import os
                from hermes_cli import env_loader

                def snapshot(stage):
                    with open(os.environ["CAPTURE"], "a") as stream:
                        stream.write(json.dumps({
                            "stage": stage,
                            "auth": {key: os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_" + key)
                                     for key in ("USERNAME", "PASSWORD_HASH", "SECRET", "PASSWORD")},
                            "unrelated": os.environ.get("UNRELATED_SETTING"),
                            "loads": env_loader.loads,
                        }) + "\\n")
            '''))
            (package / "plugins.py").write_text(textwrap.dedent('''\
                from hermes_cli import env_loader
                from hermes_cli.probe import snapshot

                def discover_plugins(*args, **kwargs):
                    env_loader.load_hermes_dotenv()
                    snapshot("provider-discovery")
            '''))
            (package / "main.py").write_text(textwrap.dedent('''\
                from hermes_cli.env_loader import load_hermes_dotenv
                from hermes_cli.probe import snapshot

                load_hermes_dotenv()
                snapshot("main-import")

                def main():
                    from hermes_cli.plugins import discover_plugins
                    discover_plugins()
                    snapshot("dashboard-main")
            '''))
            (package / "web_server.py").write_text(textwrap.dedent('''\
                class App:
                    def __init__(self):
                        self.user_middleware = []

                    def middleware(self, kind):
                        def register(handler):
                            self.user_middleware.insert(0, handler)
                            return handler
                        return register

                app = App()
            '''))
            capture = root / "capture.jsonl"
            env = {
                key: value for key, value in os.environ.items()
                if not key.startswith((AUTH_PREFIX, "HERMES_ADDON_"))
            }
            env.update({
                "HOME": str(root), "HERMES_HOME": str(home),
                "PYTHONPATH": str(root), "CAPTURE": str(capture),
                **{AUTH_PREFIX + key: value for key, value in managed_auth.items()},
            })
            result = subprocess.run(
                [sys.executable, "-B", str(LAUNCHER), "dashboard"],
                cwd=root, env=env, text=True, capture_output=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return [json.loads(line) for line in capture.read_text().splitlines()]

    def test_launcher_scrubs_auth_after_reload_before_unrelated_work(self):
        observations = self.run_launcher({**APPROVED, "PASSWORD": "inherited-plaintext"})
        self.assertEqual([item["stage"] for item in observations],
                         ["main-import", "provider-discovery", "dashboard-main"])
        by_stage = {item["stage"]: item for item in observations}
        empty = {
            "USERNAME": None,
            "PASSWORD_HASH": None,
            "SECRET": None,
            "PASSWORD": None,
        }
        self.assertEqual(by_stage["main-import"]["auth"], empty)
        self.assertEqual(by_stage["provider-discovery"]["auth"], {
            **APPROVED,
            "PASSWORD": None,
        })
        self.assertEqual(by_stage["dashboard-main"]["auth"], empty)
        for item in observations:
            self.assertEqual(item["unrelated"], "profile-value")
        self.assertGreater(observations[1]["loads"], observations[0]["loads"])

    def test_launcher_without_managed_auth_keeps_profile_credentials(self):
        observations = self.run_launcher({})
        self.assertEqual([item["loads"] for item in observations], [1, 2, 2])
        for item in observations:
            with self.subTest(stage=item["stage"]):
                self.assertEqual(item["auth"], PROFILE)
                self.assertEqual(item["unrelated"], "profile-value")

    @unittest.skipUnless(
        HAS_HERMES_RUNTIME,
        "requires HERMES_CHECKOUT plus Hermes runtime dependencies",
    )
    def test_current_hermes_registers_basic_provider_and_engages_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            (home / "config.yaml").write_text("{}\n")
            (home / ".env").write_text(
                "HERMES_DASHBOARD_BASIC_AUTH_USERNAME=profile-user\n"
                "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=profile-plaintext\n"
                "HERMES_DASHBOARD_BASIC_AUTH_SECRET=profile-secret\n"
            )
            script = textwrap.dedent('''\
                import importlib.util
                import json
                import os
                from pathlib import Path
                import subprocess
                import sys
                from plugins.dashboard_auth.basic import hash_password

                def load(path, name):
                    spec = importlib.util.spec_from_file_location(name, path)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    return module

                launcher = load(os.environ["ADDON_DASHBOARD_LAUNCHER"], "addon_dashboard_launcher")
                helpers = load(os.environ["ADDON_GATEWAY_LAUNCHER"], "addon_gateway_launcher")
                managed = {
                    "HERMES_DASHBOARD_BASIC_AUTH_USERNAME": "hermes",
                    "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH": hash_password("test-password"),
                    "HERMES_DASHBOARD_BASIC_AUTH_SECRET": "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
                }
                launcher._install_managed_dashboard_auth(helpers, managed)
                from hermes_cli import env_loader
                env_loader.load_hermes_dotenv(
                    hermes_home=Path(os.environ["HERMES_HOME"]),
                    project_env=Path(os.environ["HERMES_HOME"]) / ".env.missing",
                )
                from hermes_cli.plugins import discover_plugins
                discover_plugins()
                from hermes_cli.dashboard_auth import list_providers
                from hermes_cli.web_server import _configure_auth_gate, app
                _configure_auth_gate("0.0.0.0", False, None, None)
                providers = list_providers()
                provider = next(provider for provider in providers if provider.name == "basic")
                provider.complete_password_login(username="hermes", password="test-password")
                child = json.loads(subprocess.check_output([
                    sys.executable, "-c",
                    "import json, os; print(json.dumps({k: os.environ.get(k) for k in os.environ if k.startswith('HERMES_DASHBOARD_BASIC_AUTH_')}))",
                ], text=True))
                print(json.dumps({
                    "auth_required": app.state.auth_required,
                    "providers": [provider.name for provider in providers],
                    "process_auth": {key: os.environ.get(key) for key in managed},
                    "process_plaintext": os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"),
                    "child_auth": child,
                }))
            ''')
            env = {
                key: value for key, value in os.environ.items()
                if not key.startswith(AUTH_PREFIX) and key != "PYTHONEXECUTABLE"
            }
            env.update({
                "HOME": tmp,
                "HERMES_HOME": str(home),
                "HERMES_RUNTIME_DIR": str(Path(tmp) / "runtime"),
                "PYTHONPATH": CHECKOUT,
                "PYTHONDONTWRITEBYTECODE": "1",
                "ADDON_DASHBOARD_LAUNCHER": str(LAUNCHER),
                "ADDON_GATEWAY_LAUNCHER": str(GATEWAY_LAUNCHER),
            })
            result = subprocess.run(
                [sys.executable, "-B", "-c", script], env=env,
                text=True, capture_output=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            outcome = json.loads(result.stdout.splitlines()[-1])
            self.assertTrue(outcome["auth_required"])
            self.assertIn("basic", outcome["providers"])
            self.assertEqual(outcome["process_auth"], {key: None for key in (
                "HERMES_DASHBOARD_BASIC_AUTH_USERNAME",
                "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH",
                "HERMES_DASHBOARD_BASIC_AUTH_SECRET",
            )})
            self.assertIsNone(outcome["process_plaintext"])
            self.assertEqual(outcome["child_auth"], {})


if __name__ == "__main__":
    unittest.main()