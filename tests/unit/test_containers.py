"""dotfiles-containers: Podman setup/check against stubbed podman/docker.

The stubs keep their state in files, so a `setup` followed by `check` sees
the machine, CA and docker context that setup created.
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "dot_local/bin/executable_dotfiles-containers"
SOCK = "/tmp/stub/podman/podman-machine-default-api.sock"

STUBS = {
    "uname": """case "$1" in -s) echo "${STUB_OS:-Darwin}" ;; -m) echo "${STUB_ARCH:-arm64}" ;; esac""",
    "sysctl": """case "$2" in hw.ncpu) echo 8 ;; hw.memsize) echo 34359738368 ;; esac""",
    "security": """printf -- '-----BEGIN CERTIFICATE-----\\nQ09SUA==\\n-----END CERTIFICATE-----\\n'""",
    "docker-credential-osxkeychain": "exit 0",
    "podman": r"""
echo "podman $*" >>"$ST/log"
case "$1 $2" in
"machine inspect")
  [ -f "$ST/exists" ] || exit 125
  case "$*" in
  *State*) cat "$ST/state" ;;
  *PodmanSocket*) echo "__SOCK__" ;;
  esac ;;
"machine init") touch "$ST/exists"; echo stopped >"$ST/state" ;;
"machine start")
  [ -f "$ST/start_hang" ] && exec sleep 30
  if [ -f "$ST/start_fail_once" ]; then
    rm "$ST/start_fail_once"
    echo "Error: vfkit exited unexpectedly" >&2
    exit 125
  fi
  echo running >"$ST/state" ;;
"machine stop") [ -f "$ST/exists" ] && echo stopped >"$ST/state" ;;
"machine rm") rm -f "$ST/exists" ;;
"machine ssh")
  case "$4" in
  *tee*) cat >"$ST/ca.pem" ;;
  *sha256sum*) [ -f "$ST/ca.pem" ] && echo "$(shasum -a 256 <"$ST/ca.pem" | cut -d' ' -f1)  /etc/x" ;;
  esac ;;
esac
exit 0
""",
    "docker": r"""
echo "docker $*" >>"$ST/log"
case "$1 $2" in
"context inspect") [ -f "$ST/ctx" ] && cat "$ST/ctx" || exit 1 ;;
"context create" | "context update")
  for a in "$@"; do case "$a" in host=*) echo "${a#host=}" >"$ST/ctx" ;; esac; done ;;
"context use") echo "$3" >"$ST/cur" ;;
"context show")
  # Real docker: DOCKER_HOST overrides the current context ("default").
  if [ -n "${DOCKER_HOST:-}" ]; then echo default; else cat "$ST/cur" 2>/dev/null; fi ;;
"info "*) exit 0 ;;
"version "*) echo 6.2.1 ;;
esac
exit 0
""",
}


class ContainersScriptTest(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("bash") is None or shutil.which("shasum") is None:
            self.skipTest("bash/shasum not available")
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ctr-"))
        self.home = self.tmp / "home"
        self.state = self.tmp / "state"
        self.bin = self.tmp / "bin"
        self.mise = self.tmp / "mise"
        for d in (self.home, self.state, self.bin):
            d.mkdir()
        for name, body in STUBS.items():
            f = self.bin / name
            f.write_text("#!/usr/bin/env bash\n" + body.replace("__SOCK__", SOCK))
            f.chmod(0o755)
        for rel in (
            "github-containers-gvisor-tap-vsock/latest/gvproxy",
            "github-crc-org-vfkit/latest/vfkit",
            "docker-compose/latest/docker-compose",
            "podman/latest/usr/bin/podman",
        ):
            f = self.mise / "installs" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("#!/bin/sh\n")
            f.chmod(0o755)
        docker = self.home / ".docker"
        docker.mkdir()
        (docker / "config.json").write_text('{"credsStore": "osxkeychain"}')
        (self.home / "Applications/Podman Desktop.app").mkdir(parents=True)

    def run_script(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        full = {
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin",
            "HOME": str(self.home),
            "MISE_DATA_DIR": str(self.mise),
            "ST": str(self.state),
            **env,
        }
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=full,
        )

    def test_setup_converges_then_check_is_clean(self) -> None:
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        log = (self.state / "log").read_text()
        # Rootful machine sized from the host: half of 8 cores, capped 8 GiB.
        self.assertIn(
            "machine init --rootful --cpus 4 --memory 8192 --disk-size 100", log
        )
        self.assertIn("machine start podman-machine-default", log)
        # Corporate CA copied into the VM trust store.
        self.assertIn("BEGIN CERTIFICATE", (self.state / "ca.pem").read_text())
        # docker CLI pointed at the Podman socket.
        self.assertEqual((self.state / "ctx").read_text().strip(), f"unix://{SOCK}")
        self.assertEqual((self.state / "cur").read_text().strip(), "podman")
        link = self.home / ".docker/cli-plugins/docker-compose"
        self.assertEqual(
            os.readlink(link),
            str(self.mise / "installs/docker-compose/latest/docker-compose"),
        )
        settings = json.loads(
            (
                self.home
                / ".local/share/containers/podman-desktop/configuration/settings.json"
            ).read_text()
        )
        self.assertEqual(
            settings["podman.binary.path"],
            str(self.mise / "installs/podman/latest/usr/bin/podman"),
        )

        check = self.run_script("check")
        self.assertEqual(check.returncode, 0, check.stdout)
        self.assertNotIn("✗", check.stdout)

    def _pd_settings(self) -> pathlib.Path:
        return (
            self.home
            / ".local/share/containers/podman-desktop/configuration/settings.json"
        )

    def test_check_accepts_resolved_podman_path_from_desktop(self) -> None:
        # Podman Desktop may save mise's versioned dir instead of .../latest.
        installs = self.mise / "installs/podman"
        (installs / "latest").rename(installs / "6.2.1")
        (installs / "latest").symlink_to("6.2.1")
        self.run_script("setup")
        self._pd_settings().write_text(
            json.dumps({"podman.binary.path": str(installs / "6.2.1/usr/bin/podman")})
        )
        check = self.run_script("check")
        self.assertEqual(check.returncode, 0, check.stdout)
        self.assertIn("Podman Desktop uses the mise podman", check.stdout)

    def test_check_flags_podman_desktop_pointing_elsewhere(self) -> None:
        self.run_script("setup")
        self._pd_settings().write_text(
            json.dumps({"podman.binary.path": "/opt/other/podman"})
        )
        check = self.run_script("check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("Podman Desktop may not find podman", check.stdout)

    def test_check_passes_with_zshrc_docker_host(self) -> None:
        # zshrc exports DOCKER_HOST at the machine socket; a shell-run check
        # must not read that as "context not current".
        self.run_script("setup", DOCKER_HOST=f"unix://{SOCK}")
        check = self.run_script("check", DOCKER_HOST=f"unix://{SOCK}")
        self.assertEqual(check.returncode, 0, check.stdout)
        self.assertIn("docker CLI uses the podman context", check.stdout)

    def test_check_flags_docker_host_pointing_elsewhere(self) -> None:
        self.run_script("setup")
        check = self.run_script("check", DOCKER_HOST="tcp://10.0.0.1:2375")
        self.assertEqual(check.returncode, 1)
        self.assertIn("DOCKER_HOST points away from Podman", check.stdout)
        self.assertIn("docker CLI uses the podman context", check.stdout)

    def test_setup_is_idempotent(self) -> None:
        self.run_script("setup")
        (self.state / "log").write_text("")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        log = (self.state / "log").read_text()
        self.assertNotIn("machine init", log)
        self.assertNotIn("tee", log)
        self.assertNotIn("context create", log)

    def test_created_machine_goes_to_the_ledger(self) -> None:
        self.run_script("setup")
        self.run_script("setup")  # recorded once
        ledger = self.home / ".local/state/dotfiles/ledger.tsv"
        self.assertEqual(
            ledger.read_text().splitlines(),
            ["podman-machine\tpodman-machine-default\t"],
        )

    def test_failed_first_boot_recreates_machine_once(self) -> None:
        (self.state / "start_fail_once").write_text("")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("first boot of podman-machine-default failed", proc.stdout)
        self.assertIn("vfkit exited unexpectedly", proc.stdout)
        log = (self.state / "log").read_text()
        self.assertEqual(log.count("machine init"), 2)
        self.assertIn("machine rm -f podman-machine-default", log)
        self.assertIn("machine podman-machine-default started", proc.stdout)

    def test_existing_machine_is_never_removed(self) -> None:
        self.run_script("setup")
        (self.state / "state").write_text("stopped\n")
        (self.state / "start_fail_once").write_text("")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("machine rm", (self.state / "log").read_text())
        self.assertIn("could not start the Podman machine", proc.stdout)
        self.assertIn("this deletes its containers and images", proc.stdout)

    def test_stuck_start_times_out_with_fix(self) -> None:
        self.run_script("setup")
        (self.state / "state").write_text("stopped\n")
        (self.state / "start_hang").write_text("")
        proc = self.run_script("setup", DOTFILES_PODMAN_START_TIMEOUT="2")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no answer after 2s", proc.stdout)
        self.assertIn(
            "machine stop podman-machine-default", (self.state / "log").read_text()
        )

    def test_check_reports_stopped_machine_with_fix(self) -> None:
        self.run_script("setup")
        (self.state / "state").write_text("stopped\n")
        proc = self.run_script("check")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("is stopped", proc.stdout)
        self.assertIn("fix:   podman machine start podman-machine-default", proc.stdout)

    def test_check_without_machine_says_run_setup(self) -> None:
        proc = self.run_script("check")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("fix:   dotfiles-containers setup", proc.stdout)

    def test_rancher_leftovers_replaced_or_reported(self) -> None:
        plugins = self.home / ".docker/cli-plugins"
        plugins.mkdir()
        (plugins / "docker-compose").symlink_to(self.home / ".rd/bin/docker-compose")
        (plugins / "docker-buildx").symlink_to(self.home / ".rd/bin/docker-buildx")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue((plugins / "docker-compose").resolve().exists())
        self.assertIn("broken docker plugin link docker-buildx", proc.stdout)
        self.assertIn(f"fix:   rm '{plugins}/docker-buildx'", proc.stdout)

    def test_missing_credential_helper_reported(self) -> None:
        (self.bin / "docker-credential-osxkeychain").unlink()
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("credential helper 'osxkeychain' missing", proc.stdout)

    def test_no_corporate_ca_is_fine(self) -> None:
        (self.bin / "security").write_text("#!/bin/sh\nexit 44\n")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("no corporate root CA", proc.stdout)

    def test_missing_helpers_point_to_mise(self) -> None:
        shutil.rmtree(self.mise / "installs/github-crc-org-vfkit")
        proc = self.run_script("setup")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("mise install github:containers/gvisor-tap-vsock", proc.stdout)

    def test_linux_is_a_no_op(self) -> None:
        proc = self.run_script("check", STUB_OS="Linux")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Docker Engine", proc.stdout)
        self.assertFalse((self.state / "log").exists())

    def test_intel_mac_explains_why(self) -> None:
        proc = self.run_script("setup", STUB_ARCH="x86_64")
        self.assertIn("Apple Silicon binaries only", proc.stdout)

    def test_unknown_command_is_usage_error(self) -> None:
        proc = self.run_script("bogus")
        self.assertEqual(proc.returncode, 2)


class ContainersWiringTest(unittest.TestCase):
    def test_apply_hook_records_result_and_never_fails_apply(self) -> None:
        text = (REPO / "run_onchange_after_45-containers.sh.tmpl").read_text()
        self.assertIn('(eq .chezmoi.arch "arm64")', text)
        self.assertIn("dotfiles-containers setup", text)
        self.assertIn("failed\\tcontainers", text)
        self.assertTrue(text.rstrip().endswith("exit 0\n{{ end -}}".rstrip()))

    def test_doctor_runs_check(self) -> None:
        text = (REPO / "dot_local/bin/executable_dotfiles-doctor").read_text()
        self.assertIn("dotfiles-containers check", text)

    def test_doctor_shows_failures_and_rechecks_after_setup(self) -> None:
        text = (REPO / "dot_local/bin/executable_dotfiles-doctor").read_text()
        block = text[text.index("# 10b. Containers") : text.index("# 11. ")]
        # The failing lines are shown before the prompt, not after a "no".
        self.assertLess(block.index("grep -A2 '✗'"), block.index("ask_yes_no"))
        # "fixed" only after a second check passes.
        setup = block.index("dotfiles-containers setup; then")
        recheck = block.index('ct_out="$(dotfiles-containers check 2>&1)"', setup)
        self.assertLess(recheck, block.index('fixed "containers: Podman ready"'))
        self.assertIn("setup ran but check still fails", block)

    def test_ignored_off_apple_silicon(self) -> None:
        text = (REPO / ".chezmoiignore").read_text()
        self.assertIn(".config/containers/", text)
        self.assertIn(".local/bin/dotfiles-containers", text)


if __name__ == "__main__":
    unittest.main()
