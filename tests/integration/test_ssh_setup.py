"""Run the real dotfiles-ssh-setup (rendered by chezmoi) against stubbed
ssh, ssh-keygen, ssh-add and gh that model GitHub: which key signs in as
which account, which keys are registered, and whether port 22 is open."""

from __future__ import annotations

import os
import pathlib
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
CHEZMOI = shutil.which("chezmoi")
WORK_HOST = "github.intuit.com"
CONFIG = (
    '[data]\nprofile = "work"\nname = "IT"\npersonal_email = "me@example.com"\n'
    'work_email = "work@example.com"\ngithub_user = "me-personal"\nis_work = true\n'
)

SSH = r"""
S="$STUB_STATE"; echo "$*" >>"$S/ssh.log"
hn= port= id= nopub=0 target=
while [ $# -gt 0 ]; do
  case "$1" in
    -o) case "$2" in
          HostName=*) hn=${2#*=} ;; Port=*) port=${2#*=} ;;
          IdentityFile=*) id=${2#*=} ;; PubkeyAuthentication=no) nopub=1 ;;
        esac; shift 2 ;;
    -F) shift 2 ;;
    -*) shift ;;
    *) target=$1; shift ;;
  esac
done
host=${target#git@}
if [ "$hn:$port" = "github.com:22" ] && [ -f "$S/block22" ]; then
  echo "ssh: connect to host github.com port 22: Operation timed out"; exit 255
fi
if [ "$nopub" = 0 ] && [ -n "$id" ]; then
  body=$(awk '{print $2}' "$id.pub" 2>/dev/null)
  login=$(awk -v h="$host" -v b="$body" '$1==h && $2==b {print $3; exit}' "$S/auth" 2>/dev/null)
  if [ -n "$login" ]; then
    echo "Hi $login! You've successfully authenticated, but GitHub does not provide shell access."
    exit 1
  fi
fi
echo "git@$host: Permission denied (publickey)."; exit 255
"""

GH = r"""
S="$STUB_STATE"; echo "GH_HOST=${GH_HOST:-} $*" >>"$S/gh.log"
case "$1" in
api)
  host=$3
  case "$4" in
    user)
      l=$(awk -v h="$host" '$1==h {print $2}' "$S/logins" 2>/dev/null)
      [ -n "$l" ] || { echo '{"message":"Bad credentials"}'; exit 1; }
      echo "$l" ;;
    user/keys) awk -v h="$host" '$1==h {print "ssh-ed25519 "$2}' "$S/auth" 2>/dev/null ;;
    user/ssh_signing_keys) awk -v h="$host" '$1==h {print "ssh-ed25519 "$2}' "$S/signing" 2>/dev/null ;;
  esac ;;
ssh-key)
  body=$(awk '{print $2}' "$3")
  l=$(awk -v h="$GH_HOST" '$1==h {print $2}' "$S/logins")
  if [ "$5" = authentication ]; then echo "$GH_HOST $body $l" >>"$S/auth"
  else echo "$GH_HOST $body" >>"$S/signing"; fi ;;
esac
exit 0
"""

KEYGEN = r"""
S="$STUB_STATE"
if [ "$1" = "-lf" ]; then echo "256 SHA256:$(awk '{print $2}' "$2") c (ED25519)"; exit 0; fi
echo "$*" >>"$S/keygen.log"
f=; while [ $# -gt 0 ]; do [ "$1" = -f ] && f=$2; shift; done
echo private >"$f"; echo "ssh-ed25519 GEN-$(basename "$f") generated" >"$f.pub"
"""

SSH_ADD = r"""
S="$STUB_STATE"
if [ "$1" = -l ]; then cat "$S/agent" 2>/dev/null; exit 0; fi
echo "$*" >>"$S/ssh-add.log"
f=${@: -1}; echo "256 SHA256:$(awk '{print $2}' "$f.pub") c" >>"$S/agent"
"""


def stub(bin_dir: pathlib.Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/usr/bin/env bash\n" + body.lstrip("\n"))
    path.chmod(0o755)


@unittest.skipIf(CHEZMOI is None, "chezmoi not available")
class SshSetupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-ssh-r-"))
        (tmp / "c.toml").write_text(CONFIG)
        out = subprocess.run(
            [CHEZMOI, "--config", str(tmp / "c.toml"), "--source", str(REPO)]
            + ["execute-template", "--file"]
            + [str(REPO / "dot_local/bin/executable_dotfiles-ssh-setup.tmpl")],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        cls.script = tmp / "dotfiles-ssh-setup"
        cls.script.write_text(out)

    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="dot-ssh-"))
        self.home = self.tmp / "home"
        self.ssh = self.home / ".ssh"
        self.ssh.mkdir(parents=True)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in (
            ("ssh", SSH),
            ("gh", GH),
            ("ssh-keygen", KEYGEN),
            ("ssh-add", SSH_ADD),
            ("hostname", "echo testmac"),
        ):
            stub(self.bin, name, body)
        self.logins({"github.com": "me-personal", WORK_HOST: "me-work"})

    # -- the GitHub model -------------------------------------------------
    def logins(self, by_host: dict[str, str]) -> None:
        text = "".join(f"{h} {u}\n" for h, u in by_host.items())
        (self.state / "logins").write_text(text)

    def existing_key(self, name: str, body: str) -> None:
        (self.ssh / name).write_text("private\n")
        (self.ssh / f"{name}.pub").write_text(f"ssh-ed25519 {body} me@laptop\n")

    def register(self, kind: str, host: str, body: str, login: str = "") -> None:
        with open(self.state / kind, "a") as f:
            f.write(f"{host} {body} {login}\n".replace("  ", " "))

    def log(self, name: str) -> str:
        p = self.state / name
        return p.read_text() if p.exists() else ""

    def run_setup(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(
            os.environ,
            HOME=str(self.home),
            STUB_STATE=str(self.state),
            PATH=f"{self.bin}{os.pathsep}{os.path.dirname(sys.executable)}"
            f"{os.pathsep}/usr/bin:/bin",
        )
        primary, secondary = pty.openpty()  # the helper needs a terminal
        try:
            return subprocess.run(
                ["bash", str(self.script), *args],
                stdin=secondary,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
        finally:
            os.close(primary)
            os.close(secondary)

    def read(self, rel: str) -> str:
        return (self.home / rel).read_text()

    # -- scenarios ----------------------------------------------------------
    def test_already_set_up_reuses_key_and_uploads_nothing(self) -> None:
        # The user's own setup: one key on both accounts, own ssh config.
        self.existing_key("id_ed25519", "MINE")
        self.register("auth", "github.com", "MINE", "me-personal")
        self.register("auth", WORK_HOST, "MINE", "me-work")
        self.register("signing", "github.com", "MINE")
        self.register("signing", WORK_HOST, "MINE")
        own = "Host build-box\n    User admin\n"
        (self.ssh / "config").write_text(own)

        proc = self.run_setup()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("already signs in as me-personal: reusing it", proc.stdout)
        self.assertEqual(self.log("keygen.log"), "", "no new key")
        self.assertNotIn("ssh-key add", self.log("gh.log"), "nothing uploaded twice")
        snippet = self.read(".ssh/config.d/dotfiles")
        self.assertIn("Host github.com\n    HostName github.com\n    Port 22", snippet)
        self.assertIn("IdentityFile ~/.ssh/id_ed25519\n", snippet)
        self.assertTrue(
            snippet.rstrip().endswith("UseKeychain yes") or "linux" in sys.platform
        )
        config = self.read(".ssh/config")
        self.assertTrue(config.startswith("Include config.d/dotfiles\n"))
        self.assertIn(own, config, "user's own ssh config kept")
        self.assertEqual(self.read(".ssh/config.before-dotfiles"), own)
        inc = self.read(".config/git/ssh-personal.gitconfig")
        self.assertIn("signingkey = ~/.ssh/id_ed25519.pub", inc)
        self.assertIn(
            '[url "git@github.com:"]\n    insteadOf = https://github.com/', inc
        )
        self.assertIn(
            f'[url "git@{WORK_HOST}:"]', self.read(".config/git/ssh-work.gitconfig")
        )
        self.assertIn(
            "me@example.com ssh-ed25519 MINE", self.read(".config/git/allowed_signers")
        )

        # Re-run: same result, no second Include, no second signer line.
        again = self.run_setup()
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual(self.read(".ssh/config").count("Include config.d/dotfiles"), 1)
        self.assertEqual(self.read(".config/git/allowed_signers").count("MINE"), 2)
        self.assertEqual(self.log("keygen.log"), "")
        self.assertNotIn("ssh-key add", self.log("gh.log"))
        self.assertEqual(self.run_setup("--check").returncode, 0)

    def test_fresh_machine_creates_uploads_and_falls_back_to_443(self) -> None:
        (self.state / "block22").write_text("")
        proc = self.run_setup()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        keygen = self.log("keygen.log")
        self.assertIn("id_ed25519_personal", keygen)
        self.assertIn("id_ed25519_work", keygen)
        gh = self.log("gh.log")
        for host in ("github.com", WORK_HOST):
            self.assertIn(f"GH_HOST={host} ssh-key add", gh)
        self.assertIn("--type authentication", gh)
        self.assertIn("--type signing", gh)
        snippet = self.read(".ssh/config.d/dotfiles")
        self.assertIn(
            "Host github.com\n    HostName ssh.github.com\n    Port 443", snippet
        )
        self.assertIn(
            f"Host {WORK_HOST}\n    HostName {WORK_HOST}\n    Port 22", snippet
        )
        self.assertEqual(self.read(".ssh/config"), "Include config.d/dotfiles\n")
        self.assertFalse((self.ssh / "config.before-dotfiles").exists())
        self.assertIn(
            "signingkey = ~/.ssh/id_ed25519_work.pub",
            self.read(".config/git/ssh-work.gitconfig"),
        )
        self.assertIn("id_ed25519_personal", self.log("ssh-add.log"))

    def test_key_of_another_account_is_not_reused(self) -> None:
        self.existing_key("id_ed25519", "OTHER")
        self.register("auth", "github.com", "OTHER", "someone-else")
        proc = self.run_setup()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("reusing", proc.stdout)
        self.assertIn("id_ed25519_personal", self.log("keygen.log"))
        self.assertIn(
            "IdentityFile ~/.ssh/id_ed25519_personal",
            self.read(".ssh/config.d/dotfiles"),
        )

    def test_failed_account_stays_on_https(self) -> None:
        self.logins({"github.com": "me-personal"})  # gh not logged in to work
        proc = self.run_setup()
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn(f"✗ {WORK_HOST}: gh is not logged in", proc.stdout)
        self.assertTrue((self.home / ".config/git/ssh-personal.gitconfig").exists())
        self.assertFalse((self.home / ".config/git/ssh-work.gitconfig").exists())
        self.assertNotIn(f"Host {WORK_HOST}", self.read(".ssh/config.d/dotfiles"))
        check = self.run_setup("--check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("✓ github.com", check.stdout)
        self.assertIn(f"✗ {WORK_HOST}: SSH not set up", check.stdout)

    def test_check_before_setup_reports_without_network(self) -> None:
        proc = self.run_setup("--check")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("✗ github.com: SSH not set up (git uses HTTPS)", proc.stdout)
        self.assertEqual(self.log("ssh.log") + self.log("gh.log"), "")
        self.assertFalse((self.ssh / "config").exists())


if __name__ == "__main__":
    unittest.main()
