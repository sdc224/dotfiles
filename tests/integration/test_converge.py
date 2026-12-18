"""Integration tests: converge work/personal profiles through real chezmoi.

These tests execute the actual repo artifacts (chezmoi rendering, the
dispatcher, dotfiles-sync, dotfiles-auto-update) with stubbed package
managers, so they verify end-to-end behaviour without touching the host.

Matrix intent (see docs/TEST_PLAN.md): CI runs this file on
  macos-latest x {work, personal} and fedora container x {work, personal}.
Locally it exercises the branch matching the current OS; OS-specific
branches are skipped with a clear reason.
"""

import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC

from tests.lib import repo

REPO = repo.REPO_ROOT
CHEZMOI = shutil.which("chezmoi")
IS_DARWIN = platform.system() == "Darwin"
IS_LINUX = platform.system() == "Linux"

PROFILE_CONFIG = {
    "work": '[data]\nprofile = "work"\nname = "IT Work"\nemail = "work@example.com"\n'
    'personal_email = "me@example.com"\nwork_email = "work@example.com"\n'
    "is_work = true\n",
    "personal": '[data]\nprofile = "personal"\nname = "IT Personal"\n'
    'email = "personal@example.com"\npersonal_email = "personal@example.com"\n'
    'work_email = ""\nis_work = false\n',
}


def _config_for(profile: str, tmp: pathlib.Path) -> pathlib.Path:
    config = tmp / f"chezmoi-{profile}.toml"
    config.write_text(PROFILE_CONFIG[profile])
    return config


def _base_env(extra_bin: pathlib.Path) -> dict:
    # Put the CURRENT python first: sync/dispatcher embed `python3`, and a
    # bare /usr/bin/python3 shim may be broken inside CI images.
    py_bin = os.path.dirname(sys.executable)
    return dict(
        os.environ, PATH=f"{extra_bin}{os.pathsep}{py_bin}{os.pathsep}/usr/bin:/bin"
    )


def render_script(profile: str, source_relpath: str) -> str:
    """Render a source-state script template (run_*, not deployed to HOME)."""
    if CHEZMOI is None:
        raise unittest.SkipTest("chezmoi not available")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-it-"))
    config = _config_for(profile, tmp)
    proc = subprocess.run(
        [
            CHEZMOI,
            "--config",
            str(config),
            "--source",
            str(REPO),
            "execute-template",
            "--file",
            source_relpath,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(REPO),
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"execute-template {source_relpath} ({profile}): {proc.stderr}"
        )
    return proc.stdout


def render(profile: str, home_target: str) -> str:
    """Render a destination path through real chezmoi for a profile."""
    if CHEZMOI is None:
        raise unittest.SkipTest("chezmoi not available")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-it-"))
    home = tmp / "home"
    home.mkdir()
    config = _config_for(profile, tmp)
    proc = subprocess.run(
        [
            CHEZMOI,
            "--config",
            str(config),
            "--source",
            str(REPO),
            "--destination",
            str(home),
            "cat",
            str(home / home_target.lstrip("/")),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"chezmoi cat {home_target} ({profile}): {proc.stderr}")
    return proc.stdout


def write_stub(bin_dir: pathlib.Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/usr/bin/env bash\n" + body + "\n")
    path.chmod(0o755)


class ChezmoiWorkProfileTest(unittest.TestCase):
    """Work assumptions rendered through real chezmoi (both profiles)."""

    def test_mise_kubectl_work_only(self) -> None:
        self.assertIn("kubectl", render("work", ".config/mise/config.toml"))
        self.assertNotIn("kubectl", render("personal", ".config/mise/config.toml"))

    def test_git_credential_helper_per_machine_host(self) -> None:
        # Work machine: gh credentials for the enterprise host only (the
        # default host is derived even for configs without work_github_host).
        work = render("work", ".gitconfig")
        self.assertIn('[credential "https://github.intuit.com"]', work)
        self.assertNotIn('[credential "https://github.com"]', work)
        personal = render("personal", ".gitconfig")
        self.assertIn('[credential "https://github.com"]', personal)
        self.assertNotIn("github.intuit.com", personal)

    def test_folder_credentials_isolated(self) -> None:
        p = render("work", ".config/git/personal.gitconfig")
        self.assertIn("username = sdc224", p)  # default from .chezmoidata.toml
        self.assertIn('[credential "https://github.intuit.com"]\n    helper =\n', p)
        w = render("work", ".config/git/work.gitconfig")
        self.assertIn('[credential "https://github.com"]\n    helper =\n', w)

    def test_zshrc_podman_env_on_apple_silicon_only(self) -> None:
        apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
        for profile in ("work", "personal"):
            text = render(profile, ".zshrc")
            self.assertNotIn("RANCHER DESKTOP", text)
            self.assertEqual("podman-machine-default-api.sock" in text, apple_silicon)

    def test_containers_conf_points_at_mise_helpers(self) -> None:
        if not (sys.platform == "darwin" and platform.machine() == "arm64"):
            self.skipTest("Podman machine config is Apple Silicon only")
        text = render("work", ".config/containers/containers.conf")
        self.assertIn("github-containers-gvisor-tap-vsock/latest", text)
        self.assertIn("github-crc-org-vfkit/latest", text)
        self.assertIn('provider = "applehv"', text)

    def test_gitconfig_per_folder_identity(self) -> None:
        work = render("work", ".gitconfig")
        personal = render("personal", ".gitconfig")
        for out in (work, personal):
            self.assertIn('[includeIf "gitdir:~/Programming/Personal/"]', out)
            self.assertIn("~/.config/git/personal.gitconfig", out)
        # Work include only when a work email was given (work profile).
        self.assertIn('[includeIf "gitdir:~/Programming/Work/"]', work)
        self.assertNotIn('[includeIf "gitdir:~/Programming/Work/"]', personal)

    def test_personal_gitconfig_uses_personal_email(self) -> None:
        out = render("work", ".config/git/personal.gitconfig")
        self.assertIn("me@example.com", out)
        self.assertNotIn("work@example.com", out)

    def test_dispatcher_overlay_per_profile(self) -> None:
        work = render_script("work", "run_after_10-install-packages.sh.tmpl")
        personal = render_script("personal", "run_after_10-install-packages.sh.tmpl")
        self.assertIn('OVERLAY="$SRC_DIR/work.toml"', work)
        self.assertIn('OVERLAY="$SRC_DIR/personal.toml"', personal)

    def test_ide_keys_deploys_to_all_editors_without_intellij(self) -> None:
        for profile in ("work", "personal"):
            out = render_script(profile, "run_onchange_after_30-ide-keys.sh.tmpl")
            for app in ("VS Code|Code", "Grok Build|Cursor"):
                self.assertIn(f'"{app}"', out, f"{profile}: {app}")
            agy = 'APPS+=("Antigravity IDE|Antigravity IDE" "Antigravity|Antigravity")'
            if profile == "work":
                self.assertNotIn(agy, out)
            else:
                self.assertIn(agy, out)
            self.assertNotIn("Windsurf", out)
            self.assertNotIn("IntelliJ", out)
            self.assertNotIn("DarculaCopy", out)

    def test_init_template_renders_new_data_keys(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-init-"))
        base = [
            CHEZMOI,
            "--config",
            str(tmp / "c.toml"),
            "--source",
            str(REPO),
            "execute-template",
            "--init",
            "--no-tty",
            "--promptString",
            "Your name=Zed Tester",
            "--promptString",
            "Personal git email (~/Programming/Personal)=me@example.com",
            "--file",
            ".chezmoi.toml.tmpl",
        ]
        work = subprocess.run(
            [
                *base[:8],
                "--promptChoice",
                "Machine profile=work",
                "--promptString",
                "Work git email (~/Programming/Work)=w@example.com",
                *base[8:],
            ],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(REPO),
        )
        self.assertEqual(work.returncode, 0, work.stderr)
        for line in (
            'profile = "work"',
            "is_work = true",
            'name = "Zed Tester"',
            'email = "w@example.com"',
            'personal_email = "me@example.com"',
            'work_email = "w@example.com"',
        ):
            self.assertIn(line, work.stdout)
        personal = subprocess.run(
            [*base[:8], "--promptChoice", "Machine profile=personal", *base[8:]],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(REPO),
        )
        self.assertEqual(personal.returncode, 0, personal.stderr)
        for line in (
            'profile = "personal"',
            "is_work = false",
            'email = "me@example.com"',
            'work_email = ""',
        ):
            self.assertIn(line, personal.stdout)

    def test_skills_script_targets_ide_for_host_os(self) -> None:
        expected = (
            (".gemini/config/skills", ".gemini/antigravity/skills")
            if IS_LINUX
            else (".cursor/skills", ".claude/skills")
        )
        for profile in ("work", "personal"):
            out = render_script(profile, "run_onchange_after_35-skills.sh.tmpl")
            for target in expected:
                self.assertIn(target, out, f"{profile}: missing {target}")
            unexpected = (
                '"$HOME/.cursor/skills"'
                if IS_LINUX
                else '"$HOME/.gemini/config/skills"'
            )
            self.assertNotIn(unexpected, out)
            self.assertIn("vcode-sdlc-", out)
            self.assertIn("k8s-mysql", out)

    def test_rules_gated_per_profile(self) -> None:
        work = render_script("work", "run_onchange_after_36-rules.sh.tmpl")
        personal = render_script("personal", "run_onchange_after_36-rules.sh.tmpl")
        self.assertIn('ACTIVE_RULE="commit-pr-jira"', work)
        self.assertIn('ACTIVE_RULE="personal-commits"', personal)
        for out in (work, personal):
            if IS_LINUX:
                self.assertIn(".gemini/GEMINI.md", out)
                self.assertNotIn(".cursor/rules", out)
            else:
                self.assertIn(".cursor/rules", out)
                self.assertIn(".claude/commands", out)
                self.assertNotIn(".gemini/", out)
            self.assertIn("dotfiles-rules:start", out)

    def test_launchd_plist_renders_home(self) -> None:
        # Library/ is chezmoiignored on non-darwin; exercise managed cat on
        # macOS and template expansion everywhere else.
        if IS_DARWIN:
            out = render("work", "Library/LaunchAgents/com.dotfiles.update.plist")
        else:
            out = render_script(
                "work", "Library/LaunchAgents/com.dotfiles.update.plist.tmpl"
            )
        self.assertIn("dotfiles-auto-update", out)
        self.assertNotIn("{{", out)


class DispatcherExecutionTest(unittest.TestCase):
    """Execute the RENDERED dispatcher with logging stub package managers."""

    def _run_dispatcher(
        self,
        profile: str,
        *,
        brew_stub: str | None = None,
        brew_in_home: bool = False,
        home_setup=None,
        rpm_stub: str | None = None,
    ) -> tuple[str, pathlib.Path, subprocess.CompletedProcess]:
        """Run the dispatcher in a fake HOME. Returns (calls log, home, proc).

        The dispatcher uses a `brew` already on PATH (here: the stub), so the
        mode is `system`. With brew_in_home the stub lives at
        $HOME/.homebrew/bin/brew (first on PATH), which selects `user` mode.
        """
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-disp-"))
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        home = tmp / "home"
        home.mkdir()
        log = tmp / "calls.log"
        brew_body = brew_stub or f'echo "brew $*" >> "{log}"\nexit 0'
        if brew_in_home:
            brew_dir = home / ".homebrew/bin"
            brew_dir.mkdir(parents=True)
            write_stub(brew_dir, "brew", brew_body)
        else:
            write_stub(bin_dir, "brew", brew_body)
        write_stub(
            bin_dir,
            "dnf",
            # Never claim docker-ce-stable is enabled so personal profile
            # exercises addrepo (DNF5-safe enabled-repolist check).
            f'echo "dnf $*" >> "{log}"\n'
            'if [[ "$*" == *repolist* ]]; then echo "fedora"; exit 0; fi\n'
            "exit 0",
        )
        write_stub(bin_dir, "flatpak", f'echo "flatpak $*" >> "{log}"\nexit 0')
        write_stub(bin_dir, "systemctl", f'echo "systemctl $*" >> "{log}"\nexit 0')
        write_stub(bin_dir, "rpm", rpm_stub or f'echo "rpm $*" >> "{log}"\nexit 0')
        write_stub(bin_dir, "sudo", 'exec "$@"')
        if home_setup:
            home_setup(home)
        rendered = render_script(profile, "run_after_10-install-packages.sh.tmpl")
        script = tmp / "dispatcher.sh"
        script.write_text(rendered)
        env = _base_env(bin_dir)
        env["CHEZMOI_SOURCE_DIR"] = str(REPO)
        env["HOME"] = str(home)
        if brew_in_home:
            # A brew on PATH under ~/.homebrew selects the `user` mode, whatever
            # native Homebrew the host has.
            env["PATH"] = f"{home}/.homebrew/bin{os.pathsep}{env['PATH']}"
        env.pop("XDG_STATE_HOME", None)
        proc = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, timeout=120, env=env
        )
        # Package failures never fail the apply.
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = log.read_text() if log.exists() else ""
        return calls, home, proc

    @staticmethod
    def _report(home: pathlib.Path) -> list[list[str]]:
        path = home / ".local/state/dotfiles/report.tsv"
        return [line.split("\t") for line in path.read_text().splitlines()]

    def test_work_dispatches_work_packages(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        calls, home, proc = self._run_dispatcher("work")
        # One brew call per kind: Homebrew downloads them in parallel.
        formula_calls = [c for c in calls.splitlines() if "install --formula" in c]
        self.assertEqual(len(formula_calls), 1, calls)
        for name in ("git", "duti", "mysql"):
            self.assertIn(name, formula_calls[0].split())
        cask_calls = [c for c in calls.splitlines() if "install --cask" in c]
        self.assertEqual(len(cask_calls), 1, calls)
        self.assertIn("podman-desktop", cask_calls[0].split())
        self.assertNotIn("--quiet", calls)  # progress is shown
        # awscli/tealdeer/protobuf/docker moved to mise; removed apps are gone.
        for name in (
            "awscli",
            "tealdeer",
            "protobuf",
            "jetbrains-toolbox",
            "intellij-idea",
            "postman",
            "windsurf",
            "devin-desktop",
        ):
            self.assertNotIn(name, calls)
        self.assertIn("brew=system", proc.stdout)
        rows = self._report(home)
        self.assertIn(["ok", "brew", "mysql", "installed"], rows)

    def test_personal_dispatch_does_not_install_work_packages(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        calls, _, _ = self._run_dispatcher("personal")
        self.assertNotIn("mysql", calls)
        self.assertNotIn("awscli", calls)
        self.assertNotIn("jetbrains-toolbox", calls)
        self.assertNotIn("postman", calls)

    def test_existing_unmanaged_cask_app_skips_download(self) -> None:
        if not IS_DARWIN:
            self.skipTest("cask dispatch branch needs macOS")

        def seed(home: pathlib.Path) -> None:
            # An app Homebrew did not install (MDM/DMG): must not be re-downloaded.
            (home / "Applications/Grok Build.app").mkdir(parents=True)

        brew = (
            'echo "brew $*" >> "$HOME/../calls.log"\n'
            'if [ "$1 $2" = "list --cask" ]; then exit 1; fi\nexit 0'
        )
        calls, home, _ = self._run_dispatcher(
            "personal", brew_stub=brew, home_setup=seed
        )
        for line in calls.splitlines():
            if "install --cask" in line:
                self.assertNotIn("grok-build-app", line.split())
        self.assertIn(
            ["ok", "cask", "grok-build-app", "already installed outside Homebrew"],
            self._report(home),
        )

    def test_user_mode_installs_casks_to_user_applications_and_skips_formulae(
        self,
    ) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        # Stub at ~/.homebrew/bin/brew => BREW_MODE=user.
        calls, home, proc = self._run_dispatcher("work", brew_in_home=True)
        self.assertIn("brew=user", proc.stdout)
        self.assertNotIn("install --formula", calls)  # formulae skipped
        rows = self._report(home)
        skipped = {r[2] for r in rows if r[0] == "skipped" and r[1] == "brew"}
        self.assertEqual(skipped, {"git", "duti", "mysql"})
        for line in calls.splitlines():
            if "install --cask" in line:
                self.assertIn(f"--appdir={home}/Applications", line)

    def test_package_failure_is_recorded_and_exit_zero(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        brew = (
            'if [ "$1" = install ]; then echo "Error: boom for $*" >&2; exit 1; fi\n'
            "exit 0"
        )
        _, home, proc = self._run_dispatcher("work", brew_stub=brew)
        failed = [r for r in self._report(home) if r[0] == "failed"]
        self.assertTrue(failed, "failures must be recorded in report.tsv")
        self.assertIn("boom", failed[0][3])
        self.assertIn("failed", proc.stderr)

    def test_batch_failure_retries_each_missing_package_alone(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        # The batch fails; podman-desktop alone keeps failing, the rest install alone.
        brew = (
            'echo "brew $*" >> "$HOME/../calls.log"\n'
            'if [ "$1" = install ]; then\n'
            '  if [ "$#" -gt 3 ]; then echo "Error: batch broke" >&2; exit 1; fi\n'
            '  case "$*" in *" podman-desktop"*) echo "Error: podman-desktop download failed" >&2; exit 1 ;; esac\n'
            "fi\nexit 0"
        )
        calls, home, proc = self._run_dispatcher("personal", brew_stub=brew)
        rows = self._report(home)
        self.assertIn(["ok", "cask", "font-meslo-lg-nerd-font", "installed"], rows)
        failed = {r[2]: r[3] for r in rows if r[0] == "failed"}
        self.assertEqual(set(failed), {"podman-desktop"})
        self.assertIn("podman-desktop download failed", failed["podman-desktop"])
        self.assertIn("brew install --cask podman-desktop", calls)
        self.assertIn("batch broke", proc.stdout)  # batch output is shown live

    def test_installed_packages_go_to_the_ledger_and_journal(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        # After the batch, `brew list` shows what got installed.
        brew = (
            'echo "brew $*" >> "$HOME/../calls.log"\n'
            'if [ "$1 $2" = "list --formula" ] && [ -f "$HOME/../done" ]; then printf "git\\nduti\\n"; fi\n'
            'if [ "$1" = install ]; then touch "$HOME/../done"; fi\nexit 0'
        )
        _, home, _ = self._run_dispatcher("personal", brew_stub=brew)
        state = home / ".local/state/dotfiles"
        ledger = (state / "ledger.tsv").read_text().splitlines()
        self.assertIn("formula\tgit\t", ledger)
        self.assertIn("formula\tduti\t", ledger)
        journal = (state / "journal").read_text()
        self.assertIn("\tstart\tpackages: brew git duti", journal)
        self.assertIn("\tdone\tpackages: brew git duti", journal)

    def test_slow_download_prints_progress_and_stall(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        # A download that never grows: progress lines, then a stall warning.
        brew = (
            'cache="$HOME/../cache"\n'
            'if [ "$1" = --cache ]; then echo "$cache"; exit 0; fi\n'
            'if [ "$1" = install ]; then mkdir -p "$cache/downloads"\n'
            '  head -c 2097152 /dev/zero > "$cache/downloads/abc--Big.zip.incomplete"\n'
            "  sleep 4; fi\nexit 0"
        )
        os.environ["DOTFILES_TICK"] = "1"
        os.environ["DOTFILES_STALL"] = "2"
        try:
            _, _, proc = self._run_dispatcher("personal", brew_stub=brew)
        finally:
            os.environ.pop("DOTFILES_TICK")
            os.environ.pop("DOTFILES_STALL")
        self.assertIn("downloading Big.zip: 2 MB", proc.stdout)
        self.assertIn("no bytes for", proc.stdout)

    def test_brew_skips_auto_update_per_call(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        brew = (
            'echo "brew $* NAU=${HOMEBREW_NO_AUTO_UPDATE:-} DC=${HOMEBREW_DOWNLOAD_CONCURRENCY:-}" '
            '>> "$HOME/../calls.log"\nexit 0'
        )
        calls, _, _ = self._run_dispatcher("personal", brew_stub=brew)
        installs = [c for c in calls.splitlines() if " install " in f" {c} "]
        self.assertTrue(installs)
        for line in installs:
            self.assertIn("NAU=1 DC=auto", line)

    def test_no_brew_records_manual_rows(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/cask dispatch branch needs macOS")
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        if (
            pathlib.Path("/opt/homebrew/bin/brew").exists()
            or pathlib.Path("/usr/local/bin/brew").exists()
        ):
            self.skipTest("a native Homebrew exists on this host")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-disp-nobrew-"))
        home = tmp / "home"
        home.mkdir()
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        script = tmp / "dispatcher.sh"
        script.write_text(
            render_script("work", "run_after_10-install-packages.sh.tmpl")
        )
        env = _base_env(bin_dir)
        env.update(CHEZMOI_SOURCE_DIR=str(REPO), HOME=str(home))
        proc = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, timeout=120, env=env
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("brew=none", proc.stdout)
        rows = [
            line.split("\t")
            for line in (home / ".local/state/dotfiles/report.tsv")
            .read_text()
            .splitlines()
        ]
        self.assertTrue(any(r[0] == "manual" and r[2] == "mysql" for r in rows))

    # rpm stub: Docker packages missing, everything else installed.
    RPM_DOCKER_MISSING = 'case "$2" in docker-*|containerd.io) exit 1 ;; esac\nexit 0'

    def test_fedora_dispatches_dnf_packages(self) -> None:
        if not IS_LINUX:
            self.skipTest("dnf/flatpak dispatch branch needs Linux")
        calls, _, _ = self._run_dispatcher("personal", rpm_stub=self.RPM_DOCKER_MISSING)
        # Present packages are not reinstalled; missing Docker ones are,
        # from Docker's repo, which is added first.
        self.assertNotIn("install -y --disablerepo=fedora-cisco-openh264 neovim", calls)
        self.assertIn("dnf config-manager addrepo --overwrite --from-repofile", calls)
        self.assertIn("dnf install -y docker-ce", calls)
        if pathlib.Path("/run/systemd/system").is_dir():
            self.assertIn("systemctl enable --now docker.service", calls)
        self.assertNotIn("flatpak install", calls)  # personal has no flatpaks

    def test_fedora_docker_present_skips_repo(self) -> None:
        if not IS_LINUX:
            self.skipTest("dnf/flatpak dispatch branch needs Linux")
        calls, _, _ = self._run_dispatcher("personal")  # rpm: all present
        self.assertNotIn("addrepo", calls)
        self.assertNotIn("dnf install", calls)
        self.assertNotIn("systemctl", calls)


class SkillsExecutionTest(unittest.TestCase):
    """Execute the RENDERED skills script against a fake HOME."""

    def _run_skills(
        self, fake_home: pathlib.Path, *, extra_env: dict | None = None
    ) -> subprocess.CompletedProcess:
        rendered = render_script("work", "run_onchange_after_35-skills.sh.tmpl")
        script = fake_home / "skills.sh"
        script.write_text(rendered)
        # Empty stub dir first on PATH: the script must resolve python-free
        # POSIX tools only, and /usr/bin/python3 on macOS is an xcrun shim
        # that must never shadow the test python.
        bin_dir = fake_home / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        env = _base_env(bin_dir)
        env["HOME"] = str(fake_home)
        env["CHEZMOI_SOURCE_DIR"] = str(REPO)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

    def test_links_personal_skills_into_ide_for_host_os(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-skills-"))
        home = tmp / "home"
        store = home / ".config/skills/split"
        (store / "scripts").mkdir(parents=True)
        (store / "SKILL.md").write_text("---\nname: split\n---\n# split\n")
        proc = self._run_skills(home)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        destinations = (
            (".gemini/config/skills/split", ".gemini/antigravity/skills/split")
            if IS_LINUX
            else (".cursor/skills/split", ".claude/skills/split")
        )
        for dest in destinations:
            link = home / dest
            self.assertTrue(link.is_symlink(), f"not a symlink: {dest}")
            self.assertEqual(
                link.resolve(),
                store.resolve(),
                f"wrong target: {dest}",
            )

    def test_work_skills_and_stale_links(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-skills-"))
        home = tmp / "home"
        store = home / ".config/skills/split"
        store.mkdir(parents=True)
        (store / "SKILL.md").write_text("---\nname: split\n---\n")
        # Work-owned entries the script must never touch.
        intuit_target = tmp / "intuit-sql-skill"
        intuit_target.mkdir()
        cursor_skills = home / ".cursor/skills"
        cursor_skills.mkdir(parents=True)
        (cursor_skills / "k8s-mysql").symlink_to(intuit_target)
        (cursor_skills / "vcode-sdlc-build").mkdir()
        # Stale dotfiles-managed symlink pruned; user file kept as backup.
        (cursor_skills / "old-skill").symlink_to(home / ".config/skills/old-skill")
        (cursor_skills / "split").mkdir()
        (cursor_skills / "split" / "notes.txt").write_text("mine\n")
        proc = self._run_skills(
            home, extra_env={"SKILL_TARGETS": str(home / ".cursor/skills")}
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            (cursor_skills / "k8s-mysql").resolve(), intuit_target.resolve()
        )
        self.assertTrue((cursor_skills / "vcode-sdlc-build").is_dir())
        self.assertFalse((cursor_skills / "vcode-sdlc-build").is_symlink())
        self.assertFalse((cursor_skills / "old-skill").exists())
        backups = list(cursor_skills.glob("split.backup.*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue((cursor_skills / "split").is_symlink())

    def test_future_ide_via_extra_targets(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-skills-"))
        home = tmp / "home"
        store = home / ".config/skills/split"
        store.mkdir(parents=True)
        (store / "SKILL.md").write_text("---\nname: split\n---\n")
        proc = self._run_skills(
            home, extra_env={"SKILL_TARGETS_EXTRA": str(home / ".future/skills")}
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((home / ".future/skills/split").is_symlink())


class RulesExecutionTest(unittest.TestCase):
    """Execute the RENDERED rules scripts against a fake HOME."""

    def _run_rules(
        self, profile: str, fake_home: pathlib.Path
    ) -> subprocess.CompletedProcess:
        rendered = render_script(profile, "run_onchange_after_36-rules.sh.tmpl")
        script = fake_home / f"rules-{profile}.sh"
        script.write_text(rendered)
        # Empty stub dir first on PATH so the script's `python3` resolves
        # to the test interpreter, never macOS's xcrun /usr/bin/python3 shim.
        bin_dir = fake_home / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        env = _base_env(bin_dir)
        env["HOME"] = str(fake_home)
        env["CHEZMOI_SOURCE_DIR"] = str(REPO)
        return subprocess.run(
            ["bash", str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

    def test_work_profile_deploys_jira_rule_everywhere(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-rules-"))
        home = tmp / "home"
        (home / ".claude/CLAUDE.md").parent.mkdir(parents=True)
        (home / ".claude/CLAUDE.md").write_text(
            "# Global preferences\n\n## Git\n- Never add trailers.\n"
        )
        proc = self._run_rules("work", home)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if IS_LINUX:
            gemini_global = home / ".gemini/GEMINI.md"
            self.assertIn("dotfiles-rules:start", gemini_global.read_text())
            self.assertIn("DXS", gemini_global.read_text())
            return
        mdc = home / ".cursor/rules/commit-pr-jira.mdc"
        self.assertTrue(mdc.is_file())
        self.assertIn("DXS", mdc.read_text())
        cmd = home / ".claude/commands/commit-pr-jira.md"
        self.assertTrue(cmd.is_file())
        self.assertNotEqual(cmd.read_text().splitlines()[0], "---")
        self.assertIn("Conventional Commits", cmd.read_text())
        claude_global = home / ".claude/CLAUDE.md"
        self.assertIn("Never add trailers.", claude_global.read_text())
        self.assertIn("dotfiles-rules:start", claude_global.read_text())
        self.assertIn("DXS", claude_global.read_text())
        self.assertFalse((home / ".gemini").exists())
        self.assertFalse((home / ".cursor/rules/personal-commits.mdc").exists())

    def test_personal_profile_swaps_rule_and_cleans_work(self) -> None:
        if CHEZMOI is None:
            self.skipTest("chezmoi not available")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-rules-"))
        home = tmp / "home"
        home.mkdir(parents=True)
        proc = self._run_rules("work", home)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self._run_rules("personal", home)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if IS_LINUX:
            gemini_global = (home / ".gemini/GEMINI.md").read_text()
            self.assertIn("No Jira key", gemini_global)
            self.assertNotIn("DXS", gemini_global)
            return
        self.assertTrue((home / ".cursor/rules/personal-commits.mdc").is_file())
        self.assertFalse((home / ".cursor/rules/commit-pr-jira.mdc").exists())
        self.assertFalse((home / ".claude/commands/commit-pr-jira.md").exists())
        claude_global = (home / ".claude/CLAUDE.md").read_text()
        self.assertIn("No Jira key", claude_global)
        self.assertNotIn("DXS", claude_global)
        # Idempotent: second run changes nothing, no backups pile up.
        proc = self._run_rules("personal", home)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(list(home.rglob("*.backup.*")), [])


class SyncCheckTest(unittest.TestCase):
    """Run the real dotfiles-sync --check (drift engine) with stubbed hosts."""

    SHARED_CASKS = (
        "ghostty visual-studio-code grok-build-app "
        "font-jetbrains-mono-nerd-font "
        "font-meslo-lg-nerd-font podman-desktop"
    )

    def _run_sync(
        self, *, extra_brew: str = "", extra_flatpak: str = "", report: str = ""
    ) -> subprocess.CompletedProcess:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-sync-"))
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        home = tmp / "home"
        home.mkdir()
        if report:
            state = home / ".local/state/dotfiles"
            state.mkdir(parents=True)
            (state / "report.tsv").write_text(report)
        write_stub(
            bin_dir,
            "chezmoi",
            'if [ "$1" = "source-path" ]; then echo "$CHEZMOI_SOURCE_DIR"; exit 0; fi\n'
            'if [ "$1" = "data" ]; then echo \'{"profile": "work"}\'; exit 0; fi\n'
            "exit 0",
        )
        casks = self.SHARED_CASKS.replace(" ", "\\n")
        brews = "git\\nduti\\nmysql" + extra_brew.replace("\n", "\\n")
        write_stub(
            bin_dir,
            "brew",
            f'if [ "$1" = "leaves" ]; then printf "{brews}\\n"; exit 0; fi\n'
            f'if [ "$1 $2" = "list --cask" ]; then printf "{casks}\\n"; exit 0; fi\n'
            "exit 0",
        )
        write_stub(
            bin_dir,
            "flatpak",
            'if [ "$1" = "list" ]; then printf "Application\\n'
            f'{extra_flatpak.lstrip()}"; exit 0; fi\nexit 0',
        )
        write_stub(bin_dir, "rpm", "exit 0")
        write_stub(
            bin_dir, "mise", 'if [ "$1" = "ls" ]; then echo "{}"; exit 0; fi\nexit 0'
        )
        env = _base_env(bin_dir)
        env["CHEZMOI_SOURCE_DIR"] = str(REPO)
        env["HOME"] = str(home)
        env["DOTFILES_PROFILE"] = "work"
        env.pop("XDG_STATE_HOME", None)
        return subprocess.run(
            ["bash", str(REPO / "dot_local/bin/executable_dotfiles-sync"), "--check"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )

    def test_clean_machine_reports_no_drift(self) -> None:
        if not (IS_DARWIN or IS_LINUX):
            self.skipTest("unsupported OS for drift test")
        proc = self._run_sync()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("no drift detected", proc.stdout)

    def test_extra_package_reports_drift(self) -> None:
        if IS_DARWIN:
            proc = self._run_sync(extra_brew="\nhand-brewed-pkg")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("EXTRA-BREW:", proc.stdout)
            self.assertIn("hand-brewed-pkg", proc.stdout)
        elif IS_LINUX:
            proc = self._run_sync(extra_flatpak="\ncom.example.HandInstalled")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("EXTRA-FLATPAK:", proc.stdout)
            self.assertIn("com.example.HandInstalled", proc.stdout)
        else:
            self.skipTest("unsupported OS for drift test")

    def test_recorded_apply_failure_is_drift(self) -> None:
        if not (IS_DARWIN or IS_LINUX):
            self.skipTest("unsupported OS for drift test")
        proc = self._run_sync(
            report="failed\tmise\tgo@1.99\tmise ERROR failed to install go@1.99\n"
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("go@1.99", proc.stdout)


class AutoUpdateTest(unittest.TestCase):
    """Run the real auto-update with stubs: staleness guard + status file."""

    def _run_auto_update(
        self,
        args: list[str],
        status_body: str | None,
        *,
        stub_bodies: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess, pathlib.Path]:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-auto-"))
        fake_home = tmp / "home"
        (fake_home / ".local/share").mkdir(parents=True)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name in ("brew", "mise", "flatpak", "dnf", "osascript", "notify-send"):
            write_stub(bin_dir, name, "exit 0")
        write_stub(bin_dir, "dotfiles-sync", "echo sync-check-ok\nexit 0")
        for name, body in (stub_bodies or {}).items():
            write_stub(bin_dir, name, body)
        if status_body is not None:
            (fake_home / ".local/share/dotfiles-update.status").write_text(status_body)
        env = _base_env(bin_dir)
        env["HOME"] = str(fake_home)
        proc = subprocess.run(
            [
                "bash",
                str(REPO / "dot_local/bin/executable_dotfiles-auto-update"),
                *args,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        return proc, fake_home

    def test_fresh_status_skips_without_force(self) -> None:
        from datetime import datetime

        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        proc, home = self._run_auto_update(
            [], f"last_run={now}\nresult=ok\ndrift=clean\n"
        )
        self.assertEqual(proc.returncode, 0)
        # NOTE: auto-update redirects all output to the log file
        # (exec >>"$LOG"), so assert on the log, not stdout.
        log = (home / ".local/share/dotfiles-update.log").read_text()
        self.assertIn("fresh", log)

    def test_force_runs_and_writes_clean_status(self) -> None:
        proc, home = self._run_auto_update(["--force"], None)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        status = (home / ".local/share/dotfiles-update.status").read_text()
        self.assertIn("result=ok", status)
        self.assertIn("drift=clean", status)
        self.assertTrue((home / ".local/share/dotfiles-update.log").exists())

    def test_brew_update_failure_skips_upgrade_and_continues_mise(self) -> None:
        proc, home = self._run_auto_update(
            ["--force"],
            None,
            stub_bodies={
                "uname": "echo Darwin",
                "brew": 'echo "brew $*" >> "$HOME/calls"\n'
                'if [ "$1" = update ]; then exit 7; fi\nexit 0',
                "mise": 'echo "mise $*" >> "$HOME/calls"\nexit 0',
            },
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn(
            "result=failed", (home / ".local/share/dotfiles-update.status").read_text()
        )
        calls = (home / "calls").read_text()
        self.assertIn("brew update", calls)
        self.assertNotIn("brew upgrade", calls)
        self.assertIn("mise upgrade --yes", calls)

    def test_brew_upgrade_failure_reports_failure(self) -> None:
        proc, home = self._run_auto_update(
            ["--force"],
            None,
            stub_bodies={
                "uname": "echo Darwin",
                "brew": 'if [ "$1" = upgrade ]; then exit 8; fi\nexit 0',
            },
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn(
            "result=failed", (home / ".local/share/dotfiles-update.status").read_text()
        )

    def test_fresh_failed_status_retries_without_force(self) -> None:
        from datetime import datetime

        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        proc, home = self._run_auto_update(
            [],
            f"last_run={now}\nresult=failed\ndrift=clean\n",
            stub_bodies={"mise": 'echo retry > "$HOME/retried"\nexit 0'},
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((home / "retried").exists())
        self.assertIn(
            "result=ok", (home / ".local/share/dotfiles-update.status").read_text()
        )

    def test_mise_upgrade_failure_reports_failure(self) -> None:
        proc, home = self._run_auto_update(
            ["--force"],
            None,
            stub_bodies={"mise": 'if [ "$1" = upgrade ]; then exit 9; fi\nexit 0'},
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn(
            "result=failed", (home / ".local/share/dotfiles-update.status").read_text()
        )

    def test_dnf_available_updates_are_healthy(self) -> None:
        proc, home = self._run_auto_update(
            ["--force"],
            None,
            stub_bodies={"uname": "echo Linux", "dnf": "exit 100"},
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn(
            "result=ok", (home / ".local/share/dotfiles-update.status").read_text()
        )

    def test_failure_notice_retains_failure_with_drift(self) -> None:
        proc, home = self._run_auto_update(
            ["--force"],
            None,
            stub_bodies={
                "uname": "echo Darwin",
                "brew": 'if [ "$1" = upgrade ]; then exit 8; fi\nexit 0',
                # --check finds drift; --pr opens nothing (no PR URL printed).
                "dotfiles-sync": 'if [ "$1" = --check ]; then exit 1; fi\nexit 0',
                "osascript": 'printf "%s\\n" "$*" > "$HOME/notice"',
                "gh": "exit 1",
                "git": "exit 0",
            },
        )
        self.assertEqual(proc.returncode, 1)
        status = (home / ".local/share/dotfiles-update.status").read_text()
        self.assertIn("result=failed", status)
        self.assertIn("drift=drift-detected", status)
        notice = (home / "notice").read_text().lower()
        self.assertIn("fail", notice)
        self.assertIn("drift", notice)


class DoctorTest(unittest.TestCase):
    """Run the real dotfiles-doctor with stubs + a fake HOME."""

    def _run_doctor(
        self,
        *,
        with_brew: bool = True,
        dirty: bool = False,
        scheduler_loaded: bool = True,
        gh_authed: bool = True,
        status_body: str | None = None,
        log_body: str | None = None,
        stdin: str | None = None,
        ai_shadow: bool = False,
        brew_casks: str = "",
    ) -> tuple[subprocess.CompletedProcess, pathlib.Path]:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-doc-"))
        fake_home = tmp / "home"
        (fake_home / ".config/ghostty").mkdir(parents=True)
        (fake_home / ".config/mise").mkdir(parents=True)
        (fake_home / ".config/chezmoi").mkdir(parents=True)
        (fake_home / "Library/Application Support/Code/User").mkdir(parents=True)
        (fake_home / "Library/LaunchAgents").mkdir(parents=True)
        (fake_home / ".local/share").mkdir(parents=True)
        (fake_home / ".zshrc").write_text("# fake zshrc\n")
        (fake_home / ".config/ghostty/config").write_text("# fake ghostty\n")
        (fake_home / ".config/mise/config.toml").write_text("[tools]\n")
        (fake_home / ".config/chezmoi/chezmoi.toml").write_text(
            '[data]\nprofile = "work"\nname = "IT"\nemail = "it@example.com"\n'
            'personal_email = "me@example.com"\nwork_email = "it@example.com"\n'
            "is_work = true\n"
        )
        (
            fake_home / "Library/Application Support/Code/User/keybindings.json"
        ).write_text("[]\n")
        if status_body is not None:
            (fake_home / ".local/share/dotfiles-update.status").write_text(status_body)
        if log_body is not None:
            (fake_home / ".local/share/dotfiles-update.log").write_text(log_body)
        (fake_home / "Library/LaunchAgents/com.dotfiles.update.plist").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict><key>Label</key>'
            "<string>com.dotfiles.update</string></dict></plist>\n"
        )
        state = tmp / "state"
        state.mkdir()
        if dirty:
            (state / "drift").write_text("M .zshrc\n")
        if scheduler_loaded:
            (state / "scheduler").write_text("loaded\n")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        write_stub(
            bin_dir,
            "chezmoi",
            'if [ "$1" = "status" ]; then cat "$DOCTOR_STATE/drift" 2>/dev/null; exit 0; fi\n'
            'if [ "$1" = "apply" ]; then rm -f "$DOCTOR_STATE/drift"; exit 0; fi\n'
            'if [ "$1" = "--version" ]; then echo "chezmoi version test"; exit 0; fi\nexit 0',
        )
        if ai_shadow:
            # What the Claude Code native installer leaves behind.
            (fake_home / ".local/bin").mkdir(parents=True)
            (fake_home / ".local/bin/claude").symlink_to("../share/claude/versions/9")
        if with_brew:
            write_stub(
                bin_dir,
                "brew",
                f'if [ "$1 $2" = "list --cask" ]; then printf "{brew_casks}"; fi\nexit 0',
            )
        for name in ("mise", "starship", "git"):
            write_stub(bin_dir, name, "exit 0")
        write_stub(bin_dir, "gh", "exit 0" if gh_authed else "exit 1")
        write_stub(
            bin_dir,
            "dotfiles-gh-login",
            "echo '✓ github.com: tester'; exit 0"
            if gh_authed
            else "echo '✗ github.com: not logged in. fix: dotfiles-gh-login'; exit 1",
        )
        # Podman is covered by tests/unit/test_containers.py; here it is ready.
        write_stub(bin_dir, "dotfiles-containers", "echo 'containers: Podman'; exit 0")
        write_stub(
            bin_dir,
            "launchctl",
            # print: success only when the job was previously bootstrapped
            # (or pre-seeded via scheduler_loaded). list kept for older paths.
            'if [ "$1" = "print" ]; then [ -f "$DOCTOR_STATE/scheduler" ] && exit 0; exit 1; fi\n'
            'if [ "$1" = "list" ]; then cat "$DOCTOR_STATE/scheduler" 2>/dev/null && echo com.dotfiles.update; exit 0; fi\n'
            'if [ "$1" = "bootstrap" ]; then echo loaded > "$DOCTOR_STATE/scheduler"; exit 0; fi\n'
            "exit 0",
        )
        env = _base_env(bin_dir)
        env["HOME"] = str(fake_home)
        env["CHEZMOI_SOURCE_DIR"] = str(REPO)
        env["DOCTOR_STATE"] = str(state)
        proc = subprocess.run(
            ["bash", str(REPO / "dot_local/bin/executable_dotfiles-doctor")],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            input=stdin,
        )
        return proc, state

    def test_healthy_machine_exits_zero(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("[ok]", proc.stdout)
        self.assertIn("is_work/personal_email = true/me@example.com", proc.stdout)

    def test_missing_package_manager_fails(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor(with_brew=False)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("[fail]", proc.stdout)

    def test_default_mode_only_reports(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, state = self._run_doctor(dirty=True, scheduler_loaded=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("[warn]", proc.stdout)
        self.assertNotIn("[fixed]", proc.stdout)
        self.assertTrue((state / "drift").exists())

    def test_scheduler_enables_itself(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, state = self._run_doctor(scheduler_loaded=False)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("[fixed]", proc.stdout)
        self.assertTrue((state / "scheduler").exists())

    def test_ai_clis_clean_when_mise_is_the_only_copy(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor(brew_casks="ghostty\\nvisual-studio-code\\n")
        self.assertIn("[ok]   AI CLIs: mise holds the only copy", proc.stdout)

    def test_ai_cli_shadow_copies_warn_with_fix(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor(ai_shadow=True, brew_casks="ghostty\\ncodex\\n")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("shadow mise: ~/.local/bin/claude", proc.stdout)
        self.assertIn("brew uninstall --cask codex", proc.stdout)
        self.assertNotIn("ghostty (fix", proc.stdout)

    def test_gh_auth_is_required(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor(gh_authed=False)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("[fail]", proc.stdout)

    def test_stale_status_and_dirty_log_surface(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        proc, _ = self._run_doctor(
            status_body="last_run=2020-01-01T00:00:00Z\nresult=ok\ndrift=drift-detected\n",
            log_body="=== dotfiles-auto-update ===\nauto-update: drift detected, see log above\n",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("stale", proc.stdout)
        self.assertIn("drift-detected", proc.stdout)
        self.assertIn("log shows problems", proc.stdout)

    def _doctor_on_real_update_log(self, sync_body: str, stubs: dict[str, str]):
        """Let the real auto-update write status + log, then run the real doctor
        on exactly those files (hand-written logs hid a false positive)."""
        proc, home = AutoUpdateTest()._run_auto_update(
            ["--force"], None, stub_bodies={"dotfiles-sync": sync_body, **stubs}
        )
        share = home / ".local/share"
        return proc, self._run_doctor(
            status_body=(share / "dotfiles-update.status").read_text(),
            log_body=(share / "dotfiles-update.log").read_text(),
        )[0]

    @staticmethod
    def _real_sync_line(prefix: str) -> str:
        # Taken from drift.py itself, so a reworded message is still covered.
        src = (REPO / "dot_local/libexec/dotfiles/drift.py").read_text()
        m = re.search(r'say\(f?"(' + re.escape(prefix) + r'[^"]*)"\)', src)
        assert m, f"drift.py no longer prints {prefix!r}"
        return m.group(1)

    def test_real_clean_update_log_reads_clean(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        ok_line = self._real_sync_line("✓ no drift detected")
        upd, doc = self._doctor_on_real_update_log(
            f'echo "{ok_line}"\nexit 0', {"uname": "echo Darwin"}
        )
        self.assertEqual(upd.returncode, 0, upd.stderr)
        self.assertIn("last run reported no drift", doc.stdout)
        self.assertIn("update log clean", doc.stdout)
        self.assertNotIn("log shows problems", doc.stdout)

    def test_real_failed_update_log_surfaces_cause(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        ok_line = self._real_sync_line("✓ no drift detected")
        upd, doc = self._doctor_on_real_update_log(
            f'echo "{ok_line}"\nexit 0',
            {
                "uname": "echo Darwin",
                "brew": 'if [ "$1" = upgrade ]; then\n'
                '  echo "Error: zed: Download failed for zed." >&2; exit 1\nfi\nexit 0',
            },
        )
        self.assertEqual(upd.returncode, 1)
        self.assertIn("log shows problems", doc.stdout)
        self.assertIn("Error: zed: Download failed", doc.stdout)
        self.assertIn("auto-update: failed (1): brew upgrade", doc.stdout)
        self.assertNotIn("no drift detected", doc.stdout.split("log shows problems")[1])

    def test_real_drift_update_log_surfaces_drift(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        upd, doc = self._doctor_on_real_update_log(
            'echo "+ installed by hand, not in any manifest (1):"\nexit 1',
            {"uname": "echo Darwin"},
        )
        self.assertIn("drift=drift-", doc.stdout)
        self.assertIn("log shows problems", doc.stdout)
        self.assertIn("auto-update: drift detected", doc.stdout)

    def test_fresh_status_and_clean_log_pass(self) -> None:
        if not IS_DARWIN:
            self.skipTest("brew/launchctl doctor branch needs macOS")
        from datetime import datetime

        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        proc, _ = self._run_doctor(
            status_body=f"last_run={now}\nresult=ok\ndrift=clean\n",
            log_body="=== dotfiles-auto-update ===\nauto-update: drift check clean\n",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("weekly run fresh", proc.stdout)
        self.assertIn("update log clean", proc.stdout)


if __name__ == "__main__":
    unittest.main()
