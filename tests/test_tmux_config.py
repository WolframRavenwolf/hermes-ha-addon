"""Tests for the add-on's create-if-missing tmux configuration."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


RUN_SH = Path(__file__).resolve().parents[1] / "hermes_agent" / "run.sh"
MENU_KEYS = (
    "MouseDown3Pane",
    "MouseDown3Status",
    "MouseDown3StatusLeft",
    "MouseDown3Empty",
    "M-MouseDown3Pane",
    "M-MouseDown3Status",
    "M-MouseDown3StatusLeft",
    "M-MouseDown3Empty",
)
BOOKWORM_KEYS = (
    "MouseDown3Pane",
    "MouseDown3Status",
    "MouseDown3StatusLeft",
    "M-MouseDown3Pane",
    "M-MouseDown3Status",
    "M-MouseDown3StatusLeft",
)
OPTIONAL_NEW_KEYS = ("MouseDown3Empty", "M-MouseDown3Empty")


def scaffold(home):
    # Run only the scaffold from run.sh; never run add-on startup in a test.
    start = 'if [ ! -f /config/.tmux.conf ]; then\n'
    create = "    cat > /config/.tmux.conf << 'TMUX'\n"
    _, found, rest = RUN_SH.read_text().partition(start + create)
    config, end, _ = rest.partition(
        '\nTMUX\n    echo "[run] Created default .tmux.conf"\nfi\n'
    )
    if not (found and end):
        raise AssertionError("Could not isolate the tmux scaffold in run.sh")
    block = (start + create).replace("/config/.tmux.conf", '"$1/.tmux.conf"') + config + end
    subprocess.run(["bash", "-ec", block, "scaffold", str(home)], check=True,
                   capture_output=True, text=True, timeout=10)
    return home / ".tmux.conf"


class TmuxConfigTests(unittest.TestCase):
    def test_new_config_keeps_mouse_and_disables_stock_right_click_menus(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = scaffold(Path(tmp)).read_text().splitlines()
            self.assertIn("set -g mouse on", lines)
            for key in BOOKWORM_KEYS:
                self.assertIn(f"unbind-key -n {key}", lines)
            for key in OPTIONAL_NEW_KEYS:
                self.assertIn(
                    f"run-shell 'tmux unbind-key -n {key} 2>/dev/null || true'",
                    lines,
                )
                self.assertNotIn(f"unbind-key -n {key}", lines)

    def test_existing_user_configuration_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".tmux.conf"
            original = b"# Custom settings\nset -g mouse off\n"
            path.write_bytes(original)
            scaffold(path.parent)
            self.assertEqual(path.read_bytes(), original)

    @unittest.skipUnless(shutil.which("tmux"), "tmux not installed")
    def test_fresh_server_keeps_mouse_but_disables_right_click_menus(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            config = scaffold(home)
            command = ["tmux", "-S", str(home / "socket"), "-f", str(config)]

            def tmux(*args):
                return subprocess.check_output(command + list(args), text=True, timeout=10)

            try:
                tmux("new-session", "-d", "sleep 30")
                self.assertEqual(tmux("show-options", "-gv", "mouse").strip(), "on")
                root_keys = tmux("list-keys", "-T", "root")
                keys = set(re.findall(r"^bind-key\s+.*?-T\s+root\s+(\S+)", root_keys, re.M))
                self.assertTrue({"WheelUpPane", "MouseDrag1Pane"} <= keys)
                for key in MENU_KEYS:
                    with self.subTest(key=key):
                        self.assertNotIn(key, keys)
                self.assertNotRegex(root_keys, r"(?m)^bind-key\s+.*?-T\s+root\s+\S*MouseDown3\S*\s+.*display-menu")
                tmux("source-file", str(config))  # Also surface config syntax errors.
            finally:
                subprocess.run(command + ["kill-server"], capture_output=True,
                               check=False, timeout=10)


if __name__ == "__main__":
    unittest.main()
