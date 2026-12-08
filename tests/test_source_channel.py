"""Source selection against local Git repositories; HTTPS is always stubbed."""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "hermes_agent/source-channel.py"
SPEC = importlib.util.spec_from_file_location("addon_source_channel", SOURCE)
DASHBOARD_PATCHER = ROOT / "hermes_agent/dashboard-patches.py"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, text=True, capture_output=True, check=True).stdout.strip()


class SourceChannelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.remote = self.base / "remote.git"
        self.work = self.base / "work"
        git(self.base, "init", "--bare", str(self.remote))
        git(self.base, "clone", str(self.remote), str(self.work))
        git(self.work, "config", "user.email", "test@example.invalid")
        git(self.work, "config", "user.name", "Test")
        git(self.work, "checkout", "-b", "main")
        (self.work / "file.txt").write_text("initial\n")
        git(self.work, "add", "file.txt")
        git(self.work, "commit", "-m", "first")
        self.release = git(self.work, "rev-parse", "HEAD")
        git(self.work, "tag", "v1.2.3")
        git(self.work, "push", "origin", "main", "v1.2.3")
        (self.work / "next.txt").write_text("new\n")
        git(self.work, "add", "next.txt")
        git(self.work, "commit", "-m", "second")
        self.newer = git(self.work, "rev-parse", "HEAD")
        git(self.work, "push", "origin", "main")
        self.source = self.base / "source"
        git(self.base, "clone", "--branch", "v1.2.3", str(self.remote), str(self.source))
        self.primary = self.base / "primary"
        self.secondary = self.base / "secondary"
        self.primary.mkdir()
        self.secondary.mkdir()
        self.events = []
        self.module = importlib.util.module_from_spec(SPEC)
        SPEC.loader.exec_module(self.module)

    def record(self, home, channel):
        from hashlib import sha256
        import yaml
        key = sha256(str(self.source.resolve()).encode()).hexdigest()[:16]
        (home / "config.yaml").write_text(yaml.safe_dump({"update": {"installs": {key: {"channel": channel}}}}))

    def resolve(self, channel, git_cmd, cwd, forward_only=False):
        self.events.append((channel, forward_only))
        from types import SimpleNamespace
        if channel == "main":
            return SimpleNamespace(commit=None, branch="main", ahead=False)
        return SimpleNamespace(commit=self.release, branch=None, ahead=False)

    def invoke(self, mode="update"):
        error = io.StringIO()
        output = io.StringIO()
        with patch.object(sys, "argv", ["source-channel.py", mode, str(self.source),
                                        "--url", self.module.OFFICIAL, "--home", str(self.primary)]), \
             redirect_stderr(error), redirect_stdout(output):
            code = self.module.main()
        return code, error.getvalue(), output.getvalue()

    def shallow_source(self):
        shutil.rmtree(self.source)
        git(self.base, "clone", "--depth", "1", "--branch", "v1.2.3",
            self.remote.as_uri(), str(self.source))
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", self.newer + "^{commit}"],
                                              cwd=self.source, capture_output=True).returncode, 0)

    def test_fetch_timeout_holds_usable_checkout_at_startup_boundary(self):
        self.shallow_source()
        (self.source / "local.txt").write_text("keep me\n")
        original = self.module.git
        calls = []

        def timed_out(source, *args):
            calls.append(args)
            if args[0] == "fetch":
                raise subprocess.TimeoutExpired(["git", *args], 90)
            return original(source, *args)

        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.newer, branch=None, ahead=False)
        with patch.object(self.module, "native_target", return_value=target), \
             patch.object(self.module, "git", side_effect=timed_out):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING: source update held", error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)
        self.assertEqual((self.source / "file.txt").read_text(), "initial\n")
        self.assertEqual((self.source / "local.txt").read_text(), "keep me\n")
        self.assertTrue(any(args[0] == "fetch" for args in calls))

    def test_fetch_process_failure_holds_existing_checkout(self):
        from types import SimpleNamespace
        for channel in ("stable", "main"):
            with self.subTest(channel=channel):
                self.shallow_source()
                self.record(self.primary, channel)
                (self.source / "local.txt").write_text("keep me\n")
                original = self.module.git
                target = SimpleNamespace(
                    commit=self.newer if channel == "stable" else None,
                    branch="main" if channel == "main" else None, ahead=False)

                def failed_fetch(source, *args):
                    if args[0] == "fetch":
                        raise subprocess.CalledProcessError(128, ["git", *args])
                    return original(source, *args)

                with patch.object(self.module, "native_target", return_value=target), \
                     patch.object(self.module, "git", side_effect=failed_fetch):
                    code, error, _ = self.invoke()
                self.assertEqual(code, 0, error)
                self.assertIn("WARNING: source update held", error)
                self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)
                self.assertEqual((self.source / "local.txt").read_text(), "keep me\n")

    def test_wrapped_native_git_lookup_failure_holds_checkout(self):
        def offline(*args, **kwargs):
            raise ValueError("Release lookup failed") from subprocess.CalledProcessError(
                128, ["git", "ls-remote", "--tags", "origin"])
        with patch.object(self.module, "native_target", side_effect=offline):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING: source update held", error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def test_wrapped_native_local_git_failure_remains_fatal(self):
        def broken(*args, **kwargs):
            raise ValueError("Local object invalid") from subprocess.CalledProcessError(
                128, ["git", "cat-file", "-e", self.release])
        with patch.object(self.module, "native_target", side_effect=broken):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertNotIn("update held", error)

    def test_absent_target_fetches_only_needed_commit_and_advances(self):
        self.shallow_source()
        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.newer, branch=None, ahead=False)
        original = self.module.git
        fetches = []

        def observed_git(source, *args):
            if args[0] == "fetch":
                fetches.append(args)
            return original(source, *args)

        with patch.object(self.module, "native_target", return_value=target), \
             patch.object(self.module, "git", side_effect=observed_git):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertEqual(fetches, [("fetch", "--no-tags", "origin", self.newer)])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)

    def local_tag(self, tag):
        return subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"],
                              cwd=self.source, capture_output=True, text=True).stdout.strip()

    def observe_fetches(self):
        original = self.module.git
        fetches = []

        def observed_git(source, *args):
            if args[0] == "fetch":
                fetches.append(args)
            return original(source, *args)
        return fetches, patch.object(self.module, "git", side_effect=observed_git)

    def test_stable_update_fetches_release_tag_for_hermes_version(self):
        # `hermes --version` derives the release from the newest local v* tag.
        git(self.work, "tag", "-a", "v1.2.4", "-m", "v1.2.4", self.newer)
        git(self.work, "push", "origin", "v1.2.4")
        from types import SimpleNamespace
        native = SimpleNamespace(commit=self.newer, branch=None, ahead=False, version="1.2.4")
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self.shallow_source()
                resolver = (patch.object(self.module, "native_target", side_effect=ImportError("old checkout"))
                            if legacy else patch.object(self.module, "native_target", return_value=native))
                with resolver, \
                     patch.object(self.module, "published_release", return_value=("v1.2.4", self.newer)):
                    code, error, _ = self.invoke()
                self.assertEqual(code, 0, error)
                self.assertNotIn("WARNING", error)
                self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)
                self.assertEqual(self.local_tag("v1.2.4"), self.newer)

    def test_current_stable_checkout_gains_missing_release_tag_once(self):
        # Checkouts updated by the commit-only fetch sit at the release without its tag.
        git(self.source, "tag", "-d", "v1.2.3")
        before = self.checkout_state()
        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.release, branch=None, ahead=False, version="1.2.3")
        fetches, observed = self.observe_fetches()
        with patch.object(self.module, "native_target", return_value=target), observed:
            code, error, _ = self.invoke()
            again, again_error, _ = self.invoke()  # Tag present: no second fetch.
            current = self.checkout_state()
            # A checkout ahead of Stable carries its own HEAD as commit; leave tags alone.
            git(self.source, "merge", "--ff-only", self.newer)
            ahead = SimpleNamespace(commit=self.newer, branch=None, ahead=True, version="1.2.3")
            with patch.object(self.module, "native_target", return_value=ahead):
                ahead_code, ahead_error, _ = self.invoke()
        self.assertEqual((code, again, ahead_code), (0, 0, 0), error + again_error + ahead_error)
        self.assertNotIn("WARNING", error + again_error + ahead_error)
        self.assertEqual(self.local_tag("v1.2.3"), self.release)
        self.assertEqual(fetches, [("fetch", "--no-tags", "origin", "refs/tags/v1.2.3:refs/tags/v1.2.3")])
        self.assertEqual(current, before)

    def test_release_tag_failure_only_warns_and_never_moves_tags(self):
        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.release, branch=None, ahead=False, version="1.2.4")
        before = self.checkout_state()
        with patch.object(self.module, "native_target", return_value=target):
            code, error, _ = self.invoke()  # origin has no v1.2.4
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING", error)
        self.assertIn("v1.2.4", error)
        self.assertEqual(self.local_tag("v1.2.4"), "")
        self.assertEqual(self.checkout_state(), before)
        # An existing local tag elsewhere is never force-moved.
        git(self.work, "tag", "v1.2.4", self.release)
        git(self.work, "push", "origin", "v1.2.4")
        git(self.source, "tag", "v1.2.4", self.newer)
        with patch.object(self.module, "native_target", return_value=target):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING", error)
        self.assertEqual(self.local_tag("v1.2.4"), self.newer)
        self.assertEqual(self.checkout_state(), before)

    def test_wrapped_native_network_failure_holds_usable_checkout(self):
        def offline(*args, **kwargs):
            raise ValueError("No published stable release could be verified") from urllib.error.URLError("offline")

        with patch.object(self.module, "native_target", side_effect=offline):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING: source update held", error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def test_native_local_git_timeout_remains_fatal(self):
        for command in (["git", "rev-parse", "HEAD"],
                        ["git", "merge-base", "--is-ancestor", self.release, self.newer]):
            with self.subTest(command=command):
                with patch.object(self.module, "native_target", side_effect=
                                  subprocess.TimeoutExpired(command, 10)):
                    code, error, _ = self.invoke()
                self.assertEqual(code, 1)
                self.assertNotIn("update held", error)
                self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def test_nontransport_native_failure_still_fails_startup(self):
        def mismatch(*args, **kwargs):
            raise ValueError("No published stable release could be verified") from ValueError("tag SHA mismatch")
        with patch.object(self.module, "native_target", side_effect=mismatch):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("FATAL", error)
        self.assertNotIn("update held", error)

    def test_malformed_saved_channel_remains_fatal(self):
        self.record(self.primary, "stable!")
        code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("Invalid saved update channel", error)
        self.assertNotIn("update held", error)

    def test_explicit_main_fetch_timeout_holds_unchanged_checkout(self):
        self.record(self.primary, "main")
        original = self.module.git

        def timed_out(source, *args):
            if args[0] == "fetch":
                raise subprocess.TimeoutExpired(["git", *args], 90)
            return original(source, *args)

        with patch.object(self.module, "native_target", side_effect=self.resolve), \
             patch.object(self.module, "git", side_effect=timed_out):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING: source update held", error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def test_auto_update_off_skips_source_selector_at_installer_gate(self):
        import shlex
        from tests.test_python_runtime import installation_functions

        fixture = self.base / "offline-boot"
        fixture.mkdir()
        source = fixture / "source"
        git(self.base, "clone", "--branch", "v1.2.3", str(self.remote), str(source))
        (source / "node_modules/agent-browser").mkdir(parents=True)
        script = "\n".join((
            "set -euo pipefail",
            f"SRC_DIR={shlex.quote(str(source))}",
            f"VENV_DIR={shlex.quote(str(source / 'venv'))}",
            f"MARKER_FILE={shlex.quote(str(fixture / 'marker'))}",
            f"GIT_URL={shlex.quote(self.module.OFFICIAL)}",
            "GIT_REF=''", "GIT_TOKEN=''", "AUTO_UPDATE=false",
            f"PROFILE_HOMES=({shlex.quote(str(self.primary))})",
            installation_functions(),
            "required_python_version() { printf '3.11\\n'; }",
            "hermes_runtime_works() { return 0; }",
            "install_needed() { return 1; }",
            "install_hermes_core", "printf 'STARTUP_CONTINUED\\n'",
        )) + "\n"
        result = subprocess.run(["/bin/bash", "-c", script], cwd=fixture,
                                text=True, capture_output=True, timeout=20,
                                env=os.environ | {"HOME": str(self.base),
                                                  "HERMES_HOME": str(self.primary),
                                                  "TMPDIR": str(self.base),
                                                  "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STARTUP_CONTINUED", result.stdout)
        self.assertEqual(git(source, "rev-parse", "HEAD"), self.release)

    def test_legacy_tag_mismatch_still_fails_startup(self):
        with patch.object(self.module, "native_target", side_effect=ImportError("old checkout")), \
             patch.object(self.module, "published_release", side_effect=ValueError("tag SHA mismatch")):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("tag SHA mismatch", error)

    def test_no_usable_checkout_cannot_hold_network_failure(self):
        git(self.source, "checkout", "--orphan", "empty")
        git(self.source, "rm", "-rf", ".")
        def offline(*args, **kwargs):
            raise ValueError("offline") from urllib.error.URLError("offline")
        with patch.object(self.module, "native_target", side_effect=offline):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertNotIn("update held", error)

    def test_first_clone_network_failure_is_fatal(self):
        with patch.object(self.module, "published_release", side_effect=urllib.error.URLError("offline")):
            code, error, _ = self.invoke("clone")
        self.assertEqual(code, 1)
        self.assertIn("FATAL", error)

    def test_local_target_needs_no_fetch_and_updates_real_git(self):
        git(self.source, "fetch", "origin", "main")
        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.newer, branch=None, ahead=False)
        original = self.module.git

        def no_fetch(source, *args):
            if args[0] == "fetch":
                self.fail("already verified local commit must not fetch")
            return original(source, *args)

        with patch.object(self.module, "native_target", return_value=target), \
             patch.object(self.module, "git", side_effect=no_fetch):
            code, error, _ = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)

    def test_unknown_merge_timeout_remains_fatal(self):
        git(self.source, "fetch", "origin", "main")
        from types import SimpleNamespace
        target = SimpleNamespace(commit=self.newer, branch=None, ahead=False)
        original = self.module.git

        def merge_timeout(source, *args):
            if args[0] == "merge":
                raise subprocess.TimeoutExpired(["git", *args], 90)
            return original(source, *args)

        with patch.object(self.module, "native_target", return_value=target), \
             patch.object(self.module, "git", side_effect=merge_timeout):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertNotIn("update held", error)

    def test_implicit_stable_updates_once_and_keeps_local_change(self):
        (self.source / "local.txt").write_text("user change\n")
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)
        self.assertEqual((self.source / "local.txt").read_text(), "user change\n")
        self.assertEqual(self.events, [("stable", True)])

    def test_implicit_stable_never_downgrades_newer_checkout(self):
        git(self.source, "fetch", "origin", "main")
        git(self.source, "merge", "--ff-only", "FETCH_HEAD")
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)
        self.assertEqual(self.events, [("stable", True)])

    def test_secondary_choice_is_honored_without_writing_primary(self):
        self.record(self.secondary, "main")
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)
        self.assertEqual(self.events, [("main", False)])
        self.assertFalse((self.primary / "config.yaml").exists())

    def test_contradictory_choices_stop_before_fetch(self):
        self.record(self.primary, "stable")
        self.record(self.secondary, "main")
        before = git(self.source, "rev-parse", "HEAD")
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            with self.assertRaisesRegex(ValueError, "Conflicting.*primary.*secondary"):
                self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), before)
        self.assertEqual(self.events, [])

    def test_missing_native_api_bootstraps_verified_stable_forward(self):
        with patch.object(self.module, "native_target", side_effect=ImportError("old checkout")), \
             patch.object(self.module, "published_release", return_value=("v1.2.4", self.newer)):
            self.module.update(self.source, [self.primary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)

    def test_legacy_secondary_main_choice_is_preserved(self):
        self.record(self.secondary, "main")
        with patch.object(self.module, "native_target", side_effect=ImportError("old checkout")):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.newer)
        self.assertFalse((self.primary / "config.yaml").exists())

    def test_legacy_canary_is_held_without_dropping_startup(self):
        self.record(self.secondary, "canary")
        with patch.object(self.module, "native_target", side_effect=ImportError("old checkout")):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def test_explicit_stable_may_select_older_release(self):
        git(self.source, "fetch", "origin", "main")
        git(self.source, "merge", "--ff-only", "FETCH_HEAD")
        self.record(self.secondary, "stable")
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)
        self.assertEqual(self.events, [("stable", False)])

    def test_native_canary_choice_is_used_and_failure_does_not_pull(self):
        self.record(self.secondary, "canary")
        with patch.object(self.module, "native_target", side_effect=ValueError("unpublished")):
            with self.assertRaisesRegex(ValueError, "unpublished"):
                self.module.update(self.source, [self.primary, self.secondary])
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), self.release)

    def checkout_state(self):
        return {
            "head": git(self.source, "rev-parse", "HEAD"),
            "status": git(self.source, "status", "--porcelain", "--untracked-files=all"),
            "index": git(self.source, "ls-files", "--stage"),
            "diff": git(self.source, "diff", "--binary", "HEAD"),
            "files": {str(path.relative_to(self.source)): path.read_bytes()
                      for path in self.source.rglob("*")
                      if path.is_file() and ".git" not in path.relative_to(self.source).parts},
        }

    def assert_held_checkout(self, before, code, error, output):
        self.assertEqual(code, 0, error)
        self.assertIn("WARNING: source update held", error)
        self.assertIn("local", error)
        self.assertIn("git status", error)
        self.assertIn("existing source retained", error)
        self.assertEqual(output, "", "a held update must not announce update success")
        self.assertEqual(self.checkout_state(), before)
        self.assertEqual(git(self.source, "ls-files", "--unmerged"), "")
        self.assertFalse((self.source / ".git/MERGE_HEAD").exists())
        self.assertFalse((self.source / ".git/rebase-merge").exists())
        self.assertFalse((self.source / ".git/rebase-apply").exists())
        self.assertEqual(git(self.source, "stash", "list"), "")

    def test_new_release_holds_untracked_collision_at_startup_boundary(self):
        self.record(self.primary, "main")
        (self.source / "next.txt").write_text("my local file\n")
        before = self.checkout_state()
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_dirty_stable_update_retains_generated_user_and_staged_edits(self):
        from types import SimpleNamespace
        # The upstream release changes the same tracked file as the local patch.
        (self.work / "file.txt").write_text("new upstream version\n")
        git(self.work, "add", "file.txt")
        git(self.work, "commit", "-m", "upstream changes patched file")
        target_commit = git(self.work, "rev-parse", "HEAD")
        git(self.work, "push", "origin", "main")
        (self.source / "file.txt").write_text("add-on generated patch\n")
        git(self.source, "add", "file.txt")
        (self.source / "file.txt").write_text("add-on generated patch plus user edit\n")
        (self.source / "user.txt").write_text("keep this user file\n")
        before = self.checkout_state()
        target = SimpleNamespace(commit=target_commit, branch=None, ahead=False)
        with patch.object(self.module, "native_target", return_value=target):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_dirty_explicit_downgrade_retains_current_checkout(self):
        git(self.source, "merge", "--ff-only", self.newer)
        self.record(self.primary, "stable")
        (self.source / "next.txt").write_text("user edit that checkout would delete\n")
        before = self.checkout_state()
        with patch.object(self.module, "native_target", side_effect=self.resolve):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_unrelated_local_edits_conservatively_hold_update(self):
        from types import SimpleNamespace
        (self.source / "file.txt").write_text("local user edit\n")
        before = self.checkout_state()
        target = SimpleNamespace(commit=self.newer, branch=None, ahead=False)
        with patch.object(self.module, "native_target", return_value=target):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_dirty_checkout_does_not_mask_invalid_target(self):
        from types import SimpleNamespace
        (self.source / "file.txt").write_text("local user edit\n")
        before = self.checkout_state()
        target = SimpleNamespace(commit="not-a-commit", branch=None, ahead=False)
        with patch.object(self.module, "native_target", return_value=target):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("invalid commit", error)
        self.assertNotIn("update held", error)
        self.assertEqual(self.checkout_state(), before)

    def test_preexisting_unmerged_index_remains_fatal(self):
        from types import SimpleNamespace
        # Build a real conflict in this disposable checkout, never in the add-on repo.
        git(self.source, "config", "user.email", "test@example.invalid")
        git(self.source, "config", "user.name", "Test")
        git(self.source, "checkout", "-b", "local")
        (self.source / "file.txt").write_text("local commit\n")
        git(self.source, "add", "file.txt")
        git(self.source, "commit", "-m", "local commit")
        (self.work / "file.txt").write_text("upstream commit\n")
        git(self.work, "add", "file.txt")
        git(self.work, "commit", "-m", "upstream commit")
        git(self.work, "push", "origin", "main")
        git(self.source, "fetch", "origin", "main")
        conflict = subprocess.run(["git", "merge", "--no-edit", "FETCH_HEAD"],
                                  cwd=self.source, capture_output=True)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertNotEqual(git(self.source, "ls-files", "--unmerged"), "")
        self.record(self.primary, "main")
        before = self.checkout_state()
        target = SimpleNamespace(commit=None, branch="main", ahead=False)
        with patch.object(self.module, "native_target", return_value=target):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertNotIn("update held", error)
        self.assertEqual(self.checkout_state(), before)

    def addon_patched_checkout(self):
        """Checkout dirty only from the real add-on patcher; upstream then changes api.ts."""
        from types import SimpleNamespace
        (self.work / "web/src/lib").mkdir(parents=True)
        (self.work / "web/src/lib/api.ts").write_text(
            "function readBasePath(): string {\n"
            "  return window.__HERMES_BASE_PATH__ ?? \"\";\n"
            "}\n"
            "export const HERMES_BASE_PATH = readBasePath();\n")
        (self.work / "web/vite.config.ts").write_text(
            "export default defineConfig({\n  plugins: [],\n});\n")
        git(self.work, "add", "web")
        git(self.work, "commit", "-m", "dashboard")
        base = git(self.work, "rev-parse", "HEAD")
        with (self.work / "web/src/lib/api.ts").open("a") as api:
            api.write("export const UPSTREAM_CHANGE = true;\n")
        git(self.work, "commit", "-am", "upstream changes a patched file")
        target = git(self.work, "rev-parse", "HEAD")
        git(self.work, "push", "origin", "main")
        git(self.source, "fetch", "origin", "main")
        git(self.source, "checkout", "--detach", base)
        self.assertEqual(Path(git(self.source, "rev-parse", "--show-toplevel")).resolve(),
                         self.source.resolve())
        status = self.base / "patch-status"
        subprocess.run([sys.executable, "-B", str(DASHBOARD_PATCHER), str(self.source), str(status)],
                       check=True, capture_output=True, timeout=30)
        self.assertEqual(status.read_text(), "changed")
        self.assertEqual(git(self.source, "diff", "--name-only"), "web/src/lib/api.ts\nweb/vite.config.ts")
        return SimpleNamespace(commit=target, branch=None, ahead=False)

    def test_addon_dashboard_patches_alone_do_not_hold_update(self):
        target = self.addon_patched_checkout()
        with patch.object(self.module, "native_target", return_value=target):
            code, error, output = self.invoke()
        self.assertEqual(code, 0, error)
        self.assertNotIn("update held", error)
        self.assertIn("Restored add-on dashboard patches", error)
        self.assertEqual(git(self.source, "rev-parse", "HEAD"), target.commit)
        self.assertEqual(git(self.source, "status", "--porcelain", "--untracked-files=all"), "")
        self.assertEqual(git(self.source, "stash", "list"), "")

    def test_up_to_date_main_keeps_dashboard_patches_in_place(self):
        from types import SimpleNamespace
        target = self.addon_patched_checkout()
        git(self.source, "checkout", "--", "web")
        git(self.source, "checkout", "--detach", target.commit)
        subprocess.run([sys.executable, "-B", str(DASHBOARD_PATCHER), str(self.source),
                        str(self.base / "patch-status-current")],
                       check=True, capture_output=True, timeout=30)
        before = self.checkout_state()
        main = SimpleNamespace(commit=None, branch="main", ahead=False)
        with patch.object(self.module, "native_target", return_value=main):
            code, error, output = self.invoke()
        # Nothing to update: keep the patches, so startup does not rebuild the dashboard.
        self.assertEqual(code, 0, error)
        self.assertNotIn("Restored add-on dashboard patches", error)
        self.assertNotIn("update held", error)
        self.assertEqual(self.checkout_state(), before)

    def test_up_to_date_main_with_unmerged_index_remains_fatal(self):
        from types import SimpleNamespace
        git(self.source, "fetch", "origin", "main")
        git(self.source, "checkout", "--detach", "FETCH_HEAD")
        blob = git(self.source, "hash-object", "-w", "file.txt")
        subprocess.run(["git", "update-index", "--index-info"], cwd=self.source, check=True,
                       input="".join(f"100644 {blob} {stage}\tfile.txt\n" for stage in (1, 2, 3)),
                       text=True, capture_output=True)
        self.assertNotEqual(git(self.source, "ls-files", "--unmerged"), "")
        before = self.checkout_state()
        main = SimpleNamespace(commit=None, branch="main", ahead=False)
        with patch.object(self.module, "native_target", return_value=main):
            code, error, _ = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("unresolved Git conflicts", error)
        self.assertEqual(self.checkout_state(), before)

    def test_diverged_main_with_dashboard_patches_still_holds(self):
        from types import SimpleNamespace
        self.addon_patched_checkout()
        git(self.source, "config", "user.email", "test@example.invalid")
        git(self.source, "config", "user.name", "Test")
        (self.source / "file.txt").write_text("local commit\n")
        git(self.source, "add", "file.txt")
        git(self.source, "commit", "-m", "local commit")
        before = self.checkout_state()
        main = SimpleNamespace(commit=None, branch="main", ahead=False)
        with patch.object(self.module, "native_target", return_value=main):
            code, error, output = self.invoke()
        # No fast-forward is possible, so the patches must not be removed first.
        self.assert_held_checkout(before, code, error, output)
        self.assertNotIn("Restored add-on dashboard patches", error)

    def test_user_edit_in_patched_dashboard_file_holds_update(self):
        target = self.addon_patched_checkout()
        with (self.source / "web/vite.config.ts").open("a") as vite:
            vite.write("// my local tweak\n")
        before = self.checkout_state()
        with patch.object(self.module, "native_target", return_value=target):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_dashboard_patches_with_other_local_changes_hold_update(self):
        target = self.addon_patched_checkout()
        for extra in ("untracked.txt", "file.txt"):
            with self.subTest(extra=extra):
                (self.source / extra).write_text("user change\n")
                before = self.checkout_state()
                with patch.object(self.module, "native_target", return_value=target):
                    code, error, output = self.invoke()
                self.assert_held_checkout(before, code, error, output)
                (self.source / extra).unlink()

    def test_staged_dashboard_patch_holds_update(self):
        target = self.addon_patched_checkout()
        git(self.source, "add", "web/vite.config.ts")
        before = self.checkout_state()
        with patch.object(self.module, "native_target", return_value=target):
            code, error, output = self.invoke()
        self.assert_held_checkout(before, code, error, output)

    def test_unverifiable_dashboard_patches_hold_update(self):
        target = self.addon_patched_checkout()
        failing = self.base / "failing-patcher.py"
        failing.write_text("raise SystemExit(3)\n")
        roots = self.base / "patched-roots"
        recorder = self.base / "recording-patcher.py"
        recorder.write_text(f"import sys\nopen({str(roots)!r}, 'a').write(sys.argv[1] + '\\n')\n")
        for patchers in ((self.base / "missing-patcher.py",), (failing,), (recorder,)):
            with self.subTest(patchers=patchers):
                before = self.checkout_state()
                with patch.object(self.module, "native_target", return_value=target), \
                     patch.object(self.module, "DASHBOARD_PATCHERS", patchers):
                    code, error, output = self.invoke()
                self.assert_held_checkout(before, code, error, output)
        # A successful no-op patcher is not proof, and it never sees the real checkout.
        patched_root = Path(roots.read_text().strip()).resolve()
        self.assertNotIn(self.source.resolve(), (patched_root, *patched_root.parents))

    def test_published_release_rejects_prerelease_metadata(self):
        import io
        with patch.object(self.module.urllib.request, "urlopen", return_value=io.BytesIO(
                json.dumps({"tag_name": "v1.2.3", "draft": False, "prerelease": True}).encode())):
            with self.assertRaisesRegex(ValueError, "published"):
                self.module.published_release()

    def test_clone_commit_mismatch_leaves_no_unverified_checkout(self):
        import shlex
        from tests.test_python_runtime import installation_functions
        fixture = self.base / "boot"
        fixture.mkdir()
        selector = fixture / "source-channel.py"
        selector.write_text("print('v1.2.3\\t' + '0'*40)\n")
        script = fixture / "install.sh"
        script.write_text("\n".join((
            "set -euo pipefail",
            f"SRC_DIR={shlex.quote(str(fixture / 'source'))}",
            f"VENV_DIR={shlex.quote(str(fixture / 'source/venv'))}",
            f"MARKER_FILE={shlex.quote(str(fixture / 'marker'))}",
            f"GIT_URL={shlex.quote(str(self.remote))}",
            "GIT_REF=''", "GIT_TOKEN=''", "AUTO_UPDATE=false",
            f"PROFILE_HOMES=({shlex.quote(str(self.primary))})",
            installation_functions(),
            "install_hermes_core", "printf 'UNEXPECTED_SUCCESS\\n'",
        )) + "\n")
        result = subprocess.run(["/bin/bash", str(script)], cwd=fixture,
                                text=True, capture_output=True, timeout=20,
                                env=os.environ | {"HOME": str(self.base),
                                                  "TMPDIR": str(self.base),
                                                  "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cloned release differs", result.stderr)
        self.assertFalse((fixture / "source").exists(), "unverified clone must not become the next startup's source")

    def test_published_first_clone_is_verified_and_lookup_failure_fails_closed(self):
        with patch.object(self.module, "published_release", return_value=("v1.2.3", self.release)):
            self.assertEqual(self.module.clone_ref(self.module.OFFICIAL, "", self.source, [self.primary]), ("v1.2.3", self.release))
        with patch.object(self.module, "published_release", side_effect=ValueError("offline")):
            with self.assertRaisesRegex(ValueError, "offline"):
                self.module.clone_ref(self.module.OFFICIAL, "", self.source, [self.primary])
        self.assertEqual(self.module.clone_ref(self.module.OFFICIAL, "feature", self.source, [self.primary]), ("feature", ""))
        self.assertEqual(self.module.clone_ref("https://example.invalid/fork", "", self.source, [self.primary]), ("", ""))


if __name__ == "__main__":
    unittest.main()
