"""Focused native Dashboard auth and primary Webapp proxy regressions (#83/#77)."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser

from test_dashboard_ingress_patches import render_nginx_fragment
from test_dashboard_readiness import executable, shell_function

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "hermes_agent"


class NativeDashboardTests(unittest.TestCase):
    def run_shell(self, script, *, env=None):
        return subprocess.run(
            ["/bin/bash", "-c", "set -euo pipefail\n" + script],
            env={**os.environ, **(env or {})}, text=True, capture_output=True, timeout=15,
        )

    def test_nginx_password_is_passed_on_stdin(self):
        source = (ADDON / "run.sh").read_text()
        block = source.split("# nginx htpasswd (shared)\n", 1)[1].split("\n# ~/.hermes_profile", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            record = root / "openssl-argv"
            stdin = root / "openssl-stdin"
            destination = root / "htpasswd"
            block = block.replace("/etc/nginx/.htpasswd", shlex.quote(str(destination)))
            script = "\n".join((
                "ACCESS_PASSWORD=' private password '",
                f"openssl() {{ printf '%s\\n' \"$*\" > {shlex.quote(str(record))}; "
                f"cat > {shlex.quote(str(stdin))}; printf 'fixture-hash'; }}",
                block,
            ))
            result = self.run_shell(script)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("private password", record.read_text())
            self.assertEqual(stdin.read_text(), " private password \n")
            self.assertEqual(destination.read_text(), "hermes:fixture-hash\n")

    def test_native_auth_skips_html_token_scraping(self):
        script = "\n".join((
            "DASHBOARD_AVAILABLE=true; DASHBOARD_NATIVE_AUTH=true",
            "PROFILE_NAMES=(primary); DASHBOARD_PORTS=(49469)",
            "curl() { echo HTML_SCRAPE >&2; return 90; }; grep() { return 1; }; sleep() { :; }",
            shell_function("inject_dashboard_token_for_profile"),
            "inject_dashboard_token_for_profile 0",
        ))
        result = self.run_shell(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("HTML_SCRAPE", result.stderr)
        self.assertNotIn("Waiting for dashboard token", result.stdout)

    def test_native_auth_omits_nginx_token_maps(self):
        result = self.run_shell(f'''
source {shlex.quote(str(ADDON / 'nginx-render.sh'))}
DASHBOARD_AVAILABLE=true; DASHBOARD_NATIVE_AUTH=true
PROFILE_DIRS=(primary secondary); DASHBOARD_TOKENS=(OLD0 OLD1)
emit_token_maps
''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_native_dashboard_keeps_outer_auth_and_profile_cookie_paths(self):
        for kind in ("http", "https", "ingress"):
            with self.subTest(kind=kind):
                rendered = render_nginx_fragment(
                    server_kind=kind, flags={"dashboard_native_auth": "true"},
                )
                dashboard_blocks = rendered[rendered.index("# ── Profile 0 (hermes): dashboard"):]
                self.assertNotIn("Bearer TOK", dashboard_blocks)
                self.assertNotIn("$dashboard_token_ok_", dashboard_blocks)
                # API auth exemptions belong to /v1/, never native dashboard routes.
                for block in re.findall(r"location (?:= )?[^\n]*dashboard[^\n]*\{(.*?)\n        }", rendered, re.S):
                    self.assertNotIn("%%AUTH_BASIC_OFF%%", block)
                    self.assertIn("proxy_set_header X-Forwarded-Proto $hermes_external_scheme;", block)
                for index, prefix in enumerate(("", "/profile/amy")):
                    api = rendered.split(f"location {prefix}/dashboard/api/ {{", 1)[1].split("\n        }", 1)[0]
                    self.assertIn("proxy_set_header Upgrade $http_upgrade;", api)
                    self.assertIn("proxy_set_header Connection $connection_upgrade;", api)
                    self.assertIn("proxy_set_header Origin $http_origin;", api)
                    self.assertIn("proxy_set_header Host $http_host;", api)
                    self.assertIn("proxy_set_header X-Forwarded-Host $http_host;", api)
                    expected = f"$dashboard_forwarded_prefix_{index}" if kind == "ingress" else f'"{prefix}/dashboard"'
                    self.assertIn(f"proxy_set_header X-Forwarded-Prefix {expected};", api)

    def test_auth_preparation_preserves_colliding_profile_env_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "primary"
            home.mkdir()
            original = (
                b"# Operator-owned settings\r\nKEEP=unchanged\r\n"
                b"export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD='profile plaintext'\r\n"
                b"HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH='scrypt$profile'\r\n"
                b"HERMES_DASHBOARD_BASIC_AUTH_USERNAME=profile-user\r\n"
                b"HERMES_DASHBOARD_BASIC_AUTH_SECRET=profile-secret\r\n"
                b"OTHER_SECRET=must-not-be-copied"
            )
            (home / ".env").write_bytes(original)
            plugin = root / "plugins/dashboard_auth/basic/__init__.py"
            plugin.parent.mkdir(parents=True)
            plugin.touch()
            venv_bin = root / "venv/bin"
            venv_bin.mkdir(parents=True)
            (venv_bin / "python").symlink_to(sys.executable)
            script = "\n".join((
                f"SRC_DIR={shlex.quote(str(root))}; VENV_DIR={shlex.quote(str(venv_bin.parent))}",
                f"PROFILE_HOMES=({shlex.quote(str(home))}); PROFILE_DIRS=(primary)",
                "DASHBOARD_AVAILABLE=true; ENABLE_WEBAPP=true; ACCESS_PASSWORD=configured-password",
                "webapp_auth_state() { printf 'scrypt$approved\\napproved-secret\\n'; }",
                shell_function("prepare_dashboard_auth"),
                "prepare_dashboard_auth",
            ))
            result = self.run_shell(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((home / ".env").read_bytes(), original)
            self.assertEqual(sorted(path.name for path in home.iterdir()), [".env"])

    def test_auth_state_is_prepared_once_per_profile_and_reused_by_primary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            homes = [root / "primary", root / "secondary"]
            for home in homes:
                home.mkdir()
                (home / ".env").write_text(
                    "KEEP=value\nexport HERMES_DASHBOARD_BASIC_AUTH_PASSWORD='conflict'\n"
                    "'HERMES_DASHBOARD_BASIC_AUTH_USERNAME'=other\n"
                )
            plugin = root / "checkout/plugins/dashboard_auth/basic/__init__.py"
            plugin.parent.mkdir(parents=True)
            plugin.touch()
            venv_bin = root / "venv/bin"
            venv_bin.mkdir(parents=True)
            (venv_bin / "python").symlink_to(sys.executable)
            record = root / "calls"
            script = "\n".join((
                f"SRC_DIR={shlex.quote(str(root / 'checkout'))}",
                f"VENV_DIR={shlex.quote(str(venv_bin.parent))}",
                "PROFILE_HOMES=(" + " ".join(shlex.quote(str(h)) for h in homes) + ")",
                "PROFILE_DIRS=(primary secondary); PROFILE_NAMES=(primary secondary)",
                "DASHBOARD_AVAILABLE=true; ENABLE_WEBAPP=true; ACCESS_PASSWORD=' private password '",
                f"webapp_auth_state() {{ printf '%s\\n' \"$1\" >> {shlex.quote(str(record))}; "
                "printf 'scrypt$fixture$%s\\nsecret-%s\\n' \"${1##*/}\" \"${1##*/}\"; }",
                shell_function("prepare_dashboard_auth"),
                shell_function("dashboard_auth_environment"),
                "prepare_dashboard_auth",
                "[ \"$DASHBOARD_NATIVE_AUTH\" = true ]",
                "[ \"$WEBAPP_PASSWORD_HASH\" = \"${DASHBOARD_PASSWORD_HASHES[0]}\" ]",
                "[ \"$WEBAPP_AUTH_SECRET\" = \"${DASHBOARD_AUTH_SECRETS[0]}\" ]",
                "for i in 0 1; do ( export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=conflict; "
                "dashboard_auth_environment \"$i\"; "
                "[ \"$HERMES_DASHBOARD_BASIC_AUTH_USERNAME\" = hermes ]; "
                "[ \"$HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH\" = \"${DASHBOARD_PASSWORD_HASHES[$i]}\" ]; "
                "[ \"$HERMES_DASHBOARD_BASIC_AUTH_SECRET\" = \"${DASHBOARD_AUTH_SECRETS[$i]}\" ]; "
                "[ -z \"${HERMES_DASHBOARD_BASIC_AUTH_PASSWORD+x}\" ]; ); done",
            ))
            self.assertTrue(shell_function("prepare_dashboard_auth"), "missing auth preparation")
            result = self.run_shell(script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(record.read_text().splitlines(), list(map(str, homes)))
            for home in homes:
                self.assertEqual((home / ".env").read_text(),
                                 "KEEP=value\nexport HERMES_DASHBOARD_BASIC_AUTH_PASSWORD='conflict'\n"
                                 "'HERMES_DASHBOARD_BASIC_AUTH_USERNAME'=other\n")
            self.assertNotIn("private password", result.stdout + result.stderr)

    def test_password_or_provider_absence_keeps_legacy_fallback(self):
        function = shell_function("prepare_dashboard_auth")
        self.assertTrue(function, "missing auth preparation")
        for password in ("", "   ", "configured-password"):
            with tempfile.TemporaryDirectory() as tmp:
                script = "\n".join((
                    f"SRC_DIR={shlex.quote(tmp)}; ACCESS_PASSWORD={shlex.quote(password)}",
                    "PROFILE_DIRS=(primary); PROFILE_HOMES=(unused)",
                    "DASHBOARD_AVAILABLE=true; ENABLE_WEBAPP=false",
                    "webapp_auth_state() { echo UNEXPECTED_HASH >&2; return 90; }",
                    function, "prepare_dashboard_auth", '[ "$DASHBOARD_NATIVE_AUTH" = false ]',
                ))
                result = self.run_shell(script)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("UNEXPECTED_HASH", result.stderr)

    def test_dashboard_launches_with_each_profiles_native_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            capture = root / "capture.jsonl"
            executable(bin_dir / "python", f'''#!{sys.executable}
import json, os, sys
with open(os.environ["CAPTURE"], "a") as stream:
    stream.write(json.dumps({{"home": os.environ["HERMES_HOME"], "username": os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_USERNAME"), "hash": os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH"), "secret": os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_SECRET"), "plaintext": os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD"), "argv": sys.argv[1:]}}) + "\\n")
''')
            homes = [root / "primary", root / "secondary"]
            for home in homes:
                home.mkdir()
            script = "\n".join((
                f"VENV_DIR={shlex.quote(str(root))}",
                "PROFILE_HOMES=(" + " ".join(shlex.quote(str(h)) for h in homes) + ")",
                "PROFILE_NAMES=(primary secondary); DASHBOARD_PORTS=(49469 49470)",
                "DASHBOARD_AVAILABLE=true; DASHBOARD_NATIVE_AUTH=true",
                "DASHBOARD_PASSWORD_HASHES=('scrypt$primary' 'scrypt$secondary')",
                "DASHBOARD_AUTH_SECRETS=(secret-primary secret-secondary)",
                "export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=conflict",
                shell_function("dashboard_auth_environment"),
                shell_function("start_dashboard_for_profile"),
                "start_dashboard_for_profile 0; wait; start_dashboard_for_profile 1; wait",
            ))
            result = self.run_shell(script, env={"CAPTURE": str(capture)})
            self.assertEqual(result.returncode, 0, result.stderr)
            launches = [json.loads(line) for line in capture.read_text().splitlines()]
            self.assertEqual(len(launches), 2)
            for launch, name in zip(launches, ("primary", "secondary")):
                self.assertEqual(launch["username"], "hermes")
                self.assertEqual(launch["hash"], f"scrypt${name}")
                self.assertEqual(launch["secret"], f"secret-{name}")
                self.assertIsNone(launch["plaintext"])
                self.assertNotIn("conflict", " ".join(launch["argv"]))
                host = launch["argv"][launch["argv"].index("--host") + 1]
                self.assertEqual(host, "0.0.0.0")

    def test_legacy_dashboard_stays_on_loopback(self):
        function = shell_function("start_dashboard_for_profile")
        self.assertIn('host="127.0.0.1"', function)
        self.assertIn('[ "${DASHBOARD_NATIVE_AUTH:-false}" = true ] && host="0.0.0.0"', function)


class WebappProxyTests(unittest.TestCase):
    def test_webapp_route_is_primary_only_and_strips_the_mount(self):
        for kind in ("ingress", "http", "https"):
            with self.subTest(kind=kind):
                rendered = render_nginx_fragment(server_kind=kind, flags={"enable_webapp": "true"})
                self.assertEqual(rendered.count("location /webapp/ {"), 1)
                redirect = (
                    "$webapp_forwarded_prefix/" if kind == "ingress" else "/webapp/"
                )
                self.assertIn(f"location = /webapp {{ return 302 {redirect}; }}", rendered)
                block = rendered.split("location /webapp/ {", 1)[1].split("\n        }", 1)[0]
                self.assertIn("proxy_pass http://127.0.0.1:9120/;", block)
                self.assertIn("proxy_set_header Host $http_host;", block)
                self.assertIn("proxy_set_header X-Forwarded-Proto $hermes_external_scheme;", block)
                self.assertIn("proxy_set_header Upgrade $http_upgrade;", block)
                self.assertIn("proxy_set_header Connection $connection_upgrade;", block)
                prefix = "$webapp_forwarded_prefix" if kind == "ingress" else '"/webapp"'
                self.assertIn(f"proxy_set_header X-Forwarded-Prefix {prefix};", block)
                self.assertNotIn("%%AUTH_BASIC_OFF%%", block)
                self.assertNotIn("/profile/amy/webapp", rendered)
                self.assertNotIn("proxy_hide_header Content-Security-Policy", rendered)

    def test_webapp_option_off_renders_no_route(self):
        for kind in ("ingress", "http", "https"):
            self.assertNotIn("/webapp", render_nginx_fragment(server_kind=kind))

    def test_webapp_alone_enables_direct_nginx_servers(self):
        function = shell_function("render_nginx_config")
        gate = function.split("cp /etc/nginx/nginx-ports.conf.tpl", 1)[0]
        self.assertIn('[ "$ENABLE_WEBAPP" = "true" ]', gate)
        for flag, expected in (("true", "DIRECT"), ("false", "INGRESS_ONLY")):
            condition = gate[gate.index("\n    if "):].strip().split("; then", 1)[0]
            script = f"ENABLE_WEBAPP={flag}; ENABLE_API=false; ENABLE_TERMINAL=false; ENABLE_DASHBOARD=false; {condition}; then echo DIRECT; else echo INGRESS_ONLY; fi"
            result = subprocess.run(["/bin/bash", "-c", script], text=True, capture_output=True)
            self.assertEqual(result.stdout.strip(), expected, result.stderr)

    def test_proxy_scheme_is_bounded_and_direct_ports_ignore_client_headers(self):
        template = (ADDON / "nginx.conf.tpl").read_text()
        self.assertIn("map $http_x_forwarded_proto $ingress_forwarded_proto", template)
        scheme_map = template.split("map $http_x_forwarded_proto $ingress_forwarded_proto", 1)[1].split("}", 1)[0]
        self.assertIn("default $scheme;", scheme_map)
        self.assertIn("~^http$ http;", scheme_map)
        self.assertIn("~^https$ https;", scheme_map)
        self.assertNotRegex(scheme_map, r"(?m)^\s+(?:http|https)\s+(?:http|https);")
        self.assertIn("set $hermes_external_scheme $ingress_forwarded_proto;", template)
        direct = (ADDON / "nginx-ports.conf.tpl").read_text()
        self.assertIn("set $hermes_external_scheme http;", direct)
        self.assertIn("set $hermes_external_scheme https;", direct)
        self.assertNotIn("$http_x_forwarded_proto", direct)

    def test_ingress_webapp_prefix_includes_home_assistant_mount(self):
        result = subprocess.run(
            ["/bin/bash", "-c", f"source {shlex.quote(str(ADDON / 'nginx-render.sh'))}; PROFILE_DIRS=(primary); PROFILE_PATH_PREFIX=(''); ENABLE_WEBAPP=true; emit_dashboard_maps"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('default "$http_x_ingress_path/webapp";', result.stdout)
        self.assertIn('default "$http_x_forwarded_prefix/webapp";', result.stdout)
        self.assertIn('"" "/webapp";', result.stdout)

    def test_landing_link_opens_primary_webapp_in_new_tab_only_when_enabled(self):
        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.links = []
                self.frames = []

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag == "a" and values.get("id") == "btnWebapp":
                    self.links.append(values)
                if tag == "iframe":
                    self.frames.append(values)

        template = (ADDON / "landing.html.tpl").read_text()
        parser = Links()
        parser.feed(template)
        self.assertEqual(len(parser.links), 1)
        link = parser.links[0]
        self.assertEqual(link["href"], "./webapp/")
        self.assertEqual(link["target"], "_blank")
        self.assertTrue({"noopener", "noreferrer"}.issubset(link["rel"].split()))
        self.assertIn("display:none", link["style"])
        self.assertIn("var showWebapp = %%SHOW_WEBAPP%%;", template)
        self.assertIn("if (showWebapp)", template)
        self.assertNotIn("frameWebapp", template)
        self.assertEqual(len(parser.frames), 3)
        self.assertIn('s|%%SHOW_WEBAPP%%|${ENABLE_WEBAPP}|g', shell_function("render_landing_page"))


if __name__ == "__main__":
    unittest.main()
