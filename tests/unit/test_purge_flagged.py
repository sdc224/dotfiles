"""run_after_05-purge-flagged: flagged apps leave nothing behind."""

import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "run_after_05-purge-flagged.sh.tmpl"

STUBS = {
    "uname": 'case "$1" in -s) echo "${STUB_OS:-Darwin}" ;; *) echo arm64 ;; esac',
    "brew": '[ "$1" = --prefix ] && { echo "$HOME/../brew"; exit 0; }\n'
    'echo "brew $*" >>"$HOME/../calls.log"\n'
    '[ "$1" = uninstall ] && [ -f "$HOME/../brew_uninstall_fails" ] && '
    '{ echo "Error: It seems the App source is not there" >&2; exit 1; }\n'
    "exit 0",
    "osascript": 'echo "osascript $*" >>"$HOME/../calls.log"',
    "pkill": 'echo "pkill $*" >>"$HOME/../calls.log"; exit 1',
    "defaults": 'echo "defaults $*" >>"$HOME/../calls.log"',
}

MAC_LEFTOVERS = [
    "Applications/Zed.app/Contents/MacOS/zed",
    ".config/zed/settings.json",
    "Library/Application Support/Zed/db/0-stable/db.sqlite",
    "Library/Caches/dev.zed.Zed/Cache.db",
    "Library/Logs/Zed/Zed.log",
    "Library/Preferences/dev.zed.Zed.plist",
    "Library/Saved Application State/dev.zed.Zed.savedState/data.data",
    "Library/HTTPStorages/dev.zed.Zed/x",
    "Library/Caches/Homebrew/downloads/eafac7--Zed-aarch64.dmg",
]


class PurgeFlaggedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="purge-"))
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for name, body in STUBS.items():
            f = self.bin / name
            f.write_text("#!/usr/bin/env bash\n" + body + "\n")
            f.chmod(0o755)

    def run_script(self, os_name: str = "Darwin") -> subprocess.CompletedProcess:
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "STUB_OS": os_name,
            # Never touch the real /Applications or /usr/local/bin.
            "DOTFILES_PURGE_ROOT": str(self.tmp / "root"),
        }
        return subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60
        )

    def plant(self, rels: list[str]) -> None:
        for rel in rels:
            p = self.home / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")

    def calls(self) -> str:
        log = self.tmp / "calls.log"
        return log.read_text() if log.exists() else ""

    def report(self) -> str:
        p = self.home / ".local/state/dotfiles/report.tsv"
        return p.read_text() if p.exists() else ""

    def test_macos_zed_and_every_leftover_removed(self) -> None:
        self.plant(MAC_LEFTOVERS)
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/bin/zed").symlink_to(
            self.home / "Applications/Zed.app/Contents/MacOS/zed"
        )
        (self.tmp / "brew/Caskroom/zed/1.33.0").mkdir(parents=True)
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in MAC_LEFTOVERS:
            self.assertFalse((self.home / rel).exists(), rel)
        self.assertFalse((self.home / ".local/bin/zed").is_symlink())
        self.assertFalse((self.home / "Applications/Zed.app").exists())
        self.assertFalse((self.home / ".config/zed").exists())
        self.assertFalse((self.home / "Library/Application Support/Zed").exists())
        calls = self.calls()
        self.assertIn('tell application id "dev.zed.Zed" to quit', calls)
        self.assertIn("brew uninstall --cask --zap --force zed", calls)
        self.assertIn("defaults delete dev.zed.Zed", calls)
        self.assertIn("ok\tpurge\tflagged apps", self.report())
        self.assertIn("flagged by endpoint security", proc.stdout)

    def test_failed_brew_uninstall_still_drops_the_cask_record(self) -> None:
        # The app is already gone, so brew uninstall fails; its record must not
        # survive (drift would keep reporting zed as installed).
        (self.tmp / "brew/Caskroom/zed/1.33.0").mkdir(parents=True)
        (self.tmp / "brew_uninstall_fails").write_text("")
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((self.tmp / "brew/Caskroom/zed").exists())
        self.assertIn("brew uninstall failed", proc.stdout)
        self.assertIn("App source is not there", proc.stdout)
        self.assertIn("brew uninstall --cask --force zed", self.calls())

    def test_finds_brew_off_path_like_the_dispatcher(self) -> None:
        # chezmoi scripts run without /opt/homebrew/bin on PATH; the purge
        # must still see brew's zed record (it once skipped it silently).
        (self.bin / "brew").unlink()
        userbrew = self.home / ".homebrew/bin/brew"
        userbrew.parent.mkdir(parents=True)
        userbrew.write_text(
            "#!/usr/bin/env bash\n"
            'case "$1" in\n'
            f'  shellenv) echo "export PATH={userbrew.parent}:\\$PATH" ;;\n'
            '  --prefix) echo "$HOME/.homebrew" ;;\n'
            '  *) echo "brew $*" >>"$HOME/../calls.log" ;;\n'
            "esac\n"
        )
        userbrew.chmod(0o755)
        (self.home / ".homebrew/Caskroom/zed/1.33.0").mkdir(parents=True)
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("brew uninstall --cask --zap --force zed", self.calls())
        self.assertFalse((self.home / ".homebrew/Caskroom/zed").exists())

    def test_system_app_and_cli_link_under_root_removed(self) -> None:
        root = self.tmp / "root"
        app = root / "Applications/Zed.app/Contents/MacOS/zed"
        app.parent.mkdir(parents=True)
        app.write_text("x")
        (root / "usr/local/bin").mkdir(parents=True)
        (root / "usr/local/bin/zed").symlink_to(app)
        (root / "usr/local/bin/other").symlink_to("/opt/other/bin/other")
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((root / "Applications/Zed.app").exists())
        self.assertFalse((root / "usr/local/bin/zed").is_symlink())
        self.assertTrue((root / "usr/local/bin/other").is_symlink())

    def test_linux_zed_removed(self) -> None:
        rels = [
            ".local/zed.app/bin/zed",
            ".local/share/zed/db",
            ".config/zed/settings.json",
            ".cache/zed/x",
            ".local/share/applications/dev.zed.Zed.desktop",
        ]
        self.plant(rels)
        proc = self.run_script("Linux")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in rels:
            self.assertFalse((self.home / rel).exists(), rel)
        self.assertNotIn("osascript", self.calls())

    def test_nothing_installed_is_silent_and_touches_nothing(self) -> None:
        self.plant([".config/ghostty/config", "Library/Application Support/Code/x"])
        proc = self.run_script()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(self.calls(), "")
        self.assertTrue((self.home / ".config/ghostty/config").exists())
        self.assertTrue((self.home / "Library/Application Support/Code/x").exists())
        self.assertNotIn("purge", self.report())

    def test_unremovable_path_is_reported_not_fatal(self) -> None:
        self.plant([".config/zed/settings.json"])
        locked = self.home / "Applications"
        self.plant(["Applications/Zed.app/Contents/Info.plist"])
        locked.chmod(0o555)
        try:
            proc = self.run_script()
        finally:
            locked.chmod(0o755)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("could not remove", proc.stderr)
        self.assertIn("failed\tpurge\tflagged apps", self.report())
        self.assertFalse((self.home / ".config/zed").exists())

    def test_rerun_replaces_its_report_row(self) -> None:
        self.plant([".config/zed/settings.json"])
        self.run_script()
        self.plant([".config/zed/settings.json"])
        self.run_script()
        self.assertEqual(self.report().count("\tpurge\t"), 1)


if __name__ == "__main__":
    unittest.main()
