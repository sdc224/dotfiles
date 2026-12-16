#!/usr/bin/env bash
# dotfiles installer: preflight + platform primitives + chezmoi apply.
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/sdc224/dotfiles/main/install.sh)"
#
# Run it as your normal user. Never with sudo: Homebrew refuses to run as root
# and every file would end up owned by root. When admin rights are needed
# (Homebrew's /opt/homebrew, dnf) you are asked for your password.
#
# Environment overrides:
#   DOTFILES_REPO     git URL or local path   (default: sdc224/dotfiles on GitHub)
#   DOTFILES_BRANCH   branch to check out      (default: repo default branch)
#   DOTFILES_BREW     auto|system|user|none    (default: auto, see ensure_brew)
#   DOTFILES_PROFILE  work|personal            (skips the profile prompt)
#   DOTFILES_CHECK=1  preflight only: print the host report and the plan, change nothing
#   DOTFILES_ALLOW_ROOT=1  containers/CI only: allow running as root
#
# The same functions run inside chezmoi's run_once_before_00-bootstrap hook
# (it includes this file with DOTFILES_LIB_ONLY=1), so a bare
# `chezmoi init --apply` gets the same diagnostics.

set -euo pipefail

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  _B=$'\033[1m' _R=$'\033[31m' _G=$'\033[32m' _Y=$'\033[33m' _C=$'\033[36m' _N=$'\033[0m'
else
  _B='' _R='' _G='' _Y='' _C='' _N=''
fi
step() { printf '%s==>%s %s%s%s\n' "$_C" "$_N" "$_B" "$*" "$_N"; }
info() { printf '    %s\n' "$*"; }
ok() { printf '    %s✓%s %s\n' "$_G" "$_N" "$*"; }
warn() { printf '    %s!%s %s\n' "$_Y" "$_N" "$*" >&2; }
# die <root cause> <fix...>: every fatal error names the cause and the exact fix.
die() {
  local cause="$1"
  shift
  printf '\n%s✗ %s%s\n' "$_R" "$cause" "$_N" >&2
  local line
  for line in "$@"; do printf '  %s→%s %s\n' "$_Y" "$_N" "$line" >&2; done
  exit 1
}
have() { command -v "$1" >/dev/null 2>&1; }

# Prompts read from the terminal, not stdin: stdin is the script itself when
# piped (curl | bash) and is not a TTY under chezmoi --no-tty.
tty_available() { [ -r /dev/tty ] && [ -w /dev/tty ] && (: </dev/tty) 2>/dev/null; }

# ---------------------------------------------------------------------------
# Host detection: OS, distro, CPU architecture, Mac chip, Rosetta, admin.
# Results are exported as HOST_* so later hooks can reuse them.
# ---------------------------------------------------------------------------
detect_host() {
  HOST_OS="$(uname -s)"
  HOST_ARCH="$(uname -m)"
  HOST_DISTRO=""
  HOST_DISTRO_VERSION=""
  HOST_CPU=""
  HOST_CHIP=""
  HOST_ROSETTA=0
  HOST_ADMIN=0
  HOST_BREW_PREFIX=""
  case "$HOST_OS" in
    Darwin)
      HOST_DISTRO="macOS"
      HOST_DISTRO_VERSION="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
      HOST_CPU="$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo unknown)"
      # A shell running under Rosetta reports x86_64 even on Apple Silicon.
      # hw.optional.arm64 tells the truth about the hardware.
      if [ "$(sysctl -in hw.optional.arm64 2>/dev/null)" = "1" ]; then
        HOST_CHIP="apple-silicon"
        HOST_BREW_PREFIX="/opt/homebrew"
        if [ "$(sysctl -in sysctl.proc_translated 2>/dev/null)" = "1" ]; then
          HOST_ROSETTA=1
        fi
      else
        HOST_CHIP="intel"
        HOST_BREW_PREFIX="/usr/local"
      fi
      if grep -qx admin <<<"$(id -Gn 2>/dev/null | tr ' ' '\n')"; then HOST_ADMIN=1; fi
      ;;
    Linux)
      if [ -r /etc/os-release ]; then
        # shellcheck source=/dev/null
        HOST_DISTRO="$(. /etc/os-release && echo "${ID:-linux}")"
        # shellcheck source=/dev/null
        HOST_DISTRO_VERSION="$(. /etc/os-release && echo "${VERSION_ID:-}")"
      fi
      HOST_CPU="$(awk -F: '/model name|^Model/ {gsub(/^ +/, "", $2); print $2; exit}' /proc/cpuinfo 2>/dev/null || true)"
      HOST_CHIP="$HOST_ARCH"
      if grep -qxE 'wheel|sudo|admin' <<<"$(id -Gn 2>/dev/null | tr ' ' '\n')"; then HOST_ADMIN=1; fi
      ;;
    MINGW* | MSYS* | CYGWIN*)
      HOST_DISTRO="windows"
      ;;
  esac
  case "$HOST_ARCH" in
    arm64 | aarch64) HOST_ARCH_NORM="arm64" ;;
    x86_64 | amd64) HOST_ARCH_NORM="x86_64" ;;
    *) HOST_ARCH_NORM="$HOST_ARCH" ;;
  esac
  export HOST_OS HOST_ARCH HOST_ARCH_NORM HOST_DISTRO HOST_DISTRO_VERSION HOST_CPU \
    HOST_CHIP HOST_ROSETTA HOST_ADMIN HOST_BREW_PREFIX
}

print_host_report() {
  step "Host"
  info "OS:        ${HOST_DISTRO:-$HOST_OS} ${HOST_DISTRO_VERSION}"
  info "CPU:       ${HOST_CPU:-unknown}"
  if [ "$HOST_OS" = "Darwin" ]; then
    local chip="Intel (x86_64)"
    [ "$HOST_CHIP" = "apple-silicon" ] && chip="Apple Silicon (arm64)"
    info "Mac chip:  $chip"
    info "Shell:     $HOST_ARCH$([ "$HOST_ROSETTA" = 1 ] && echo ' (Rosetta 2 translated!)')"
    info "Homebrew:  native prefix is $HOST_BREW_PREFIX"
  else
    info "Arch:      $HOST_ARCH_NORM"
  fi
  info "User:      $(id -un) ($([ "$HOST_ADMIN" = 1 ] && echo admin || echo 'standard, not admin'))"
}

# ---------------------------------------------------------------------------
# Preflight: fail fast, with the root cause, before touching anything.
# ---------------------------------------------------------------------------
preflight() {
  # Containers/CI run as root on purpose; they opt in with DOTFILES_ALLOW_ROOT=1.
  if [ "$(id -u)" -eq 0 ] && [ "${DOTFILES_ALLOW_ROOT:-0}" != 1 ]; then
    die "This installer is running as root (sudo or a root shell)." \
      "Homebrew refuses to run as root, and your dotfiles would be owned by root." \
      "Run it again as your normal user, without sudo. It asks for your password when it needs admin rights."
  fi
  if [ "$HOST_ROSETTA" = 1 ]; then
    die "This shell runs under Rosetta 2 (x86_64) on an Apple Silicon Mac." \
      "Homebrew would install the Intel build into /usr/local instead of /opt/homebrew." \
      "Open a native terminal (Ghostty/Terminal without 'Open using Rosetta'), or run: arch -arm64 /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/sdc224/dotfiles/main/install.sh)\""
  fi
  have curl || die "curl is not installed." "Install curl with your OS package manager, then re-run."
  if ! curl -fsS --max-time 15 -o /dev/null https://github.com 2>/dev/null; then
    die "Cannot reach https://github.com." \
      "Check the network/VPN/proxy. Behind a TLS-inspecting proxy, export SSL_CERT_FILE / CURL_CA_BUNDLE to your corporate CA bundle."
  fi
  if [ "$HOST_OS" = "Darwin" ]; then
    case "$HOST_DISTRO_VERSION" in
      1[0-2].*) die "macOS $HOST_DISTRO_VERSION is older than Homebrew supports (macOS 13+)." "Update macOS first." ;;
    esac
  fi
}

# ---------------------------------------------------------------------------
# sudo: ask once, interactively, then keep the ticket alive for this run.
# ---------------------------------------------------------------------------
_SUDO_KEEPALIVE_PID=""
sudo_prime() {
  local why="$1"
  [ "$(id -u)" -eq 0 ] && return 0
  if sudo -n true 2>/dev/null; then return 0; fi
  if ! tty_available; then
    warn "admin rights needed ($why) but no terminal is attached to ask for a password"
    return 1
  fi
  info "Admin rights needed: $why"
  info "Enter your login password (it is not echoed):"
  # shellcheck disable=SC2024 # the redirect is for sudo's password prompt
  sudo -v </dev/tty || return 1
  # Refresh the sudo timestamp until this script exits.
  (while kill -0 "$$" 2>/dev/null; do
    sudo -n true 2>/dev/null
    sleep 50
  done) &
  _SUDO_KEEPALIVE_PID=$!
  # The installer's own EXIT trap (run_exit) stops it; elsewhere, set one here.
  [ -n "$RUN_ID" ] || trap '[ -n "$_SUDO_KEEPALIVE_PID" ] && kill "$_SUDO_KEEPALIVE_PID" 2>/dev/null || true' EXIT
}

# ---------------------------------------------------------------------------
# Homebrew (macOS)
#   system: official installer into the native prefix (needs admin once).
#   user:   ~/.homebrew, no admin. Casks go to ~/Applications. Formulae build
#           from source there, so the dispatcher installs casks only.
#   none:   skip brew; CLIs still come from mise, GUI apps are reported.
# ---------------------------------------------------------------------------
brew_shellenv() {
  local b cur
  # Respect a brew already on PATH, except a Rosetta-era Intel brew on Apple Silicon.
  cur="$(command -v brew 2>/dev/null || true)"
  if [ -n "$cur" ] && ! { [ "$HOST_CHIP" = apple-silicon ] && [ "$cur" = /usr/local/bin/brew ]; }; then
    return 0
  fi
  for b in "$HOST_BREW_PREFIX/bin/brew" "$HOME/.homebrew/bin/brew"; do
    if [ -x "$b" ]; then
      eval "$("$b" shellenv)"
      return 0
    fi
  done
  return 1
}

clt_installed() { xcode-select -p >/dev/null 2>&1 && /usr/bin/git --version >/dev/null 2>&1; }

write_brew_mode() {
  [ -d "$HOME/.config/dotfiles" ] || ledger_add dir "$HOME/.config/dotfiles"
  ledger_add file "$HOME/.config/dotfiles/brew.env"
  mkdir -p "$HOME/.config/dotfiles"
  printf 'DOTFILES_BREW_MODE=%s\n' "$1" >"$HOME/.config/dotfiles/brew.env"
}

# Why the system install failed, for the root-cause message: sudo or installer.
BREW_FAIL=""
install_brew_system() {
  step "Installing Homebrew into $HOST_BREW_PREFIX (official installer)"
  local tmp rc
  tmp="$(mktemp -d)"
  fetch https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh "$tmp/brew.sh"
  if tty_available; then
    # Same as the Homebrew docs: interactive, so the installer asks for the
    # password itself whenever it needs sudo. A cached sudo ticket is not
    # enough: managed Macs often keep none (timestamp_timeout=0 or a privilege
    # manager), and NONINTERACTIVE then fails with "Insufficient permissions".
    info "Homebrew's installer asks for your login password and for RETURN to continue."
    /bin/bash "$tmp/brew.sh" <"${DOTFILES_TTY:-/dev/tty}"
    rc=$?
    [ "$rc" -eq 0 ] || BREW_FAIL=installer
  elif sudo_prime "Homebrew creates $HOST_BREW_PREFIX and installs Xcode Command Line Tools"; then
    # No terminal: only works when sudo needs no password (CI, cached ticket).
    NONINTERACTIVE=1 /bin/bash "$tmp/brew.sh"
    rc=$?
    [ "$rc" -eq 0 ] || BREW_FAIL=installer
  else
    BREW_FAIL=sudo
    rc=1
  fi
  rm -rf "$tmp"
  return "$rc"
}

install_brew_user() {
  step "Installing Homebrew into ~/.homebrew (no admin)"
  if ! clt_installed; then
    warn "Xcode Command Line Tools are missing; a user Homebrew needs git from them."
    return 1
  fi
  mkdir -p "$HOME/.homebrew" "$HOME/Applications"
  local tmp
  tmp="$(mktemp -d)"
  fetch https://github.com/Homebrew/brew/tarball/HEAD "$tmp/brew.tar.gz"
  tar xzf "$tmp/brew.tar.gz" --strip-components 1 -C "$HOME/.homebrew"
  local rc=$?
  rm -rf "$tmp"
  return "$rc"
}

ensure_brew() {
  [ "$HOST_OS" = "Darwin" ] || return 0
  local mode="${DOTFILES_BREW:-auto}"
  if brew_shellenv; then
    case "$(command -v brew)" in
      "$HOME"/.homebrew/*) write_brew_mode user ;;
      *) write_brew_mode system ;;
    esac
    ok "Homebrew $(brew --version 2>/dev/null | head -1 | awk '{print $2}') at $(brew --prefix)"
    # A stale checkout on the retired master branch makes every brew call fail.
    if grep -q "master branch is no longer supported" <<<"$(brew --version 2>&1)"; then
      info "Homebrew is on the retired 'master' branch; migrating with brew update..."
      brew update --force --quiet || warn "brew update failed; run it manually"
    fi
    return 0
  fi
  if [ "$mode" = "none" ]; then
    write_brew_mode none
    warn "DOTFILES_BREW=none: skipping Homebrew. GUI apps will be listed for manual install."
    return 0
  fi
  if [ "$mode" = "auto" ] || [ "$mode" = "system" ]; then
    if [ "$HOST_ADMIN" = 1 ]; then
      if install_brew_system && brew_shellenv; then
        write_brew_mode system
        ledger_add homebrew "$HOST_BREW_PREFIX"
        ok "Homebrew installed at $(brew --prefix)"
        return 0
      fi
      if [ "$BREW_FAIL" = sudo ]; then
        warn "Root cause: you are an admin, but sudo needs a password and no terminal is attached to ask."
        warn "Run the install from a terminal, or install Homebrew first (https://brew.sh), then re-run."
      else
        warn "Root cause: Homebrew's own installer failed (its error is just above)."
        warn "If it says 'Insufficient permissions' or 'Need sudo access', a privilege manager"
        warn "(e.g. CyberArk EPM / Jamf) may need just-in-time elevation first."
      fi
      [ "$mode" = "system" ] && die "System Homebrew install failed (DOTFILES_BREW=system)." \
        "Request admin elevation (Self Service / IT), then re-run." \
        "Or re-run with DOTFILES_BREW=user to install Homebrew in ~/.homebrew without admin."
    else
      warn "Root cause: user '$(id -un)' is not an administrator, so Homebrew cannot create $HOST_BREW_PREFIX."
      [ "$mode" = "system" ] && die "System Homebrew needs an admin account." \
        "Ask IT to grant admin or preinstall Homebrew, then re-run." \
        "Or re-run with DOTFILES_BREW=user (no admin needed)."
    fi
    info "Falling back to a per-user Homebrew in ~/.homebrew (DOTFILES_BREW=user)."
  fi
  if install_brew_user && brew_shellenv; then
    write_brew_mode user
    ledger_add homebrew "$HOME/.homebrew"
    ok "Homebrew installed at ~/.homebrew (casks go to ~/Applications)"
    return 0
  fi
  write_brew_mode none
  warn "Homebrew unavailable. Continuing: mise still installs every CLI tool; GUI apps are"
  warn "reported at the end. Fix: install Xcode CLT (xcode-select --install) and re-run."
}

# ---------------------------------------------------------------------------
# Linux primitives (dnf/apt). Needs sudo; asks once.
# ---------------------------------------------------------------------------
ensure_linux_primitives() {
  [ "$HOST_OS" = "Linux" ] || return 0
  local pkgs_dnf="git curl zsh flatpak python3 tar gzip unzip xz fontconfig findutils which diffutils"
  local pkgs_apt="git curl zsh flatpak python3 tar gzip unzip xz-utils fontconfig findutils debianutils diffutils"
  local missing=0 p
  for p in git curl zsh python3 tar unzip fc-cache; do have "$p" || missing=1; done
  if [ "$missing" = 0 ]; then
    ok "base packages present"
    return 0
  fi
  sudo_prime "install base packages with the system package manager" ||
    die "Cannot use sudo to install base packages." \
      "Run as a user in the wheel/sudo group, or install manually: $pkgs_dnf"
  if have dnf; then
    step "Installing base packages (dnf)"
    # fedora-cisco-openh264 often times out and aborts the transaction.
    # shellcheck disable=SC2086
    sudo dnf install -y --disablerepo=fedora-cisco-openh264 $pkgs_dnf
  elif have apt-get; then
    step "Installing base packages (apt)"
    sudo apt-get update -qq
    # shellcheck disable=SC2086
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $pkgs_apt
  else
    die "Unsupported Linux distribution '$HOST_DISTRO' (no dnf or apt)." \
      "Install: $pkgs_dnf — then re-run."
  fi
}

# ---------------------------------------------------------------------------
# mise: owns every runtime and CLI (prebuilt binaries, per-user, no admin).
# ---------------------------------------------------------------------------
# Network helper: retries transient failures, and on a final failure names
# the cause from curl's exit code instead of a bare "curl: (56)".
net_cause() {
  case "$1" in
    6) echo "DNS lookup failed (offline, or VPN/DNS not ready)" ;;
    7) echo "connection refused or blocked (firewall/proxy)" ;;
    22) echo "the server returned an HTTP error (URL moved or rate-limited)" ;;
    28) echo "timed out (slow or flaky network, VPN reconnecting)" ;;
    35 | 60) echo "TLS failed (corporate proxy CA not trusted)" ;;
    52 | 56) echo "the connection dropped mid-download (flaky network or proxy)" ;;
    *) echo "curl exit $1" ;;
  esac
}

fetch() { # fetch <url> <out-file>
  local rc=0
  curl --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 20 \
    -fsSL "$1" -o "$2" || rc=$?
  [ "$rc" = 0 ] && return 0
  die "Download failed: $1" "Cause: $(net_cause "$rc")." \
    "Check: curl -I $1" "Then re-run the same command; finished steps are skipped."
}

ensure_mise() {
  export PATH="$HOME/.local/bin:$HOME/.local/share/mise/shims:$PATH"
  if ! have mise; then
    step "Installing mise"
    local tmp
    tmp="$(mktemp -d)"
    fetch https://mise.run "$tmp/mise.sh"
    # Quiet: the installer's progress bar is noise in logs. Shown on failure.
    MISE_QUIET=1 sh "$tmp/mise.sh" >"$tmp/log" 2>&1 || {
      tail -5 "$tmp/log" >&2
      die "mise installer failed." "Cause: see the lines above." "Re-run; or install by hand: curl https://mise.run | sh"
    }
    rm -rf "$tmp"
    ledger_add mise "$HOME/.local/bin/mise"
  fi
  have mise || die "mise did not install into ~/.local/bin." "Check the output above; try: curl https://mise.run | sh"
  ok "mise $(mise --version 2>/dev/null | awk '{print $1}')"
}

# The package dispatcher parses TOML with Python's tomllib (3.11+).
ensure_tomllib_python() {
  if python3 -c 'import tomllib' 2>/dev/null; then return 0; fi
  step "Installing Python via mise (manifests need Python 3.11+)"
  # -q: no "installed but not activated" warning; chezmoi's mise config activates it.
  mise -q install python@latest --yes
  local py_root
  py_root="$(mise where python@latest 2>/dev/null || true)"
  [ -n "$py_root" ] && export PATH="$py_root/bin:$PATH"
  hash -r
  python3 -c 'import tomllib' 2>/dev/null ||
    die "python3 still lacks tomllib after mise install." "Run: mise install python@latest && mise use -g python@latest"
  ok "python $(python3 -c 'import platform; print(platform.python_version())')"
}

ensure_zinit() {
  local zinit_home="${XDG_DATA_HOME:-$HOME/.local/share}/zinit/zinit.git"
  [ -d "$zinit_home" ] && return 0
  have git || return 0
  mkdir -p "$(dirname "$zinit_home")"
  if git clone -q --depth 1 https://github.com/zdharma-continuum/zinit.git "$zinit_home"; then
    ledger_add zinit "$(dirname "$zinit_home")"
    ok "zinit installed"
  else
    warn "zinit clone failed (shell plugins load on next run)"
  fi
}

ensure_chezmoi() {
  if have chezmoi; then return 0; fi
  step "Installing chezmoi into ~/.local/bin"
  [ -d "$HOME/.local/bin" ] || ledger_add dir "$HOME/.local/bin"
  mkdir -p "$HOME/.local/bin"
  # Through mise first: prebuilt, checksummed, retried. get.chezmoi.io is the fallback.
  local bin=""
  if mise -q install chezmoi@latest --yes >/dev/null 2>&1; then
    bin="$(mise x chezmoi@latest -- sh -c 'command -v chezmoi' 2>/dev/null || true)"
  fi
  if [ -n "$bin" ] && [ -x "$bin" ]; then
    ln -sf "$bin" "$HOME/.local/bin/chezmoi"
  else
    local tmp
    tmp="$(mktemp -d)"
    fetch https://get.chezmoi.io "$tmp/chezmoi.sh"
    sh "$tmp/chezmoi.sh" -b "$HOME/.local/bin" >/dev/null 2>&1 || true
    rm -rf "$tmp"
  fi
  hash -r
  have chezmoi || die "chezmoi install failed." "Re-run; or by hand: mise use -g chezmoi@latest"
  ledger_add chezmoi-bin "$HOME/.local/bin/chezmoi"
  ok "chezmoi $(chezmoi --version 2>/dev/null | awk '{print $3}' | tr -d ,)"
}

bootstrap_primitives() {
  ensure_brew
  ensure_linux_primitives
  ensure_mise
  ensure_tomllib_python
  ensure_zinit
}

# ---------------------------------------------------------------------------
# Run state: log, step journal, ledger, keep-awake.
#   ~/.local/state/dotfiles/install-<time>.log  full output of each run
#   ~/.local/state/dotfiles/journal              one line per step start/done
#   ~/.local/state/dotfiles/ledger.tsv           what this installer added
#   ~/.local/state/dotfiles/backup/<time>/       files chezmoi replaced
# A run killed hard (sleep, SIGKILL, power) leaves a step started but not
# done; the next run says where it stopped and offers resume or fresh.
# ---------------------------------------------------------------------------
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/dotfiles"
JOURNAL="$STATE_DIR/journal"
LEDGER="$STATE_DIR/ledger.tsv"
RUN_ID=""
RUN_LOG=""
LAST_RUN=""
CURRENT_STEP=""
STEP_NO=0
STEP_TOTAL=0

journal() { printf '%s\t%s\t%s\n' "$(date +%s)" "$1" "${2:-}" >>"$JOURNAL"; }

# ledger_add <kind> <name> [detail]: record something this installer created.
ledger_add() {
  mkdir -p "$STATE_DIR"
  local line
  line="$(printf '%s\t%s\t%s' "$1" "$2" "${3:-}")"
  grep -qxF "$line" "$LEDGER" 2>/dev/null || printf '%s\n' "$line" >>"$LEDGER"
}
ledger_has() { awk -F'\t' -v k="$1" -v n="$2" '$1 == k && $2 == n { f = 1 } END { exit !f }' "$LEDGER" 2>/dev/null; }

# Folders the dotfiles and their run scripts write to. A snapshot before
# `chezmoi apply` and a diff after it record every file and folder the apply
# created (skills, rules, IDE keys, launch agents), not only chezmoi's own.
SNAP_BEFORE="$STATE_DIR/snapshot-before-apply"
snapshot_roots() {
  local r
  local as="$HOME/Library/Application Support"
  for r in "$HOME/.config" "$HOME/.cursor" "$HOME/.claude" "$HOME/.gemini" "$HOME/.codex" \
    "$HOME/.local" "$HOME/.docker" "$HOME/Library/LaunchAgents" \
    "$as/Code" "$as/Cursor" "$as/Antigravity" "$as/Antigravity IDE" "$as/Zed"; do
    [ -e "$r" ] && printf '%s\n' "$r"
  done
  return 0
}
snapshot() { # snapshot <out>: every path under the roots, sorted
  local roots=() d="${XDG_DATA_HOME:-$HOME/.local/share}"
  while IFS= read -r r; do roots+=("$r"); done < <(snapshot_roots)
  if [ "${#roots[@]}" -eq 0 ]; then
    : >"$1"
    return 0
  fi
  # Big trees the ledger already removes whole are skipped (fast, no noise).
  find "${roots[@]}" \( -path "$d/mise" -o -path "$d/zinit" -o -path "$d/chezmoi" \
    -o -path "$STATE_DIR" -o -path "$HOME/.local/state" \) -prune -o -print 2>/dev/null |
    LC_ALL=C sort >"$1"
}
# ledger_new_since <before>: record paths that did not exist in <before>.
ledger_new_since() {
  local before="$1" now p
  [ -f "$before" ] || return 0
  now="$(mktemp)"
  snapshot "$now"
  while IFS= read -r p; do
    case "$p" in "$STATE_DIR"*) continue ;; esac
    if [ -d "$p" ] && [ ! -L "$p" ]; then
      ledger_has dir "$p" || ledger_add dir "$p"
    else ledger_has file "$p" || ledger_has backup "$p" || ledger_add file "$p"; fi
  done < <(LC_ALL=C comm -13 "$before" "$now")
  rm -f "$now" "$before"
}

# last_run_state: prints "<started-epoch>\t<step>\t<log>" when the previous
# run did not finish, nothing when it did (or there was none).
last_run_state() {
  [ -f "$JOURNAL" ] || return 0
  awk -F'\t' '
    $2 == "run"      { t = $1; lg = $3; n = 0; fin = 0 }
    $2 == "start"    { s[++n] = $3 }
    $2 == "done"     { if (n > 0 && s[n] == $3) n-- }
    $2 == "finished" { fin = 1 }
    END { if (t != "" && !fin) printf "%s\t%s\t%s\n", t, (n == 0 ? "start-up" : s[n]), lg }
  ' "$JOURNAL"
}

run_start() {
  mkdir -p "$STATE_DIR"
  # Read the previous run before this one is journalled.
  LAST_RUN="$(last_run_state)"
  RUN_ID="$(date +%Y%m%d-%H%M%S)"
  RUN_LOG="$STATE_DIR/install-$RUN_ID.log"
  # Everything from here is also written to the log, so a run that dies
  # (closed terminal, sleep) still leaves the full output behind.
  exec > >(tee -a "$RUN_LOG") 2>&1
  journal run "$RUN_LOG"
  # A run killed during `chezmoi apply` left its snapshot: record what it created.
  ledger_new_since "$SNAP_BEFORE"
  trap 'run_exit $?' EXIT
}

run_exit() {
  local rc="$1"
  [ -n "${_AWAKE_PID:-}" ] && kill "$_AWAKE_PID" 2>/dev/null
  [ -n "${_SUDO_KEEPALIVE_PID:-}" ] && kill "$_SUDO_KEEPALIVE_PID" 2>/dev/null
  if [ "$rc" -eq 0 ]; then
    journal finished
  else
    journal failed "${CURRENT_STEP:-start-up} (exit $rc)"
    printf '\n    Stopped during: %s. Full log: %s\n' "${CURRENT_STEP:-start-up}" "$RUN_LOG" >&2
    printf '    Re-run the same command to resume, or with DOTFILES_FRESH=1 to undo and start over.\n' >&2
  fi
}

# phase <label> <function>: numbered step, journalled, timed.
phase() {
  local label="$1" t0
  shift
  STEP_NO=$((STEP_NO + 1))
  CURRENT_STEP="$label"
  journal start "$label"
  step "[$STEP_NO/$STEP_TOTAL] $label"
  t0="$(date +%s)"
  "$@"
  journal "done" "$label"
  info "($label: $(($(date +%s) - t0))s)"
}

# Keep the machine awake for the whole run: sleep killed a first install
# midway. caffeinate needs no admin; closing the lid on battery still sleeps.
_AWAKE_PID=""
keep_awake() {
  if [ "$HOST_OS" = Darwin ] && have caffeinate; then
    caffeinate -dims -w $$ &
    _AWAKE_PID=$!
    info "Keeping this Mac awake until the install ends (on battery, keep the lid open)."
  elif have systemd-inhibit; then
    systemd-inhibit --what=idle:sleep --who=dotfiles --why="installing dotfiles" \
      --mode=block sleep 86400 >/dev/null 2>&1 &
    _AWAKE_PID=$!
    info "Blocking sleep until the install ends."
  fi
}

# ---------------------------------------------------------------------------
# Uninstall: remove only what the ledger says this installer added, restore
# the files chezmoi replaced. Dry run unless --yes. Machines set up before
# the ledger existed get an inferred list (report.tsv + chezmoi managed).
# ---------------------------------------------------------------------------
UN_YES=0
UN_HOMEBREW=0
un_do() { # un_do <description> <cmd...>
  local what="$1"
  shift
  if [ "$UN_YES" = 1 ]; then
    if "$@" >/dev/null 2>&1; then ok "$what"; else warn "could not: $what (run: $*)"; fi
  else
    info "would: $what"
  fi
}

# Build the list of things to undo: the ledger, or an inferred one.
uninstall_plan() {
  if [ -s "$LEDGER" ]; then
    cat "$LEDGER"
    return 0
  fi
  # No ledger: set up by an older installer. Only rows the dispatcher marked
  # "installed" were installed by it ("present" ones were already there).
  local report="$STATE_DIR/report.tsv" src
  if [ -f "$report" ]; then
    awk -F'\t' '$1 == "ok" && $4 == "installed" && ($2 == "brew" || $2 == "cask") {
      printf "%s\t%s\tinferred\n", ($2 == "brew" ? "formula" : "cask"), $3 }' "$report"
  fi
  src="${XDG_DATA_HOME:-$HOME/.local/share}/chezmoi"
  if [ -d "$src" ] && [ ! -L "$src" ]; then printf 'chezmoi-source\t%s\tinferred\n' "$src"; fi
  if have chezmoi; then
    chezmoi managed --path-style absolute --include files,symlinks 2>/dev/null |
      while IFS= read -r f; do printf 'file\t%s\tinferred\n' "$f"; done
  fi
  [ -x "$HOME/.local/bin/mise" ] && printf 'mise\t%s\tinferred\n' "$HOME/.local/bin/mise"
  [ -L "$HOME/.local/bin/chezmoi" ] || [ -x "$HOME/.local/bin/chezmoi" ] &&
    printf 'chezmoi-bin\t%s\tinferred\n' "$HOME/.local/bin/chezmoi"
  [ -d "${XDG_DATA_HOME:-$HOME/.local/share}/zinit" ] &&
    printf 'zinit\t%s\tinferred\n' "${XDG_DATA_HOME:-$HOME/.local/share}/zinit"
  return 0
}

uninstall_all() {
  local plan kind name detail inferred=0
  plan="$(uninstall_plan)"
  if [ -z "$plan" ]; then
    ok "Nothing to undo: no ledger and no dotfiles found."
    return 0
  fi
  grep -q $'\tinferred$' <<<"$plan" && inferred=1
  if [ "$UN_YES" = 1 ]; then step "Undoing the dotfiles install"; else step "Undo plan (dry run; nothing changes without --yes)"; fi
  if [ "$inferred" = 1 ]; then
    warn "No ledger (installed by an older version): this list is inferred."
    warn "Files it lists are removed, not restored: their earlier versions were not backed up."
  fi
  brew_shellenv 2>/dev/null || true

  # 1. Background jobs and VMs first, while their tools still exist.
  if [ "$HOST_OS" = Darwin ]; then
    if launchctl print "gui/$(id -u)/com.dotfiles.update" >/dev/null 2>&1; then
      un_do "stop the weekly update job" launchctl bootout "gui/$(id -u)/com.dotfiles.update"
    fi
  elif have systemctl && systemctl --user is-enabled dotfiles-update.timer >/dev/null 2>&1; then
    un_do "stop the weekly update timer" systemctl --user disable --now dotfiles-update.timer
  fi
  while IFS=$'\t' read -r kind name detail; do
    [ "$kind" = podman-machine ] || continue
    have podman && un_do "remove Podman machine $name (its containers and images)" podman machine rm -f "$name"
  done <<<"$plan"

  # 2. Apps and formulae this installer added (never ones that were there).
  local casks=() formulae=()
  while IFS=$'\t' read -r kind name detail; do
    case "$kind" in cask) casks+=("$name") ;; formula) formulae+=("$name") ;; esac
  done <<<"$plan"
  if have brew; then
    [ "${#casks[@]}" -gt 0 ] && un_do "uninstall apps: ${casks[*]}" brew uninstall --cask --force "${casks[@]}"
    [ "${#formulae[@]}" -gt 0 ] && un_do "uninstall formulae: ${formulae[*]}" brew uninstall --force "${formulae[@]}"
    [ "${#formulae[@]}" -gt 0 ] && un_do "remove unused dependencies" brew autoremove
  fi

  # 3. Files: restore what chezmoi replaced, remove what it created.
  local restored=0 removed=0
  while IFS=$'\t' read -r kind name detail; do
    case "$kind" in
      backup)
        if [ "$UN_YES" = 1 ]; then
          rm -rf "$name" && mkdir -p "$(dirname "$name")" && cp -pR "$detail" "$name" && restored=$((restored + 1))
        else info "would: restore $name"; fi
        ;;
      file)
        if [ "$UN_YES" = 1 ]; then
          { [ -e "$name" ] || [ -L "$name" ]; } && rm -f "$name" && removed=$((removed + 1))
        else info "would: remove $name"; fi
        ;;
    esac
  done <<<"$plan"
  # Folders the install created, deepest first; only removed when empty.
  local dirs=0 d
  while IFS= read -r d; do
    [ -n "$d" ] || continue
    if [ "$UN_YES" = 1 ]; then
      rmdir "$d" 2>/dev/null && dirs=$((dirs + 1))
    else info "would: remove folder $d (if empty)"; fi
  done < <(awk -F'\t' '$1 == "dir" { print length($2) "\t" $2 }' <<<"$plan" | sort -rn | cut -f2-)
  [ "$UN_YES" = 1 ] && ok "files: $restored restored, $removed removed; $dirs empty folder(s) removed"

  # 4. Tools and checkouts this installer put in place.
  local data="${XDG_DATA_HOME:-$HOME/.local/share}"
  while IFS=$'\t' read -r kind name detail; do
    case "$kind" in
      chezmoi-source)
        if [ -L "$name" ]; then
          info "keeping $name (a symlink to your own checkout)"
        else un_do "remove the dotfiles checkout $name" rm -rf "$name"; fi
        ;;
      mise) un_do "remove mise and every tool it installed" rm -rf "$name" "$data/mise" "$HOME/.cache/mise" "$HOME/Library/Caches/mise" ;;
      chezmoi-bin) un_do "remove chezmoi" rm -f "$name" ;;
      zinit) un_do "remove zinit and shell plugins" rm -rf "$name" ;;
    esac
  done <<<"$plan"
  if [ -d "${XDG_CONFIG_HOME:-$HOME/.config}/chezmoi" ]; then
    un_do "remove chezmoi's config and state" rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/chezmoi"
  fi

  # 5. Homebrew itself: only when asked and only if this installer added it.
  if [ "$UN_HOMEBREW" = 1 ]; then
    local prefix
    prefix="$(awk -F'\t' '$1 == "homebrew" { print $2 }' <<<"$plan" | tail -1)"
    if [ -z "$prefix" ]; then
      warn "Homebrew kept: no record that this installer added it."
    elif [ "$UN_YES" = 1 ]; then
      local tmp
      tmp="$(mktemp -d)"
      fetch https://raw.githubusercontent.com/Homebrew/install/HEAD/uninstall.sh "$tmp/u.sh"
      info "Homebrew's uninstaller asks for your password."
      /bin/bash "$tmp/u.sh" --path="$prefix" <"${DOTFILES_TTY:-/dev/tty}" || warn "Homebrew uninstall failed; see above"
      rm -rf "$tmp"
    else
      info "would: uninstall Homebrew from $prefix (its official uninstaller)"
    fi
  elif grep -q $'^homebrew\t' <<<"$plan"; then
    info "Homebrew kept (it is reused on reinstall; add --homebrew to remove it too)."
  fi

  if [ "$UN_YES" = 1 ]; then
    local keep
    keep="$STATE_DIR/undone-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$keep"
    for f in "$LEDGER" "$JOURNAL" "$STATE_DIR/report.tsv"; do [ -f "$f" ] && mv "$f" "$keep/"; done
    ok "Undone. Ledger, journal and report kept in $keep"
  else
    info ""
    info "Nothing changed. To do it: dotfiles-uninstall --yes   (add --homebrew to remove Homebrew too)"
  fi
}

uninstall_main() {
  local a
  for a in "$@"; do
    case "$a" in
      --yes | -y) UN_YES=1 ;;
      --homebrew) UN_HOMEBREW=1 ;;
      uninstall) ;;
      -h | --help)
        echo "usage: dotfiles-uninstall [--yes] [--homebrew]"
        echo "  Lists what the dotfiles installer added; --yes removes it and restores replaced files."
        return 0
        ;;
      *) die "Unknown option: $a" "Use: dotfiles-uninstall [--yes] [--homebrew]" ;;
    esac
  done
  detect_host
  uninstall_all
}

# Before installing: say where the last run stopped; resume, or undo first.
resume_or_fresh() {
  local last t step log answer=""
  last="${LAST_RUN-}"
  [ -n "$RUN_ID" ] || last="$(last_run_state)"
  if [ "${DOTFILES_FRESH:-0}" = 1 ]; then
    answer=f
  elif [ -n "$last" ]; then
    IFS=$'\t' read -r t step log <<<"$last"
    warn "The last install ($(date -r "$t" '+%d %b %H:%M' 2>/dev/null || date -d "@$t" '+%d %b %H:%M' 2>/dev/null)) stopped during: $step"
    [ -n "$log" ] && warn "Its log: $log"
    if tty_available; then
      printf '    [R]esume where it stopped, or [F]resh: undo what it installed, then start over? [R/f] ' >/dev/tty
      read -r answer </dev/tty || answer=""
    fi
  fi
  case "$answer" in
    f | F | fresh)
      step "Fresh start: undoing the earlier install first"
      UN_YES=1
      uninstall_all
      hash -r
      ;;
    *) [ -n "$last" ] && info "Resuming: finished steps are skipped." ;;
  esac
  return 0
}

main() {
  case "${1:-}" in uninstall)
    uninstall_main "$@"
    return
    ;;
  esac
  [ "${DOTFILES_UNINSTALL:-0}" = 1 ] && {
    uninstall_main "$@"
    return
  }
  detect_host
  [ "${DOTFILES_CHECK:-0}" = 1 ] || run_start
  print_host_report
  preflight
  if [ "${DOTFILES_CHECK:-0}" = 1 ]; then
    step "Plan (DOTFILES_CHECK=1, nothing changed)"
    if [ "$HOST_OS" = "Darwin" ]; then
      if have brew || [ -x "$HOST_BREW_PREFIX/bin/brew" ]; then
        info "Homebrew: present"
      elif [ "$HOST_ADMIN" = 1 ]; then
        info "Homebrew: install into $HOST_BREW_PREFIX (official installer; it asks for your password)"
      elif clt_installed; then
        info "Homebrew: per-user install into ~/.homebrew (not admin)"
      else
        info "Homebrew: skipped (not admin, no Xcode CLT); GUI apps reported for manual install"
      fi
    fi
    info "mise: $(have mise && echo present || echo 'install into ~/.local/bin')"
    info "chezmoi: $(have chezmoi && echo present || echo 'install into ~/.local/bin')"
    info "Then: chezmoi init --apply ${DOTFILES_REPO:-sdc224/dotfiles}"
    return 0
  fi
  keep_awake
  resume_or_fresh
  STEP_TOTAL=6
  if [ "$HOST_OS" = Darwin ]; then phase "Homebrew" ensure_brew; else phase "Base packages" ensure_linux_primitives; fi
  phase "mise" ensure_mise
  phase "Python for the manifests" ensure_tomllib_python
  phase "zinit (shell plugins)" ensure_zinit
  phase "chezmoi" ensure_chezmoi
  phase "Dotfiles, apps and tools (chezmoi apply)" apply_dotfiles
  printf '\n    Log of this run: %s\n' "$RUN_LOG"
}

# Back up every file chezmoi is about to replace (first time it is seen), and
# record the ones it creates, so dotfiles-uninstall can put things back.
backup_targets() {
  local dir="$STATE_DIR/backup/$RUN_ID" f n=0
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    ledger_has file "$f" || ledger_has backup "$f" && continue
    if [ -e "$f" ] || [ -L "$f" ]; then
      mkdir -p "$dir$(dirname "$f")"
      cp -pR "$f" "$dir$f" && ledger_add backup "$f" "$dir$f" && n=$((n + 1))
    else
      ledger_add file "$f"
    fi
  done < <(chezmoi managed --path-style absolute --include files,symlinks 2>/dev/null)
  [ "$n" -gt 0 ] && info "Backed up $n existing file(s) chezmoi replaces: $dir"
  return 0
}

# `chezmoi init` never updates a checkout that is already there, so a second
# run would apply the scripts from the first attempt. Pull it first; a
# symlinked checkout is someone's working copy and is left alone.
refresh_source() { # refresh_source <src> <init args...>
  local src="$1" up=(update --apply=false --no-tty)
  shift
  [ -L "$src" ] && return 0
  [ -d "$src/.git" ] || return 0
  case " $* " in *" --use-builtin-git=true "*) up+=(--use-builtin-git=true) ;; esac
  if chezmoi "${up[@]}" </dev/null; then
    info "Updated the dotfiles checkout from an earlier run"
  else
    warn "Could not update $src (offline or local changes); applying it as it is. DOTFILES_FRESH=1 starts clean."
  fi
}

apply_dotfiles() {
  local repo="${DOTFILES_REPO:-https://github.com/sdc224/dotfiles.git}"
  local src="${XDG_DATA_HOME:-$HOME/.local/share}/chezmoi" new_src=0
  [ -e "$src" ] || new_src=1
  local args=(init --no-tty)
  [ -n "${DOTFILES_BRANCH:-}" ] && args+=(--branch "$DOTFILES_BRANCH")
  [ -n "${DOTFILES_PROFILE:-}" ] && args+=(--promptChoice "Machine profile=$DOTFILES_PROFILE")
  # Fresh Macs ship a /usr/bin/git stub that only opens the CLT dialog.
  if [ "$HOST_OS" = "Darwin" ] && ! have git && ! clt_installed; then args+=(--use-builtin-git=true); fi
  export DOTFILES_INSTALLER=1 # bootstrap hook skips the repeated host report
  info "Source: $repo"
  local in=/dev/null
  if tty_available; then
    in=/dev/tty
  else
    # No terminal (CI, scheduler, piped without a TTY): prompts would hit EOF
    # and abort the install. Use the defaults; change them later with dotfiles-init.
    info "No terminal for prompts: using defaults (profile ${DOTFILES_PROFILE:-default}). Change later: dotfiles-init"
    args+=(--promptDefaults)
  fi
  chezmoi "${args[@]}" "$repo" <"$in"
  [ "$new_src" = 1 ] && ledger_add chezmoi-source "$src"
  [ "$new_src" = 1 ] || refresh_source "$src" "${args[@]}"
  backup_targets
  snapshot "$SNAP_BEFORE"
  local rc=0
  chezmoi apply --no-tty <"$in" || rc=$?
  ledger_new_since "$SNAP_BEFORE"
  return "$rc"
}

if [ "${DOTFILES_LIB_ONLY:-0}" != 1 ]; then
  main "$@"
fi
