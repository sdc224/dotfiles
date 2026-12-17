"""Drift engine (dot_local/libexec/dotfiles/drift.py): manifest edits, deny
list, chezmoi status parsing, probe failures, exit codes."""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[2]
ENGINE = REPO / "dot_local/libexec/dotfiles/drift.py"

spec = importlib.util.spec_from_file_location("drift", ENGINE)
drift = importlib.util.module_from_spec(spec)
sys.modules["drift"] = drift
spec.loader.exec_module(drift)  # type: ignore[union-attr]


def cp(stdout: str = "", rc: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], rc, stdout, stderr)


class AddToTomlTest(unittest.TestCase):
    def _file(self, text: str) -> pathlib.Path:
        d = pathlib.Path(tempfile.mkdtemp())
        p = d / "m.toml"
        p.write_text(text)
        return p

    def test_empty_inline_array(self) -> None:
        p = self._file("[brew]\nformulae = []\n\n[cask]\ncasks = []\n")
        self.assertTrue(drift.add_to_toml(p, "cask", "casks", ["zed"]))
        data = tomllib.loads(p.read_text())
        self.assertEqual(data["cask"]["casks"], ["zed"])
        self.assertEqual(data["brew"]["formulae"], [])

    def test_multiline_array_keeps_comments(self) -> None:
        p = self._file('[dnf]\npackages = [\n  # keep me\n  "git",\n]\n')
        drift.add_to_toml(p, "dnf", "packages", ["htop"])
        text = p.read_text()
        self.assertIn("# keep me", text)
        self.assertEqual(tomllib.loads(text)["dnf"]["packages"], ["git", "htop"])

    def test_missing_section_is_a_no_op(self) -> None:
        p = self._file("[brew]\nformulae = []\n")
        before = p.read_text()
        self.assertFalse(drift.add_to_toml(p, "flatpak", "packages", ["x"]))
        self.assertEqual(p.read_text(), before)

    def test_same_key_in_other_section_untouched(self) -> None:
        p = self._file("[dnf]\npackages = []\n\n[flatpak]\npackages = []\n")
        drift.add_to_toml(p, "flatpak", "packages", ["org.x.App"])
        data = tomllib.loads(p.read_text())
        self.assertEqual(data["dnf"]["packages"], [])
        self.assertEqual(data["flatpak"]["packages"], ["org.x.App"])


class DenyListTest(unittest.TestCase):
    def test_unapproved_apps_listed(self) -> None:
        for name in ("postman", "jetbrains-toolbox"):
            self.assertIn(name, drift.DENY)

    def test_adopt_never_records_denied(self) -> None:
        repo = pathlib.Path(tempfile.mkdtemp())
        (repo / "dot_config/packages").mkdir(parents=True)
        man = repo / "dot_config/packages/personal.toml"
        man.write_text("[brew]\nformulae = []\n\n[cask]\ncasks = []\n")
        d = {
            "repo": str(repo),
            "profile": "personal",
            "files_edited": [],
            "extra": [("cask", "postman"), ("brew", "htop")],
        }
        with mock.patch("builtins.print"):
            changed = drift.adopt(d)
        data = tomllib.loads(man.read_text())
        self.assertEqual(data["cask"]["casks"], [])
        self.assertEqual(data["brew"]["formulae"], ["htop"])
        self.assertEqual(changed, ["dot_config/packages/personal.toml"])


class DockerDesktopDenyTest(unittest.TestCase):
    def test_docker_desktop_cask_denied_but_cli_formula_allowed(self) -> None:
        self.assertTrue(drift.denied("cask", "docker"))
        self.assertTrue(drift.denied("cask", "docker-desktop"))
        self.assertFalse(drift.denied("brew", "docker"))
        self.assertFalse(drift.denied("cask", "podman-desktop"))

    def test_report_lists_docker_desktop_for_removal(self) -> None:
        d = {
            "os": "darwin",
            "repo": "/r",
            "profile": "work",
            "files_edited": [],
            "files_pending": [],
            "missing": [],
            "extra": [("cask", "docker"), ("brew", "docker")],
            "failed": [],
            "notes": [],
            "probe_errors": [],
        }
        lines: list[str] = []
        with mock.patch("builtins.print", side_effect=lines.append):
            drift.print_report(d)
        text = "\n".join(lines)
        blocked = text.split("not approved", 1)[1].split("installed by hand", 1)[0]
        self.assertIn("remove (1)", blocked)
        self.assertIn("brew uninstall --cask docker", blocked)


class RetiredToolsTest(unittest.TestCase):
    def _report(self) -> str:
        d = {
            "os": "darwin",
            "repo": "/r",
            "profile": "work",
            "files_edited": [],
            "files_pending": [],
            "missing": [],
            "extra": [("mise", "zellij"), ("mise", "htop")],
            "failed": [],
            "notes": [],
            "probe_errors": [],
        }
        lines: list[str] = []
        with mock.patch("builtins.print", side_effect=lines.append):
            drift.print_report(d)
        return "\n".join(lines)

    def test_zellij_reported_for_removal_with_reason(self) -> None:
        text = self._report()
        self.assertIn("removed from the repo on purpose (1)", text)
        self.assertIn("mise uninstall --all zellij", text)
        self.assertIn("confuses IDE and agent terminals", text)

    def test_retired_tool_not_repeated_as_installed_by_hand(self) -> None:
        text = self._report()
        hand = text.split("+ installed by hand", 1)[1]
        self.assertIn("htop", hand)
        self.assertNotIn("zellij", hand)
        self.assertIn("installed by hand, not in any manifest (1)", text)

    def test_only_retired_extras_offer_no_adopt(self) -> None:
        d = {
            "os": "darwin",
            "repo": "/r",
            "profile": "work",
            "files_edited": [],
            "files_pending": [],
            "missing": [],
            "extra": [("cask", "zed")],
            "failed": [],
            "notes": [],
            "probe_errors": [],
        }
        lines: list[str] = []
        with mock.patch("builtins.print", side_effect=lines.append):
            drift.print_report(d)
        text = "\n".join(lines)
        self.assertIn("flagged by endpoint security", text)
        self.assertNotIn("installed by hand", text)
        self.assertNotIn("--adopt", text)

    def test_adopt_never_suggests_retired_tools(self) -> None:
        repo = pathlib.Path(tempfile.mkdtemp())
        d = {
            "repo": str(repo),
            "profile": "work",
            "files_edited": [],
            "extra": [("mise", "zellij"), ("mise", "htop")],
        }
        lines: list[str] = []
        with mock.patch("builtins.print", side_effect=lines.append):
            drift.adopt(d)
        text = "\n".join(lines)
        self.assertIn('"htop" = "latest"', text)
        self.assertNotIn("zellij", text)


class ChezmoiStatusTest(unittest.TestCase):
    def test_scripts_excluded_and_columns_split(self) -> None:
        out = "MM .zshrc\n M .config/ghostty/config\n"
        with (
            mock.patch.object(drift, "have", return_value=True),
            mock.patch.object(drift, "run", return_value=cp(out)) as run,
        ):
            edited, pending = drift.chezmoi_files()
        self.assertIn("--exclude=scripts", run.call_args[0][0])
        self.assertEqual(edited, [".zshrc"])
        self.assertEqual(pending, [".config/ghostty/config"])


class BrewProbeTest(unittest.TestCase):
    def test_failure_raises_with_cause(self) -> None:
        err = cp(
            rc=1, stderr="Error: Homebrew's master branch is no longer supported.\n"
        )
        with mock.patch.object(drift, "run", return_value=err):
            with self.assertRaises(drift.ProbeError) as ctx:
                drift.installed_brew()
        self.assertIn("master branch", str(ctx.exception))

    def test_known_failure_has_exact_fix(self) -> None:
        cause = "Error: Homebrew's master branch is no longer supported."
        self.assertIn("checkout -B main", drift.BREW_FIX[cause[:40]])


class MiseStateTest(unittest.TestCase):
    def test_missing_extra_stale(self) -> None:
        src = {"type": "mise.toml", "path": "~/.config/mise/config.toml"}
        data = {
            "rg": [{"installed": True, "source": src}],
            "fd": [{"installed": False, "source": src}],
            "bat": [{"installed": True, "source": src}, {"installed": True}],
            "hand": [{"installed": True}],
        }
        import json

        with mock.patch.object(drift, "run", return_value=cp(json.dumps(data))):
            missing, extra, stale = drift.mise_state()
        self.assertEqual(missing, ["fd"])
        self.assertEqual(extra, ["hand"])
        self.assertEqual(stale, ["bat"])


class PRPreflightTest(unittest.TestCase):
    REPO = pathlib.Path("/r")

    def _run(self, table):
        def fake(cmd, **kw):
            for key, result in table.items():
                if " ".join(cmd).endswith(key):
                    return result
            return cp()

        return fake

    def test_raw_origin_url_gives_host_even_with_insteadof(self) -> None:
        with mock.patch.object(
            drift,
            "run",
            self._run(
                {"remote.origin.url": cp("https://github.com/sdc224/dotfiles.git\n")}
            ),
        ):
            self.assertEqual(
                drift.remote_info(self.REPO), ("github.com", "sdc224/dotfiles")
            )
        with mock.patch.object(
            drift,
            "run",
            self._run(
                {"remote.origin.url": cp("git@github.com:sdc224/dotfiles.git\n")}
            ),
        ):
            self.assertEqual(
                drift.remote_info(self.REPO), ("github.com", "sdc224/dotfiles")
            )

    def test_logged_in_elsewhere_names_both_hosts(self) -> None:
        table = {
            "remote.origin.url": cp("https://github.com/sdc224/dotfiles.git"),
            "auth status --hostname github.com": cp(rc=1),
            "auth status": cp(
                stderr="  ✓ Logged in to github.intuit.com account me (keyring)"
            ),
        }
        with (
            mock.patch.object(drift, "run", self._run(table)),
            mock.patch.object(drift, "have", return_value=True),
        ):
            with self.assertRaises(drift.PRBlocked) as ctx:
                drift.pr_preflight(self.REPO)
        msg = str(ctx.exception)
        self.assertIn("not logged in to github.com", msg)
        self.assertIn("only logged in to github.intuit.com", msg)
        self.assertIn("dotfiles-gh-login", msg)

    def test_refuses_work_email(self) -> None:
        table = {
            "remote.origin.url": cp("https://github.com/sdc224/dotfiles.git"),
            "data --format json": cp('{"name": "S", "personal_email": "s@intuit.com"}'),
        }
        with (
            mock.patch.object(drift, "run", self._run(table)),
            mock.patch.object(drift, "have", return_value=True),
        ):
            with self.assertRaises(drift.PRBlocked) as ctx:
                drift.pr_preflight(self.REPO)
        self.assertIn("refusing to commit as work", str(ctx.exception))

    def test_existing_sync_pr_blocks_duplicate(self) -> None:
        table = {
            "remote.origin.url": cp("https://github.com/sdc224/dotfiles.git"),
            "data --format json": cp(
                '{"name": "S", "personal_email": "s@outlook.com"}'
            ),
            ".[].url": cp("https://github.com/sdc224/dotfiles/pull/7\n"),
        }
        with (
            mock.patch.object(drift, "run", self._run(table)),
            mock.patch.object(drift, "have", return_value=True),
        ):
            with self.assertRaises(drift.PRBlocked) as ctx:
                drift.pr_preflight(self.REPO)
        self.assertIn("pull/7", str(ctx.exception))


class ExitCodeTest(unittest.TestCase):
    CLEAN = {
        "os": "Darwin",
        "profile": "personal",
        "repo": "/r",
        "files_edited": [],
        "files_pending": [],
        "missing": [],
        "extra": [],
        "failed": [],
        "notes": [],
        "probe_errors": [],
    }

    def _main(self, d: dict, mode: str) -> int:
        with (
            mock.patch.object(drift, "detect", return_value=d),
            mock.patch("builtins.print"),
        ):
            return drift.main([mode])

    def test_clean_check_is_zero(self) -> None:
        self.assertEqual(self._main(dict(self.CLEAN), "--check"), 0)

    def test_drift_check_is_one(self) -> None:
        d = dict(self.CLEAN, extra=[("brew", "htop")])
        self.assertEqual(self._main(d, "--check"), 1)

    def test_probe_error_counts_as_drift(self) -> None:
        d = dict(self.CLEAN, probe_errors=[("brew", "boom", "brew doctor")])
        self.assertEqual(self._main(d, "--check"), 1)

    def test_plain_report_never_fails(self) -> None:
        d = dict(self.CLEAN, missing=[("cask", "zed")])
        self.assertEqual(self._main(d, "--report"), 0)


if __name__ == "__main__":
    unittest.main()
