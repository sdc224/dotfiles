"""install.sh run state: journal, resume message, ledger, backups, uninstall.

Each test sources install.sh in lib mode inside a throwaway HOME, with stubs
for chezmoi/brew/caffeinate, and checks files on disk rather than wording.
"""

import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
INSTALL = REPO / "install.sh"


class InstallStateTest(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("bash") is None:
            self.skipTest("bash not available")
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="inst-"))
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.state = self.home / ".local/state/dotfiles"
        self.calls = self.tmp / "calls.log"

    def stub(self, name: str, body: str) -> None:
        f = self.bin / name
        f.write_text("#!/usr/bin/env bash\n" + body + "\n")
        f.chmod(0o755)

    def sh(self, script: str, **env: str) -> subprocess.CompletedProcess:
        full = {
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.home),
            "DOTFILES_LIB_ONLY": "1",
            "DOTFILES_TTY": "/dev/null",
            "NO_COLOR": "1",
            "CALLS": str(self.calls),
            **env,
        }
        return subprocess.run(
            ["bash", "-c", f'. "{INSTALL}"; set +e; {script}'],
            capture_output=True,
            text=True,
            timeout=60,
            env=full,
        )

    # --- journal / resume --------------------------------------------------

    def test_unfinished_run_reports_the_step_it_stopped_in(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "journal").write_text(
            "100\trun\t/x/install-1.log\n100\tfinished\t\n"
            "200\trun\t/x/install-2.log\n201\tstart\tHomebrew\n202\tdone\tHomebrew\n"
            "203\tstart\tDotfiles, apps and tools (chezmoi apply)\n"
            "204\tstart\tpackages: brew git\n205\tdone\tpackages: brew git\n"
            "206\tstart\tpackages: cask grok-build-app\n"
        )
        proc = self.sh("last_run_state")
        self.assertEqual(
            proc.stdout.strip(), "200\tpackages: cask grok-build-app\t/x/install-2.log"
        )
        # Without a terminal it resumes, naming the step and the log.
        proc = self.sh("tty_available() { return 1; }; resume_or_fresh")
        self.assertIn("stopped during: packages: cask grok-build-app", proc.stderr)
        self.assertIn("/x/install-2.log", proc.stderr)
        self.assertIn("Resuming", proc.stdout)

    def test_finished_substep_reports_its_parent(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "journal").write_text(
            "1\trun\t/l\n2\tstart\tapply\n3\tstart\tpackages: cask zed\n"
            "4\tdone\tpackages: cask zed\n"
        )
        self.assertEqual(self.sh("last_run_state").stdout.split("\t")[1], "apply")

    def test_first_run_does_not_report_itself_as_stopped(self) -> None:
        # Regression: run_start journals this run, then resume_or_fresh read
        # it back as "stopped during: start-up" on a brand-new machine.
        proc = self.sh(
            "run_start; tty_available() { return 1; }; resume_or_fresh; trap - EXIT; exec >&-"
        )
        self.assertNotIn("stopped during", proc.stdout + proc.stderr)
        self.assertNotIn("Resuming", proc.stdout + proc.stderr)

    def test_previous_unfinished_run_is_seen_after_run_start(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "journal").write_text("1\trun\t/old.log\n2\tstart\tmise\n")
        proc = self.sh(
            "run_start; tty_available() { return 1; }; resume_or_fresh; trap - EXIT; exec >&-"
        )
        self.assertIn("stopped during: mise", proc.stdout + proc.stderr)

    def test_finished_run_is_not_reported(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "journal").write_text("1\trun\t/l\n2\tfinished\t\n")
        self.assertEqual(self.sh("last_run_state").stdout, "")

    def test_phase_journals_start_and_done_and_failure_names_step(self) -> None:
        proc = self.sh(
            'mkdir -p "$STATE_DIR"; STEP_TOTAL=2; phase "mise" true; '
            'CURRENT_STEP="chezmoi"; run_exit 3'
        )
        journal = (self.state / "journal").read_text()
        self.assertIn("\tstart\tmise", journal)
        self.assertIn("\tdone\tmise", journal)
        self.assertIn("\tfailed\tchezmoi (exit 3)", journal)
        self.assertIn("[1/2] mise", proc.stdout)
        self.assertIn("DOTFILES_FRESH=1", proc.stderr)

    def test_keep_awake_uses_caffeinate_on_macos(self) -> None:
        self.stub("caffeinate", 'echo "caffeinate $*" >>"$CALLS"')
        self.sh("HOST_OS=Darwin; keep_awake; wait")
        self.assertIn("caffeinate -dims -w", self.calls.read_text())

    # --- ledger and backups ------------------------------------------------

    def test_backup_targets_backs_up_existing_and_records_created(self) -> None:
        existing = self.home / ".zshrc"
        existing.write_text("mine\n")
        new = self.home / ".config/git/config"
        self.stub(
            "chezmoi",
            f'[ "$1" = managed ] && printf "%s\\n" "{existing}" "{new}"; exit 0',
        )
        self.sh("RUN_ID=r1; backup_targets; backup_targets")  # twice: idempotent
        ledger = (self.state / "ledger.tsv").read_text().splitlines()
        backup = self.state / f"backup/r1{existing}"
        self.assertEqual(
            sorted(ledger),
            sorted([f"backup\t{existing}\t{backup}", f"file\t{new}\t"]),
        )
        self.assertEqual(backup.read_text(), "mine\n")

    # --- uninstall ---------------------------------------------------------

    def _ledgered_home(self) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        self.state.mkdir(parents=True)
        created = self.home / ".config/created"
        created.parent.mkdir(parents=True)
        created.write_text("ours\n")
        replaced = self.home / ".zshrc"
        replaced.write_text("dotfiles version\n")
        saved = self.state / "backup/r1/zshrc"
        saved.parent.mkdir(parents=True)
        saved.write_text("original\n")
        src = self.home / ".local/share/chezmoi"
        src.mkdir(parents=True)
        (self.state / "ledger.tsv").write_text(
            f"cask\tzed\t\nformula\tmysql\t\nfile\t{created}\t\n"
            f"backup\t{replaced}\t{saved}\nchezmoi-source\t{src}\t\n"
        )
        self.stub("brew", 'echo "brew $*" >>"$CALLS"; exit 0')
        return created, replaced, src

    def test_uninstall_dry_run_changes_nothing(self) -> None:
        created, replaced, src = self._ledgered_home()
        proc = self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; uninstall_all"
        )
        self.assertIn("would: uninstall apps: zed", proc.stdout)
        self.assertIn(f"would: restore {replaced}", proc.stdout)
        self.assertTrue(created.exists())
        self.assertEqual(replaced.read_text(), "dotfiles version\n")
        self.assertTrue(src.exists())
        self.assertFalse(self.calls.exists())

    def test_uninstall_yes_removes_ours_and_restores_replaced(self) -> None:
        created, replaced, src = self._ledgered_home()
        proc = self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; UN_YES=1; uninstall_all"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = self.calls.read_text()
        self.assertIn("brew uninstall --cask --force zed", calls)
        self.assertIn("brew uninstall --force mysql", calls)
        self.assertFalse(created.exists())
        self.assertEqual(replaced.read_text(), "original\n")
        self.assertFalse(src.exists())
        self.assertFalse((self.state / "ledger.tsv").exists())
        self.assertTrue(list(self.state.glob("undone-*/ledger.tsv")))

    def test_uninstall_keeps_a_symlinked_checkout(self) -> None:
        self.state.mkdir(parents=True)
        real = self.tmp / "my-checkout"
        real.mkdir()
        link = self.home / ".local/share/chezmoi"
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        (self.state / "ledger.tsv").write_text(f"chezmoi-source\t{link}\t\n")
        self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; UN_YES=1; uninstall_all"
        )
        self.assertTrue(real.exists())

    def test_without_ledger_plan_is_inferred_from_report(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "report.tsv").write_text(
            "ok\tcask\tzed\tinstalled\n"
            "ok\tcask\tghostty\talready installed outside Homebrew\n"
            "ok\tbrew\tgit\tpresent\n"
            "ok\tbrew\tmysql\tinstalled\n"
            "failed\tcask\tgrok-build-app\tdownload\n"
        )
        f = self.home / ".zshrc"
        self.stub("chezmoi", f'[ "$1" = managed ] && echo "{f}"; exit 0')
        proc = self.sh("uninstall_plan")
        rows = proc.stdout.splitlines()
        self.assertIn("cask\tzed\tinferred", rows)
        self.assertIn("formula\tmysql\tinferred", rows)
        self.assertIn(f"file\t{f}\tinferred", rows)
        for kept in ("ghostty", "git", "grok-build-app"):
            self.assertFalse([r for r in rows if f"\t{kept}\t" in r], kept)
        proc = self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; uninstall_all"
        )
        self.assertIn("inferred", proc.stderr)

    def test_apply_snapshot_records_new_files_and_folders(self) -> None:
        (self.home / ".config/keep").mkdir(parents=True)
        (self.home / ".config/keep/old.txt").write_text("x")
        proc = self.sh(
            'mkdir -p "$STATE_DIR"; snapshot "$SNAP_BEFORE"; '
            'mkdir -p "$HOME/.cursor/skills/split"; echo s > "$HOME/.cursor/skills/split/SKILL.md"; '
            'echo n > "$HOME/.config/keep/new.txt"; ledger_new_since "$SNAP_BEFORE"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = (self.state / "ledger.tsv").read_text().splitlines()
        h = self.home
        for row in (
            f"dir\t{h}/.cursor\t",
            f"dir\t{h}/.cursor/skills/split\t",
            f"file\t{h}/.cursor/skills/split/SKILL.md\t",
            f"file\t{h}/.config/keep/new.txt\t",
        ):
            self.assertIn(row, ledger)
        self.assertFalse([r for r in ledger if "old.txt" in r or r.endswith("/keep\t")])
        self.assertFalse((self.state / "snapshot-before-apply").exists())

    def test_snapshot_left_by_a_killed_run_is_recorded_next_run(self) -> None:
        self.sh('mkdir -p "$STATE_DIR"; snapshot "$SNAP_BEFORE"')
        (self.home / ".claude").mkdir()
        (self.home / ".claude/CLAUDE.md").write_text("rules")
        self.sh("run_start; trap - EXIT; exec >&-")
        ledger = (self.state / "ledger.tsv").read_text()
        self.assertIn(f"file\t{self.home}/.claude/CLAUDE.md\t", ledger)

    def test_snapshot_covers_ide_support_and_local_but_skips_tool_trees(self) -> None:
        ag = self.home / "Library/Application Support/Antigravity"
        ag.mkdir(parents=True)
        (self.home / ".local/share/mise").mkdir(parents=True)
        proc = self.sh(
            'mkdir -p "$STATE_DIR"; snapshot "$SNAP_BEFORE"; '
            'mkdir -p "$HOME/Library/Application Support/Antigravity/User" '
            '"$HOME/.local/libexec/dotfiles" "$HOME/.local/share/mise/installs/x"; '
            'echo k > "$HOME/Library/Application Support/Antigravity/User/keybindings.json"; '
            'ledger_new_since "$SNAP_BEFORE"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = (self.state / "ledger.tsv").read_text()
        self.assertIn(f"file\t{ag}/User/keybindings.json\t", ledger)
        self.assertIn(f"dir\t{self.home}/.local/libexec/dotfiles\t", ledger)
        self.assertNotIn("mise/installs", ledger)

    def test_brew_mode_file_is_ledgered(self) -> None:
        proc = self.sh('mkdir -p "$STATE_DIR"; write_brew_mode user')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ledger = (self.state / "ledger.tsv").read_text()
        self.assertIn(f"dir\t{self.home}/.config/dotfiles\t", ledger)
        self.assertIn(f"file\t{self.home}/.config/dotfiles/brew.env\t", ledger)

    def test_uninstall_removes_created_folders_only_when_empty(self) -> None:
        self.state.mkdir(parents=True)
        empty = self.home / ".config/ide/sub"
        empty.mkdir(parents=True)
        busy = self.home / ".config/busy"
        busy.mkdir(parents=True)
        (busy / "user-file").write_text("mine")
        (self.state / "ledger.tsv").write_text(
            f"dir\t{self.home}/.config/ide\t\ndir\t{empty}\t\ndir\t{busy}\t\n"
        )
        self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; UN_YES=1; uninstall_all"
        )
        self.assertFalse((self.home / ".config/ide").exists())
        self.assertTrue((busy / "user-file").exists())

    def test_homebrew_only_removed_when_asked_and_ledgered(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "ledger.tsv").write_text("homebrew\t/opt/homebrew\t\n")
        proc = self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; uninstall_all"
        )
        self.assertIn("Homebrew kept", proc.stdout)
        proc = self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; UN_HOMEBREW=1; uninstall_all"
        )
        self.assertIn("would: uninstall Homebrew from /opt/homebrew", proc.stdout)

    def test_fresh_mode_undoes_before_installing(self) -> None:
        created, _, _ = self._ledgered_home()
        self.sh(
            "detect_host; HOST_OS=Linux; brew_shellenv() { :; }; resume_or_fresh",
            DOTFILES_FRESH="1",
        )
        self.assertFalse(created.exists())

    def test_uninstall_command_runs_from_a_copy(self) -> None:
        self.stub(
            "chezmoi",
            f'[ "$1" = source-path ] && echo "{REPO}"; exit 0',
        )
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.home),
            "NO_COLOR": "1",
        }
        script = REPO / "dot_local/bin/executable_dotfiles-uninstall"
        proc = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, timeout=60, env=env
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Nothing to undo", proc.stdout)
        proc = subprocess.run(
            ["bash", str(script), "--bogus"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        self.assertNotEqual(proc.returncode, 0)

    def test_existing_checkout_is_updated_before_apply(self) -> None:
        self.stub("chezmoi", 'echo "chezmoi $*" >>"$CALLS"')
        src = self.home / ".local/share/chezmoi"
        (src / ".git").mkdir(parents=True)
        proc = self.sh(
            "detect_host; backup_targets() { :; }; tty_available() { false; }; apply_dotfiles"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = self.calls.read_text().splitlines()
        init = next(i for i, c in enumerate(calls) if c.startswith("chezmoi init"))
        upd = next(i for i, c in enumerate(calls) if c.startswith("chezmoi update"))
        apply = next(i for i, c in enumerate(calls) if c.startswith("chezmoi apply"))
        self.assertLess(init, upd)
        self.assertLess(upd, apply)
        self.assertIn("--apply=false", calls[upd])

    def test_symlinked_or_new_checkout_is_not_pulled(self) -> None:
        self.stub("chezmoi", 'echo "chezmoi $*" >>"$CALLS"')
        work = self.tmp / "work"
        (work / ".git").mkdir(parents=True)
        (self.home / ".local/share").mkdir(parents=True)
        (self.home / ".local/share/chezmoi").symlink_to(work)
        self.sh(
            "detect_host; backup_targets() { :; }; tty_available() { false; }; apply_dotfiles"
        )
        self.assertNotIn("chezmoi update", self.calls.read_text())

    def test_failed_update_warns_and_still_applies(self) -> None:
        self.stub(
            "chezmoi",
            'echo "chezmoi $*" >>"$CALLS"; [ "$1" = update ] && exit 1; exit 0',
        )
        (self.home / ".local/share/chezmoi/.git").mkdir(parents=True)
        proc = self.sh(
            "detect_host; backup_targets() { :; }; tty_available() { false; }; apply_dotfiles"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("chezmoi apply", self.calls.read_text())
        self.assertIn("Could not update", proc.stdout + proc.stderr)


class InstallerFlowTest(unittest.TestCase):
    TEXT = INSTALL.read_text()

    def test_main_keeps_awake_and_offers_resume_before_any_step(self) -> None:
        main = self.TEXT[self.TEXT.index("main() {") :]
        self.assertLess(main.index("keep_awake"), main.index('phase "mise"'))
        self.assertLess(main.index("resume_or_fresh"), main.index('phase "mise"'))
        self.assertIn('[ "${DOTFILES_CHECK:-0}" = 1 ] || run_start', main)

    def test_apply_backs_up_between_init_and_apply(self) -> None:
        body = self.TEXT[self.TEXT.index("apply_dotfiles() {") :]
        self.assertLess(body.index("backup_targets"), body.index("chezmoi apply"))
        self.assertNotIn("--apply", body)


if __name__ == "__main__":
    os.environ.setdefault("NO_COLOR", "1")
    unittest.main()
