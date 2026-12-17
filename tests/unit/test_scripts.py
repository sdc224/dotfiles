"""Unit tests: shell scripts (syntax + policy assertions via static analysis).

Runs `bash -n` on every script and asserts the key policy strings that
integration tests then execute with stubbed package managers:
  - dispatcher profile selection, existing-cask protection, COPR ghostty, winget
  - dotfiles-sync drift/PR behaviour and --check flag
  - auto-update staleness guard, greedy brew, drift states, notifications
"""

import pathlib
import shutil
import subprocess
import unittest

from tests.lib import repo

REPO = repo.REPO_ROOT

SCRIPTS = [
    "install.sh",
    "run_once_before_00-bootstrap.sh.tmpl",
    "run_after_10-install-packages.sh.tmpl",
    "run_after_15-linux-apps.sh.tmpl",
    "run_after_20-mise-install.sh.tmpl",
    "run_once_after_25-workspace.sh.tmpl",
    "run_onchange_after_30-ide-keys.sh.tmpl",
    "run_onchange_after_35-skills.sh.tmpl",
    "run_onchange_after_36-rules.sh.tmpl",
    "run_once_after_40-enable-schedulers.sh.tmpl",
    "run_after_99-summary.sh.tmpl",
    "dot_local/bin/executable_dotfiles-containers",
    "dot_local/bin/executable_dotfiles-uninstall",
    "dot_local/bin/executable_dotfiles-sync",
    "dot_local/bin/executable_dotfiles-auto-update",
    "dot_local/bin/executable_dotfiles-doctor",
    "dot_local/bin/executable_dotfiles-init",
    "dot_local/bin/executable_dotfiles-help",
]

# Hooks that deliberately never abort the apply: failures go to report.tsv
# and the summary instead, so they use `set -uo pipefail` (no -e).
NO_ERREXIT = (
    "executable_dotfiles-containers",
    "executable_dotfiles-auto-update",
    "run_after_10-install-packages.sh.tmpl",
    "run_after_15-linux-apps.sh.tmpl",
    "run_after_20-mise-install.sh.tmpl",
    "run_after_99-summary.sh.tmpl",
)


def read(path: str) -> str:
    return (REPO / path).read_text()


def strip_template_lines(text: str) -> str:
    """Drop whole-line chezmoi directives so the rest is plain bash."""
    return "\n".join(
        line
        for line in text.splitlines()
        if not line.lstrip().startswith(("# {{", "{{"))
    )


class ShellSyntaxTest(unittest.TestCase):
    def test_bash_n_passes_for_all_scripts(self) -> None:
        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        for script in SCRIPTS:
            text = read(script)
            body = strip_template_lines(text)
            proc = subprocess.run(
                [bash, "-n"],
                input=body,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(
                proc.returncode, 0, f"{script} failed bash -n: {proc.stderr}"
            )

    def test_all_scripts_set_strict_mode(self) -> None:
        for script in SCRIPTS:
            text = read(script)
            # auto-update runs unattended; the run_after hooks record failures
            # in report.tsv and must never abort the apply, so no -e there.
            self.assertIn("pipefail", text, script)
            if script.endswith(NO_ERREXIT):
                self.assertIn("set -uo pipefail", text, script)
            else:
                self.assertIn("set -euo pipefail", text, script)

    def test_scripts_have_shebang(self) -> None:
        for script in SCRIPTS:
            text = read(script)
            if script == "run_after_15-linux-apps.sh.tmpl":
                # Linux-only: whole file sits inside {{ if eq .chezmoi.os "linux" }}.
                text = text.split("\n", 1)[1]
            self.assertTrue(text.startswith("#!/usr/bin/env bash"), script)


class MiseInstallScriptTest(unittest.TestCase):
    TEXT = read("run_after_20-mise-install.sh.tmpl")

    def test_renamed_from_onchange(self) -> None:
        self.assertFalse((REPO / "run_onchange_after_20-mise-install.sh.tmpl").exists())

    def test_hashes_mise_config(self) -> None:
        self.assertIn("config.toml.tmpl", self.TEXT)
        self.assertIn("sha256sum", self.TEXT)

    def test_prefers_ci_github_token_before_gh_auth(self) -> None:
        # Fresh smoke has no `gh auth`; CI must supply MISE_GITHUB_TOKEN.
        self.assertIn("MISE_GITHUB_TOKEN", self.TEXT)
        self.assertIn("GITHUB_TOKEN", self.TEXT)
        self.assertIn("gh auth token", self.TEXT)
        self.assertLess(
            self.TEXT.index("MISE_GITHUB_TOKEN"),
            self.TEXT.index("gh auth token"),
        )

    def test_runs_mise_install_yes(self) -> None:
        self.assertIn("mise install --yes", self.TEXT)

    def test_records_failures_and_exits_zero(self) -> None:
        self.assertIn("report.tsv", self.TEXT)
        self.assertIn("failed\\tmise", self.TEXT)
        self.assertTrue(self.TEXT.rstrip().endswith("exit 0"))


class DispatcherScriptTest(unittest.TestCase):
    TEXT = read("run_after_10-install-packages.sh.tmpl")

    def test_renamed_from_onchange(self) -> None:
        self.assertFalse(
            (REPO / "run_onchange_after_10-install-packages.sh.tmpl").exists()
        )

    def test_hashes_manifests(self) -> None:
        self.assertIn("shared.toml", self.TEXT)
        self.assertIn("work.toml", self.TEXT)
        self.assertIn("personal.toml", self.TEXT)
        self.assertIn("sha256sum", self.TEXT)

    def test_selects_overlay_by_is_work(self) -> None:
        self.assertIn(".is_work", self.TEXT)
        self.assertIn("OVERLAY", self.TEXT)

    def test_src_dir_points_at_packages_subdir(self) -> None:
        # Regression: CHEZMOI_SOURCE_DIR is the source root, so the
        # packages subdir must be appended (the fallback already does).
        self.assertIn("CHEZMOI_SOURCE_DIR", self.TEXT)
        self.assertIn("/dot_config/packages", self.TEXT)

    def test_records_results_and_never_fails_for_packages(self) -> None:
        self.assertIn("report.tsv", self.TEXT)
        for status in ("ok", "failed", "skipped", "manual"):
            self.assertIn(f"record {status} ", self.TEXT)
        self.assertTrue(self.TEXT.rstrip().endswith("exit 0"))

    def test_requires_tomllib_and_prefers_mise_shims(self) -> None:
        # Regression: macOS apply used Apple python3.9 -> No module named tomllib.
        self.assertIn("mise/shims", self.TEXT)
        self.assertIn("import tomllib", self.TEXT)
        self.assertIn("mise where python@latest", self.TEXT)

    def test_native_prefix_brew_selection(self) -> None:
        self.assertIn("hw.optional.arm64", self.TEXT)
        self.assertIn("/opt/homebrew", self.TEXT)
        self.assertIn("/usr/local", self.TEXT)
        self.assertIn("$HOME/.homebrew", self.TEXT)
        self.assertIn('BREW_MODE="none"', self.TEXT)
        self.assertIn("BREW_MODE=user", self.TEXT)
        self.assertIn("BREW_MODE=system", self.TEXT)
        # A brew already on PATH (login shell, CI stubs) is honoured, except
        # a leftover Intel /usr/local brew on Apple Silicon.
        self.assertIn("command -v brew", self.TEXT)

    def test_user_mode_installs_casks_to_user_applications(self) -> None:
        self.assertIn('--appdir="$HOME/Applications"', self.TEXT)
        self.assertIn("per-user Homebrew would build from source", self.TEXT)

    def test_skips_existing_unmanaged_cask_payloads(self) -> None:
        self.assertIn("cask_payload_exists", self.TEXT)
        self.assertIn("Grok Build.app", self.TEXT)
        # Legacy Cursor install counts for the renamed grok-build-app cask.
        self.assertIn("/Applications/Cursor.app", self.TEXT)
        self.assertIn("Library/Fonts", self.TEXT)
        self.assertIn("already installed outside Homebrew", self.TEXT)

    def test_never_uninstalls_packages(self) -> None:
        self.assertNotIn("brew uninstall", self.TEXT)

    def test_flatpak_flathub_ensured(self) -> None:
        self.assertIn("flathub", self.TEXT)

    def test_winget_branch_exists(self) -> None:
        self.assertIn("winget", self.TEXT)

    def test_docker_repo_uses_enabled_repolist(self) -> None:
        # Regression: DNF5 `repolist --all <id>` exits 0 when missing.
        self.assertIn("repolist --enabled", self.TEXT)
        self.assertNotIn("repolist --all docker-ce-stable", self.TEXT)


class LinuxAppsScriptTest(unittest.TestCase):
    TEXT = read("run_after_15-linux-apps.sh.tmpl")

    def test_linux_only(self) -> None:
        self.assertTrue(self.TEXT.startswith('{{ if eq .chezmoi.os "linux" -}}'))

    def test_copr_ghostty(self) -> None:
        # Official Ghostty docs: scottames/ghostty. Repo file drop avoids
        # needing dnf5-command(copr) in minimal/container images.
        self.assertIn("scottames-ghostty-fedora-", self.TEXT)
        self.assertIn("fedora-cisco-openh264", self.TEXT)  # flaky codec mirror
        self.assertIn("install_weak_deps=False", self.TEXT)

    def test_installer_per_manifest_app(self) -> None:
        for fn in (
            "install_ghostty",
            "install_vscode",
            "install_zed",
            "install_grok_build_app",
            "install_grok_build",
            "install_antigravity",
            "install_antigravity_ide",
        ):
            self.assertIn(fn, self.TEXT)

    def test_records_failures(self) -> None:
        self.assertIn("report.tsv", self.TEXT)
        self.assertIn("record failed", self.TEXT)


class WorkspaceScriptTest(unittest.TestCase):
    TEXT = read("run_once_after_25-workspace.sh.tmpl")

    def test_creates_personal_playground_and_work_on_work(self) -> None:
        self.assertIn('"$ROOT/Personal"', self.TEXT)
        self.assertIn('"$ROOT/Playground"', self.TEXT)
        self.assertIn("{{ if .is_work -}}", self.TEXT)
        self.assertIn('DIRS+=("$ROOT/Work")', self.TEXT)

    def test_seeds_zoxide(self) -> None:
        self.assertIn("zoxide add", self.TEXT)


class VariableBoundaryTest(unittest.TestCase):
    def test_no_variable_runs_into_non_ascii(self) -> None:
        # "$R✗" breaks without a UTF-8 locale (launchd, fresh installs): bash
        # takes the first byte of ✗ as part of the name -> unbound variable.
        import re

        pattern = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*[\x80-\xff]")
        for script in SCRIPTS:
            for n, line in enumerate((REPO / script).read_bytes().splitlines(), 1):
                self.assertIsNone(
                    pattern.search(line), f"{script}:{n} use ${{VAR}} before non-ASCII"
                )


class SummaryScriptTest(unittest.TestCase):
    TEXT = read("run_after_99-summary.sh.tmpl")

    def test_failure_listed_without_utf8_locale(self) -> None:
        import tempfile

        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        state = pathlib.Path(tempfile.mkdtemp()) / "dotfiles"
        state.mkdir()
        (state / "report.tsv").write_text(
            "ok\tmise\tall tools\tinstalled\n"
            "failed\tcontainers\tpodman\tcould not start the Podman machine\n"
        )
        (state / "welcomed").write_text("")
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(state.parent),
            "XDG_STATE_HOME": str(state.parent),
            "LC_ALL": "C",
        }
        proc = subprocess.run(
            [bash, str(REPO / "run_after_99-summary.sh.tmpl")],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("unbound variable", proc.stderr)
        self.assertIn("could not start the Podman machine", proc.stdout)
        self.assertIn("fix:   dotfiles-containers setup", proc.stdout)

    def test_reads_report_and_lists_failures_with_fix(self) -> None:
        self.assertIn("report.tsv", self.TEXT)
        self.assertIn("fix_for", self.TEXT)
        self.assertIn("cause:", self.TEXT)

    def test_first_run_welcome(self) -> None:
        self.assertIn("welcomed", self.TEXT)
        self.assertIn("show-welcome", self.TEXT)
        self.assertIn("dotfiles-help --short", self.TEXT)

    def test_always_exits_zero(self) -> None:
        self.assertTrue(self.TEXT.rstrip().endswith("exit 0"))


class InstallShScriptTest(unittest.TestCase):
    PATH = REPO / "install.sh"

    def _bash(self, script: str, *, env: dict | None = None):
        import os

        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        full_env = {**os.environ, "DOTFILES_LIB_ONLY": "1", "NO_COLOR": "1"}
        full_env.pop("DOTFILES_ALLOW_ROOT", None)
        full_env.update(env or {})
        return subprocess.run(
            [bash, "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
            env=full_env,
        )

    def test_bash_n(self) -> None:
        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        proc = subprocess.run(
            [bash, "-n", str(self.PATH)], capture_output=True, text=True
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_detect_host_sets_os_and_normalised_arch(self) -> None:
        proc = self._bash(
            f'. "{self.PATH}"; detect_host; echo "$HOST_OS|$HOST_ARCH_NORM"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        host_os, arch = proc.stdout.strip().split("|")
        self.assertIn(host_os, ("Darwin", "Linux"))
        self.assertIn(arch, ("arm64", "x86_64"))

    def test_lib_only_does_not_run_main(self) -> None:
        proc = self._bash(f'. "{self.PATH}"; echo sourced-only')
        self.assertEqual(proc.stdout.strip(), "sourced-only")

    def test_preflight_dies_as_root(self) -> None:
        proc = self._bash(
            f'. "{self.PATH}"; detect_host; id() {{ echo 0; }}; preflight'
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("running as root", proc.stderr)

    def test_preflight_allows_root_with_opt_in(self) -> None:
        # Containers/CI run as root on purpose (DOTFILES_ALLOW_ROOT=1).
        # curl is stubbed so the GitHub reachability check passes offline.
        proc = self._bash(
            f'. "{self.PATH}"; detect_host; HOST_ROSETTA=0; id() {{ echo 0; }}; '
            "curl() { return 0; }; preflight; echo preflight-ok",
            env={"DOTFILES_ALLOW_ROOT": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("running as root", proc.stderr)
        self.assertIn("preflight-ok", proc.stdout)

    def test_sudo_prime_noop_as_root(self) -> None:
        proc = self._bash(
            f'. "{self.PATH}"; id() {{ echo 0; }}; sudo() {{ echo SUDO-CALLED; }}; '
            'sudo_prime "test"; echo rc=$?'
        )
        self.assertIn("rc=0", proc.stdout)
        self.assertNotIn("SUDO-CALLED", proc.stdout)

    # Fake Homebrew installer: reports how it was run, fails if asked to.
    FAKE_BREW = 'fetch() { printf \'echo "NI=${NONINTERACTIVE:-unset}"; exit ${BREW_RC:-0}\\n\' >"$2"; }; '

    def test_brew_installer_runs_interactively_with_a_terminal(self) -> None:
        # Managed Macs keep no sudo ticket; the installer must ask itself,
        # as when run by hand from the Homebrew docs.
        proc = self._bash(
            f'. "{self.PATH}"; HOST_BREW_PREFIX=/opt/homebrew; {self.FAKE_BREW}'
            "tty_available() { return 0; }; sudo() { echo SUDO-CALLED; return 1; }; "
            "install_brew_system && r=0 || r=$?; echo rc=$r fail=$BREW_FAIL",
            env={"DOTFILES_TTY": "/dev/null"},
        )
        self.assertIn("NI=unset", proc.stdout)
        self.assertIn("rc=0 fail=", proc.stdout)
        self.assertNotIn("SUDO-CALLED", proc.stdout)

    def test_brew_installer_failure_is_not_blamed_on_sudo(self) -> None:
        proc = self._bash(
            f'. "{self.PATH}"; HOST_BREW_PREFIX=/opt/homebrew; {self.FAKE_BREW}'
            "tty_available() { return 0; }; install_brew_system && r=0 || r=$?; echo rc=$r fail=$BREW_FAIL",
            env={"DOTFILES_TTY": "/dev/null", "BREW_RC": "1"},
        )
        self.assertIn("rc=1 fail=installer", proc.stdout)

    def test_brew_without_terminal_needs_passwordless_sudo(self) -> None:
        ok = self._bash(
            f'. "{self.PATH}"; HOST_BREW_PREFIX=/opt/homebrew; {self.FAKE_BREW}'
            "tty_available() { return 1; }; id() { echo 501; }; sudo() { return 0; }; "
            "install_brew_system && r=0 || r=$?; echo rc=$r"
        )
        self.assertIn("NI=1", ok.stdout)
        self.assertIn("rc=0", ok.stdout)
        no = self._bash(
            f'. "{self.PATH}"; HOST_BREW_PREFIX=/opt/homebrew; {self.FAKE_BREW}'
            "tty_available() { return 1; }; id() { echo 501; }; sudo() { return 1; }; "
            "install_brew_system && r=0 || r=$?; echo rc=$r fail=$BREW_FAIL"
        )
        self.assertNotIn("NI=", no.stdout)
        self.assertIn("rc=1 fail=sudo", no.stdout)

    def test_preflight_dies_under_rosetta(self) -> None:
        proc = self._bash(
            f'. "{self.PATH}"; detect_host; HOST_ROSETTA=1; id() {{ echo 501; }}; preflight'
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Rosetta", proc.stderr)

    def test_check_mode_prints_plan_and_changes_nothing(self) -> None:
        import os
        import tempfile

        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp) / "home"
            shims = pathlib.Path(tmp) / "shims"
            home.mkdir()
            shims.mkdir()
            # Offline stubs: curl succeeds; id reports a normal user.
            (shims / "curl").write_text("#!/bin/sh\nexit 0\n")
            (shims / "id").write_text(
                "#!/bin/sh\n"
                'case "$1" in -u) echo 501 ;; -un) echo tester ;; '
                "-Gn) echo staff ;; *) echo 501 ;; esac\n"
            )
            for f in shims.iterdir():
                f.chmod(0o755)
            env = {
                **os.environ,
                "HOME": str(home),
                "PATH": f"{shims}:{os.environ['PATH']}",
                "DOTFILES_CHECK": "1",
                "NO_COLOR": "1",
            }
            env.pop("DOTFILES_LIB_ONLY", None)
            env.pop("DOTFILES_ALLOW_ROOT", None)
            proc = subprocess.run(
                [bash, str(self.PATH)],
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Plan", proc.stdout)
            self.assertEqual(list(home.iterdir()), [], "check mode touched $HOME")

    def test_bootstrap_hook_includes_install_sh_in_lib_mode(self) -> None:
        text = read("run_once_before_00-bootstrap.sh.tmpl")
        self.assertIn('{{ include "install.sh" }}', text)
        self.assertIn("DOTFILES_LIB_ONLY=1", text)
        self.assertLess(
            text.index("DOTFILES_LIB_ONLY=1"), text.index('{{ include "install.sh" }}')
        )

    def test_brew_modes_and_tty_prompt(self) -> None:
        text = self.PATH.read_text()
        for mode in ("system", "user", "none"):
            self.assertIn(f"write_brew_mode {mode}", text)
        self.assertIn("/dev/tty", text)  # sudo_prime reads the terminal

    def test_no_tty_uses_prompt_defaults(self) -> None:
        # Without a terminal, prompt*Once hits EOF and aborts the install.
        text = self.PATH.read_text()
        self.assertIn("--promptDefaults", text)

    def test_downloads_retry_and_name_the_cause(self) -> None:
        text = self.PATH.read_text()
        self.assertIn("--retry-all-errors", text)
        self.assertIn("net_cause", text)
        self.assertNotIn(
            '"$(curl -fsSL https://raw.githubusercontent.com/Homebrew', text
        )


class SyncScriptTest(unittest.TestCase):
    # dotfiles-sync is a thin wrapper; the logic is in the drift engine.
    WRAPPER = read("dot_local/bin/executable_dotfiles-sync")
    ENGINE = read("dot_local/libexec/dotfiles/drift.py")
    TEXT = WRAPPER + "\n" + ENGINE

    def test_check_flag_supported(self) -> None:
        self.assertIn("--check", self.ENGINE)

    def test_wrapper_needs_tomllib_python(self) -> None:
        self.assertIn("import tomllib", self.WRAPPER)
        self.assertIn("mise use -g python@latest", self.WRAPPER)

    def test_reports_chezmoi_drift(self) -> None:
        self.assertIn('"chezmoi", "status"', self.ENGINE)

    def test_reports_extra_brew_and_flatpak(self) -> None:
        self.assertIn("brew leaves --installed-on-request", self.ENGINE)
        self.assertIn('"flatpak", "list"', self.ENGINE)
        self.assertIn('drift["extra"]', self.ENGINE)

    def test_reports_mise_state(self) -> None:
        self.assertIn('"mise", "ls", "--json"', self.ENGINE)

    def test_opens_pr_with_gh(self) -> None:
        self.assertIn('"gh", "pr", "create"', self.ENGINE)

    def test_uses_install_report_and_manifests(self) -> None:
        self.assertIn("report.tsv", self.ENGINE)
        self.assertIn("dot_config/packages", self.ENGINE)


class AutoUpdateScriptTest(unittest.TestCase):
    TEXT = read("dot_local/bin/executable_dotfiles-auto-update")

    def test_staleness_guard(self) -> None:
        self.assertIn("STALE_DAYS=6", self.TEXT)
        self.assertIn("--force", self.TEXT)

    def test_path_does_not_shadow_existing_brew(self) -> None:
        # Prepending /opt/homebrew/bin unconditionally made CI stubs lose to
        # the real brew and hung `brew upgrade --greedy` for 120s+.
        self.assertIn("command -v brew", self.TEXT)
        self.assertNotIn(
            'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"',
            self.TEXT,
        )

    def test_greedy_brew_upgrade(self) -> None:
        self.assertIn("brew upgrade --greedy", self.TEXT)

    def test_mise_upgrade_and_prune(self) -> None:
        self.assertIn("mise upgrade", self.TEXT)
        self.assertIn("mise prune", self.TEXT)

    def test_dnf_updates_remain_owned_by_fedora(self) -> None:
        self.assertIn("dnf check-update", self.TEXT)
        self.assertNotIn("dnf upgrade", self.TEXT)
        self.assertIn("OS scheduler performs DNF upgrades", self.TEXT)

    def test_drift_states_written(self) -> None:
        for state in ("clean", "drift-detected", "drift-pr-opened"):
            self.assertIn(state, self.TEXT, f"missing drift state {state}")

    def test_desktop_notifications(self) -> None:
        self.assertIn("osascript", self.TEXT)
        self.assertIn("notify-send", self.TEXT)

    def test_sync_auto_pr_guards(self) -> None:
        self.assertIn("DOTFILES_SYNC_AUTO_PR", self.TEXT)
        self.assertIn("dotfiles-sync --pr", self.TEXT)
        # A PR that cannot open is reported with its cause, never silent.
        self.assertIn("drift-pr-blocked", self.TEXT)
        self.assertIn("drift-pr-failed", self.TEXT)
        # The guards live in the engine: host-specific gh login, one open PR.
        engine = read("dot_local/libexec/dotfiles/drift.py")
        self.assertIn('"gh", "auth", "status", "--hostname"', engine)
        self.assertIn('"gh", "pr", "list"', engine)
        self.assertIn('"worktree", "add"', engine)

    def test_status_file_fields(self) -> None:
        self.assertIn("last_run=", self.TEXT)
        self.assertIn("drift=", self.TEXT)


class BootstrapSchedulerScriptTest(unittest.TestCase):
    # The bootstrap hook embeds install.sh, so assert on both together.
    BOOT = read("run_once_before_00-bootstrap.sh.tmpl")
    LIB = read("install.sh")
    BOTH = BOOT + "\n" + LIB

    def test_bootstrap_installs_brew_mise_zinit(self) -> None:
        for word in ("Homebrew", "mise.run", "zinit", "$(uname -m)"):
            self.assertIn(word, self.BOTH)
        self.assertNotIn("Homebrew (arm64)", self.BOTH)

    def test_bootstrap_runs_preflight_and_primitives(self) -> None:
        for call in ("detect_host", "preflight", "bootstrap_primitives"):
            self.assertIn(call, self.BOOT)

    def test_bootstrap_linux_needs_no_compiler_for_mise(self) -> None:
        # cargo-built tools are gone: mise installs prebuilt binaries only.
        self.assertNotIn("libatomic", self.LIB)
        self.assertNotIn("cargo:", read("dot_config/mise/config.toml.tmpl"))

    def test_bootstrap_linux_owns_converge_primitives(self) -> None:
        # Fresh-machine deps live HERE, not in smoke/CI pre-seed lists.
        for pkg in ("python3", "flatpak", "fontconfig", "diffutils", "unzip"):
            self.assertIn(pkg, self.LIB, f"bootstrap missing {pkg}")
        self.assertNotIn("2>/dev/null || true", self.BOOT)
        # codecs.fedoraproject.org openh264 mirrors flake in CI.
        self.assertIn("fedora-cisco-openh264", self.LIB)

    def test_bootstrap_ensures_tomllib_python_via_mise(self) -> None:
        # macOS ships /usr/bin/python3 3.9 (no tomllib). Dispatcher needs 3.11+.
        # Never brew python (docs/DECISION.md); mise owns the runtime.
        self.assertIn("import tomllib", self.LIB)
        self.assertIn("mise install python@latest", self.LIB)
        self.assertIn("mise where python@latest", self.LIB)
        self.assertIn("ensure_tomllib_python", self.LIB)

    def test_bootstrap_prefers_existing_brew_before_installer(self) -> None:
        # Work Macs: IT may already ship brew; admin-less users get ~/.homebrew.
        self.assertIn("brew_shellenv", self.LIB)
        self.assertLess(
            self.LIB.index("if brew_shellenv; then"),
            self.LIB.index("install_brew_system &&"),
        )
        self.assertIn("NONINTERACTIVE=1", self.LIB)
        self.assertIn("DOTFILES_BREW=user", self.LIB)

    def test_bootstrap_installs_nerd_fonts_linux(self) -> None:
        text = read("run_once_before_00-bootstrap.sh.tmpl")
        self.assertIn("NerdFonts", text)
        self.assertIn("JetBrainsMono", text)
        # Fonts are cosmetic; GitHub 504s must not abort converge.
        self.assertIn("--retry", text)
        self.assertIn("non-fatal", text)

    def test_scheduler_enables_launchd_and_systemd(self) -> None:
        text = read("run_once_after_40-enable-schedulers.sh.tmpl")
        self.assertIn("launchctl", text)
        self.assertIn("dotfiles-update.timer", text)

    def test_scheduler_verifies_loudly(self) -> None:
        # Install steps own correctness: enable must be followed by a
        # verification that fails the run instead of swallowing errors.
        text = read("run_once_after_40-enable-schedulers.sh.tmpl")
        # launchctl print (not list|grep -q): pipefail + grep -q → SIGPIPE 141
        # exactly when the job is loaded.
        self.assertIn('launchctl print "gui/$(id -u)/$LABEL"', text)
        self.assertNotIn("launchctl list | grep -q", text)
        self.assertIn("systemctl --user is-enabled dotfiles-update.timer", text)
        self.assertNotIn(
            'launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null', text
        )
        self.assertNotIn(
            "systemctl --user enable --now dotfiles-update.timer 2>/dev/null", text
        )


class DoctorScriptTest(unittest.TestCase):
    TEXT = read("dot_local/bin/executable_dotfiles-doctor")

    @classmethod
    def code_text(cls) -> str:
        """Doctor source minus comments and quoted strings (advice text
        may NAME mutating commands without running them)."""
        import re

        code = "\n".join(
            line
            for line in cls.TEXT.splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
        code = re.sub(r'"[^"\n]*"', '""', code)
        return re.sub(r"'[^'\n]*'", "''", code)

    def test_interactive_prompts(self) -> None:
        self.assertIn("[ -t 0 ]", self.TEXT)
        self.assertIn("read -r -p", self.TEXT)
        self.assertIn("dotfiles-gh-login", self.TEXT)
        self.assertIn("chezmoi re-add", self.TEXT)
        self.assertNotIn('"$FIX"', self.TEXT)

    def test_destructive_choices_are_prompt_gated(self) -> None:
        import re

        code = self.code_text()
        raw = "\n".join(
            line
            for line in self.TEXT.splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
        lines = code.splitlines()
        raw_lines = raw.splitlines()
        # Lines inside fix_drift_*() bodies are covered by gating their
        # invocations instead (checked below).
        in_def = False
        sites = []
        for i, line in enumerate(lines):
            s = raw_lines[i].strip()
            if re.match(r"fix_drift_(apply|record)\(\)", s):
                in_def = True
                continue
            if in_def and s == "}":
                in_def = False
                continue
            if in_def:
                continue
            if (
                re.search(r"(?<![\w()])chezmoi (apply|re-add)\b", line)
                or re.search(r"(?<![\w()])gh auth login\b", line)
                or re.search(r"(?<![\w()])fix_drift_(apply|record)\b", line)
            ):
                sites.append((i, s))
        self.assertTrue(sites, "expected prompt-gated call sites")
        for i, call in sites:
            window = "\n".join(raw_lines[max(0, i - 10) : i])
            self.assertTrue(
                (
                    "prompt_drift" in window
                    or "ask_yes_no" in window
                    or "[ -t 0 ]" in window
                ),
                f"ungated mutation: {call}",
            )

    def _section(self, start: str, end: str) -> str:
        return self.TEXT[self.TEXT.index(start) : self.TEXT.index(end)]

    def test_personal_identity_probe_uses_a_repo_inside_personal(self) -> None:
        # Global email is the work one; includeIf gitdir supplies the personal
        # one only inside a repo. The check must not read the global value.
        import tempfile

        body = self._section("# 10. Git identity", "# 11. Ghostty")
        with tempfile.TemporaryDirectory() as home:
            h = pathlib.Path(home)
            (h / "Programming/Personal").mkdir(parents=True)
            (h / "personal.gitconfig").write_text("[user]\n  email = me@example.com\n")
            (h / ".gitconfig").write_text(
                "[user]\n  email = me@work.example\n"
                '[includeIf "gitdir:~/Programming/Personal/"]\n'
                f"  path = {h}/personal.gitconfig\n"
            )
            script = (
                'ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; fail(){ echo "FAIL $*"; }\n'
                + body
            )
            env = {
                "HOME": home,
                "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            }
            out = subprocess.run(
                ["bash", "-c", script],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertIn(
                "OK git identity in ~/Programming/Personal: me@example.com", out
            )
            self.assertEqual(list((h / "Programming/Personal").iterdir()), [])

    def test_update_log_judges_only_the_last_run(self) -> None:
        import tempfile

        body = self._section(
            'if [ -f "$LOG" ]; then\n  # The log', "# 10. Git identity"
        )
        body = body[: body.index("\nfi\n") + 4]
        with tempfile.TemporaryDirectory() as d:
            log = pathlib.Path(d) / "update.log"
            log.write_text(
                "=== dotfiles-auto-update 2026-12-16T17:07:10Z Darwin/arm64 ===\n"
                "Error: No Brewfile found\n"
                "auto-update: failed (1): brew bundle check --global\n"
                "=== dotfiles-auto-update 2026-12-17T09:00:00Z Darwin/arm64 ===\n"
                "all good\n"
                "=== dotfiles-auto-update 2026-12-17T10:00:00Z Darwin/arm64 ===\n"
                "auto-update: last run 2026-12-17T09:00:00Z is fresh, skipping\n"
            )
            script = (
                'ok(){ echo "OK $*"; }; warn(){ echo "WARN $*"; }; say(){ echo "$*"; }; note(){ echo "NOTE $*"; }\n'
                f'LOG="{log}"\n'
            )
            for last, bad in (
                ("2026-12-17T09:00:00Z", False),
                ("2026-12-16T17:07:10Z", True),
            ):
                out = subprocess.run(
                    ["bash", "-c", script + f'LAST="{last}"\n' + body],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout
                if bad:
                    self.assertIn("No Brewfile found", out)
                    self.assertIn("dotfiles-auto-update --force", out)
                else:
                    self.assertIn("OK update log clean", out)
                    self.assertNotIn("Brewfile", out)

    def test_failed_chezmoi_status_is_not_reported_clean(self) -> None:
        body = self._section(
            "if command -v chezmoi &>/dev/null; then\n  # Empty",
            '  else\n    say "-- drift details:"',
        )
        self.assertIn("chezmoi status failed", body)
        self.assertIn("dotfiles-init", body)
        self.assertLess(
            body.index("chezmoi status failed"), body.index('ok "chezmoi status clean"')
        )

    def test_editor_keybinding_rows_name_grok_build_and_zed(self) -> None:
        # Grok Build keeps Cursor's folder but the row says Grok Build.
        self.assertIn('IDE_APPS=("VS Code|Code" "Grok Build|Cursor")', self.TEXT)
        self.assertIn('ok "$label keybindings deployed"', self.TEXT)
        self.assertNotIn('ok "$app keybindings deployed"', self.TEXT)
        # Zed's keymap is a chezmoi file, checked only when Zed is installed.
        self.assertIn("$HOME/.config/zed/keymap.json", self.TEXT)
        self.assertIn('ok "Zed keybindings deployed"', self.TEXT)

    def test_scheduler_enables_itself(self) -> None:
        # No prompt, no flag: a missing scheduler is converged on the spot.
        self.assertIn("fix_scheduler", self.TEXT)
        self.assertIn("launchd job could not be enabled", self.TEXT)

    def test_evaluates_update_logs(self) -> None:
        for marker in (
            "dotfiles-update.log",
            "last_run=",
            "drift detected",
            "NOT opening a PR",
            "stale",
        ):
            self.assertIn(marker, self.TEXT, f"doctor ignores log evidence: {marker}")

    def test_failures_name_owner_module(self) -> None:
        self.assertIn("run_once_before_00-bootstrap", self.TEXT)
        self.assertIn("run_once_after_40-enable-schedulers", self.TEXT)

    def test_exit_code_contract(self) -> None:
        self.assertIn('[ "$fails" -eq 0 ]', self.TEXT)

    def test_severity_levels(self) -> None:
        self.assertIn("[ok]", self.TEXT)
        self.assertIn("[warn]", self.TEXT)
        self.assertIn("[fail]", self.TEXT)

    def test_covers_all_setup_areas(self) -> None:
        for area in (
            "profile",
            "chezmoi",
            "manifests",
            "mise",
            ".zshrc",
            "ghostty",
            "keybindings",
            "skills",
            "rules",
            "launchd",
            "update.status",
            "git identity",
            "gh",
        ):
            self.assertIn(area, self.TEXT, f"doctor missing area: {area}")

    def test_profile_line_shows_is_work_and_personal_email(self) -> None:
        self.assertIn("is_work/personal_email", self.TEXT)
        self.assertNotIn("install_intellij", self.TEXT)

    def test_profile_survives_old_configs(self) -> None:
        # Older configs lack newer keys; detection must degrade
        # to unknown instead of erroring (no execute-template missingkey).
        self.assertIn("unknown", self.TEXT)
        self.assertNotIn("execute-template", self.code_text())


class InitScriptTest(unittest.TestCase):
    TEXT = read("dot_local/bin/executable_dotfiles-init")

    def test_echoes_answers_and_prints_summary(self) -> None:
        self.assertIn("read -e -i", self.TEXT)
        self.assertIn("== summary ==", self.TEXT)
        self.assertIn("Machine profile:", self.TEXT)
        self.assertIn("Personal email:", self.TEXT)
        self.assertIn("already up to date", self.TEXT)
        self.assertNotIn("install_intellij", self.TEXT)

    def test_prompts_in_order(self) -> None:
        order = [
            'read_choice "Machine profile"',
            'read_line "Your name"',
            'read_line "Personal git email (~/Programming/Personal)"',
            'read_line "Work git email (~/Programming/Work)"',
        ]
        positions = [self.TEXT.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))

    def test_work_email_only_asked_on_work(self) -> None:
        gate = self.TEXT.index('if [ "$profile" = "work" ]; then')
        self.assertGreater(self.TEXT.index("Work git email"), gate)

    def test_prefills_chezmoi_prompts_no_bubble_tea(self) -> None:
        # Pre-filled flags + --no-tty: chezmoi must not open its TTY UI.
        self.assertIn("--no-tty", self.TEXT)
        self.assertIn("--prompt ", self.TEXT)  # re-ask the *Once prompts
        self.assertIn('--promptString "Your name=', self.TEXT)
        self.assertIn(
            '--promptString "Personal git email (~/Programming/Personal)=', self.TEXT
        )
        self.assertIn('--promptString "Work git email (~/Programming/Work)=', self.TEXT)
        self.assertIn('--promptChoice "Machine profile=', self.TEXT)
        self.assertNotIn("IntelliJ", self.TEXT)

    def test_requires_tty(self) -> None:
        self.assertIn("[ ! -t 0 ]", self.TEXT)

    def test_dry_run_flag(self) -> None:
        self.assertIn("--dry-run", self.TEXT)

    def test_accepts_choice_prefixes(self) -> None:
        self.assertIn("match_choice", self.TEXT)
        self.assertIn("unique prefix", self.TEXT)


class HelpScriptTest(unittest.TestCase):
    PATH = REPO / "dot_local/bin/executable_dotfiles-help"

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        import os

        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("bash not available")
        env = {**os.environ, "NO_COLOR": "1"}
        return subprocess.run(
            [bash, str(self.PATH), *args],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )

    def test_short_card_prints(self) -> None:
        proc = self._run("--short")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.strip())
        self.assertIn("dotfiles-help", proc.stdout)

    def test_full_help_is_longer_than_short(self) -> None:
        full = self._run()
        short = self._run("--short")
        self.assertEqual(full.returncode, 0, full.stderr)
        self.assertGreater(len(full.stdout), len(short.stdout))
        for tool in ("rg", "lazygit", "mise"):
            self.assertIn(tool, full.stdout)


if __name__ == "__main__":
    unittest.main()


class GhLoginTest(unittest.TestCase):
    TEXT = read("dot_local/bin/executable_dotfiles-gh-login.tmpl")

    def _login_of(self, stub: str) -> subprocess.CompletedProcess:
        start = self.TEXT.index("login_of() {")
        fn = self.TEXT[start : self.TEXT.index("\n}\n", start) + 3]
        script = f"gh() {{ {stub}; }}\n{fn}\nlogin_of example.com"
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)

    def test_401_body_is_not_an_account(self) -> None:
        # gh prints the API error JSON on stdout for a 401 and exits 1.
        stub = 'echo \'{"message":"Must authenticate to access this API.","status":"401"}\'; return 1'
        res = self._login_of(stub)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout, "")

    def test_error_text_with_zero_exit_is_not_an_account(self) -> None:
        res = self._login_of('echo "HTTP 401: Bad credentials"')
        self.assertEqual(res.stdout, "")

    def test_successful_login_is_returned(self) -> None:
        res = self._login_of("echo sdc224")
        self.assertEqual(res.stdout.strip(), "sdc224")
