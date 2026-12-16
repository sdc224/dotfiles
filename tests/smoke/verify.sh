#!/usr/bin/env bash
# Post-apply assertions for smoke runs. Sourced by run.sh after mise activate.
# shellcheck shell=bash

verify_profile() {
  local profile="$1"
  log "verifying profile=$profile os=$SMOKE_OS"

  # --- always: managed shell + core mise tools ---
  assert_file "$HOME/.zshrc"
  assert_file "$HOME/.config/mise/config.toml"
  assert_file "$HOME/.config/ghostty/config"
  assert_executable "$HOME/.local/bin/dotfiles-doctor"
  assert_executable "$HOME/.local/bin/dotfiles-sync"
  assert_executable "$HOME/.local/bin/dotfiles-auto-update"
  assert_executable "$HOME/.local/bin/dotfiles-init"
  assert_executable "$HOME/.local/bin/dotfiles-help"
  assert_ok "dotfiles-help --short" bash -c '"$HOME/.local/bin/dotfiles-help" --short | grep -q .'

  # Config written with the new data keys, and the per-folder git identity.
  for key in profile name email personal_email work_email is_work; do
    assert_ok "chezmoi data key $key" grep -Eq "^ *${key} = " "$HOME/.config/chezmoi/chezmoi.toml"
  done
  assert_file "$HOME/.config/git/personal.gitconfig"
  assert_ok "git includeIf for ~/Programming/Personal" \
    grep -q 'gitdir:~/Programming/Personal/' "$HOME/.gitconfig"

  # Workspace layout (run_once_after_25-workspace)
  assert_file "$HOME/Programming/Personal"
  assert_file "$HOME/Programming/Playground"

  # Zed (settings + keymap) and Ghostty
  assert_file "$HOME/.config/zed/settings.json"
  assert_file "$HOME/.config/zed/keymap.json"
  assert_ok "ghostty config uses Dracula" grep -q '^theme = Dracula' "$HOME/.config/ghostty/config"

  # mise owns the CLIs that used to be brew formulae
  assert_version "tldr (mise tealdeer)" tldr --version
  assert_version "protoc (mise)" protoc --version

  assert_version "git" git --version
  assert_version "zsh" zsh --version
  assert_version "node (mise)" node -v
  assert_version "python (mise)" python --version
  assert_version "rg (mise)" rg --version
  assert_version "starship (mise)" starship --version
  assert_version "gh (mise)" gh --version
  assert_version "chezmoi (mise or bootstrap)" chezmoi --version

  # Hooks record results instead of failing the apply: nothing may have failed.
  assert_report_no_failures

  # PATH / cd-style layout checks
  assert_file "$HOME/.local/share/chezmoi"
  assert_ok "mise ls runs" mise ls
  assert_ok "dotfiles-doctor non-interactive" bash -c \
    'HOME="$HOME" PATH="$PATH" "$HOME/.local/bin/dotfiles-doctor" >/tmp/dotfiles-doctor.out 2>&1 || true; test -s /tmp/dotfiles-doctor.out'

  case "$SMOKE_OS" in
  Darwin)
    verify_macos_common
    ;;
  Linux)
    verify_linux_common
    ;;
  esac

  case "$profile" in
  personal)
    if [ "$SMOKE_OS" = "Darwin" ]; then
      verify_macos_personal
    else
      verify_linux_personal
    fi
    ;;
  work)
    if [ "$SMOKE_OS" = "Darwin" ]; then
      verify_macos_work
    else
      verify_linux_work
    fi
    ;;
  esac
}

verify_linux_common() {
  # IDE keybindings land under Linux XDG paths (generated keybindings.linux.json)
  assert_file "$HOME/.config/Code/User/keybindings.json"
  assert_file "$HOME/.config/Cursor/User/keybindings.json"
  assert_file "$HOME/.config/Antigravity IDE/User/keybindings.json"

  # Skills / rules (Linux -> Gemini / Antigravity)
  assert_file "$HOME/.gemini/GEMINI.md"
}

verify_macos_common() {
  local base="$HOME/Library/Application Support"
  assert_file "$base/Code/User/keybindings.json"
  assert_file "$base/Cursor/User/keybindings.json"
  assert_file "$base/Antigravity IDE/User/keybindings.json"
  # Removed apps get no keybindings folder.
  assert_no_path "$base/Windsurf/User/keybindings.json"

  # macOS rules targets (Cursor .mdc + Claude)
  assert_file "$HOME/.cursor/rules"
  assert_file "$HOME/.claude/CLAUDE.md"

  # Shared brew formulae (shared.toml): real installs, not stubs
  ensure_brew_on_path
  require_cmd brew
  assert_brew_formula git
  assert_brew_formula duti
  # Moved to mise
  assert_no_brew_formula tealdeer
  assert_no_brew_formula docker
  assert_no_brew_formula protobuf
  assert_no_brew_formula awscli

  # Shared casks. Brew may not own the app (MDM/DMG), so check the dispatcher
  # report, which counts apps already installed outside Homebrew.
  local cask
  for cask in ghostty visual-studio-code zed grok-build-app grok-build \
    font-jetbrains-mono-nerd-font font-meslo-lg-nerd-font; do
    assert_report_ok cask "$cask"
  done
  # Not approved / renamed: never installed.
  for cask in intellij-idea jetbrains-toolbox postman windsurf devin-desktop cursor; do
    assert_no_brew_cask "$cask"
  done
}

verify_linux_personal() {
  # Personal Fedora overlay (dnf) - see personal.toml
  assert_version "neovim" nvim --version
  assert_ok "distrobox package present" rpm -q distrobox
  assert_ok "docker-ce package present" rpm -q docker-ce
  assert_version "docker CLI" docker --version

  # Ghostty via scottames/ghostty COPR repo drop (run_after_15-linux-apps)
  assert_ok "ghostty on PATH" bash -c 'command -v ghostty >/dev/null'

  # Personal has no flatpaks (Postman is not approved).
  if command -v flatpak &>/dev/null && flatpak info com.getpostman.Postman &>/dev/null; then
    fail "flatpak Postman should not be installed"
  fi
  log "ok: no Postman flatpak"

  # Work-gated mise tool must be absent
  assert_missing "kubectl work-only" kubectl
  assert_no_path "$HOME/Programming/Work"

  # Work agent rule must not be active
  if grep -q 'DXS' "$HOME/.gemini/GEMINI.md" 2>/dev/null; then
    fail "personal GEMINI.md still contains DXS/work rule markers"
  fi
  assert_ok "personal commits rule active" \
    grep -q 'No Jira key' "$HOME/.gemini/GEMINI.md"
}

verify_macos_personal() {
  # personal.toml adds Antigravity; the work overlay must not leak
  local cask
  for cask in antigravity antigravity-ide antigravity-cli; do
    assert_report_ok cask "$cask"
  done
  assert_no_brew_formula mysql
  assert_missing "kubectl work-only" kubectl
  assert_no_path "$HOME/Programming/Work"

  assert_file "$HOME/.cursor/rules/personal-commits.mdc"
  if [ -e "$HOME/.cursor/rules/commit-pr-jira.mdc" ]; then
    fail "work Cursor rule present on personal profile"
  fi
  assert_ok "personal commits rule active" \
    grep -q 'No Jira key' "$HOME/.cursor/rules/personal-commits.mdc"
  if grep -q 'DXS' "$HOME/.claude/CLAUDE.md" 2>/dev/null; then
    fail "personal CLAUDE.md still contains DXS/work rule markers"
  fi
}

verify_linux_work() {
  # Work overlay on Fedora has empty [dnf] - brew/cask apps are Mac-only.
  # Smoke proves our Linux-visible work gates, not Intelligent Hub / MDM apps.
  assert_version "kubectl (work mise)" kubectl version --client
  assert_file "$HOME/Programming/Work"
  assert_ok "git includeIf for ~/Programming/Work" \
    grep -q 'gitdir:~/Programming/Work/' "$HOME/.gitconfig"

  # Personal-only packages must not come from the work overlay merge
  if command -v nvim &>/dev/null; then
    fail "neovim should not install on work profile (personal.toml only)"
  fi
  log "ok: neovim absent on work"
  if rpm -q distrobox &>/dev/null; then
    fail "distrobox should not install on work profile"
  fi
  log "ok: distrobox absent on work"
  if rpm -q docker-ce &>/dev/null; then
    fail "docker-ce should not install on work profile (personal.toml only)"
  fi
  log "ok: docker-ce absent on work"

  assert_ok "work DXS rule active" grep -q 'DXS' "$HOME/.gemini/GEMINI.md"
}

verify_macos_work() {
  local cask
  for cask in antigravity antigravity-ide antigravity-cli; do
    assert_no_brew_cask "$cask"
  done
  assert_version "kubectl (work mise)" kubectl version --client
  assert_version "aws (work mise)" aws --version
  assert_file "$HOME/Programming/Work"
  assert_ok "git includeIf for ~/Programming/Work" \
    grep -q 'gitdir:~/Programming/Work/' "$HOME/.gitconfig"

  # Work has one formula (mysql) and no casks of its own.
  assert_brew_formula mysql

  assert_file "$HOME/.cursor/rules/commit-pr-jira.mdc"
  if [ -e "$HOME/.cursor/rules/personal-commits.mdc" ]; then
    fail "personal Cursor rule present on work profile"
  fi
  assert_ok "work DXS rule active" grep -q 'DXS' "$HOME/.cursor/rules/commit-pr-jira.mdc"
  assert_ok "work DXS block in CLAUDE.md" grep -q 'DXS' "$HOME/.claude/CLAUDE.md"
}
