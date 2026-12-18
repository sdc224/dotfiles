# Modern Dotfiles

A chezmoi-managed development environment that is **profile-first** (work vs personal) and **backend-extensible** across OSes. Tooling is Rust-first: [mise](https://mise.jdx.dev/) owns runtimes and CLIs, [Ghostty](https://ghostty.org/) is the terminal, [Starship](https://starship.rs/) is the prompt, and [zinit](https://github.com/zdharma-continuum/zinit) keeps shell startup near-instant.

One command bootstraps a machine (`install.sh`: host detection, preflight, Homebrew/mise/chezmoi), then chezmoi converges it. Every apply ends with a summary of what was installed, what failed and the exact fix. Weekly schedulers and GitHub Actions keep packages and mise tools current.

Supported today: **macOS** and **Linux** (Fedora is the reference Linux). Package manifests already declare a **`[winget]`** backend — Windows is the planned next OS, not a special case to redesign for later.

---

## Table of contents

1. [Quick start (new machine)](#1-quick-start-new-machine)
2. [How convergence works](#2-how-convergence-works)
3. [Profiles, backends & docs](#3-profiles-backends--docs)
4. [Day-to-day usage](#4-day-to-day-usage)
5. [Terminal stack](#5-terminal-stack)
6. [Aliases & shortcuts](#6-aliases--shortcuts)
7. [Skills & agent rules](#7-skills--agent-rules)
8. [Debugging & health checks](#8-debugging--health-checks)
9. [Local development & testing](#9-local-development--testing)
10. [GitHub Actions](#10-github-actions)
11. [Adding software](#11-adding-software)

---

## 1. Quick start (new machine)

The same flow on every OS. Profile (`is_work`) and OS backends are chosen at init / by the dispatcher — you do not pick a “Mac path” vs “Linux path” in the repo.

### Before bootstrap

- **Work machines with MDM:** install company-provided apps from the portal first. Never put those in package manifests — list them in [`docs/MDM.md`](docs/MDM.md). OS-specific checklists live in [`docs/MANUAL.md`](docs/MANUAL.md).
- **Personal / unmanaged hosts:** finish base OS setup (updates, package repos) once, then bootstrap.
- **Minimum prerequisite:** `curl` and internet access. You do not need
  Homebrew, Git, mise, python, a C compiler, or a preinstalled Chezmoi binary —
  `run_once_before_00-bootstrap` installs the converge primitives on first apply.

### Bootstrap

Run as your **normal user** (never `sudo`; the installer asks for your password only when it needs admin):

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/sdc224/dotfiles/main/install.sh)"
```

What it does, in order, stopping with the **root cause and the fix** if anything is wrong:

1. **Detects the host:** OS and version, CPU, Apple Silicon vs Intel Mac (native Homebrew prefix `/opt/homebrew` vs `/usr/local`), Rosetta-translated shells, admin vs standard user.
2. **Preflight:** refuses to run as root, refuses a Rosetta shell on Apple Silicon (it would install Intel Homebrew), checks network/proxy and macOS version.
3. **Homebrew (macOS):** admin users get the official installer in the native prefix, run interactively exactly as the Homebrew docs say, so it asks for your password itself (managed Macs often keep no sudo ticket, which made the non-interactive install fail with "Insufficient permissions"). If it fails (e.g. an endpoint privilege manager) or you are not admin, it falls back to a per-user Homebrew in `~/.homebrew` (apps go to `~/Applications`). Force a mode with `DOTFILES_BREW=system|user|none`.
4. **Linux:** base packages via dnf/apt (password asked once).
5. **mise** (all CLIs and runtimes, per-user, no admin), **chezmoi**, then `chezmoi init`, a backup of every file it will replace, and `chezmoi apply`.

While it runs:

- **Progress:** numbered steps (`[3/6] Python for the manifests`) with the time each took. App downloads run in parallel with Homebrew's own output, and every 20 s a line says what is downloading and how far it got, or warns when no bytes arrived for 90 s (network, VPN, proxy).
- **Stays awake:** `caffeinate` (macOS) or `systemd-inhibit` (Linux) blocks sleep until the run ends. On battery, keep the lid open.
- **Log:** the whole run is also written to `~/.local/state/dotfiles/install-<time>.log`, and each step to `~/.local/state/dotfiles/journal`.
- **Stopped midway** (sleep, closed terminal, power): the next run says which step it stopped in and where its log is, then asks **[R]esume** (finished steps are skipped) or **[F]resh** (undo what it installed, then start over). `DOTFILES_FRESH=1` picks fresh without asking.

### Undo: `dotfiles-uninstall`

The installer keeps a ledger (`~/.local/state/dotfiles/ledger.tsv`) of what it added: apps and formulae it installed (never ones that were already there), mise and its tools, zinit, chezmoi, the checkout, the Podman machine, and a backup of every file chezmoi replaced. It also records every file and folder that appeared during the dotfiles step under `~/.config`, `~/.local`, the AI tool folders and the editors' settings folders (VS Code, Cursor, Antigravity), so the undo removes those too; folders go only once they are empty. Data apps write later (shell history, caches outside mise) is left alone.

```bash
dotfiles-uninstall                  # list what would be undone; changes nothing
dotfiles-uninstall --yes            # undo it: remove what was added, restore replaced files
dotfiles-uninstall --yes --homebrew # also remove Homebrew, if the installer added it
```

Machines set up before the ledger existed get an inferred list (apps the package step marked "installed", files chezmoi manages); their replaced files cannot be restored, and the dry run says so. Without the dotfiles checkout, run it from GitHub: `bash -c "$(curl -fsSL https://raw.githubusercontent.com/sdc224/dotfiles/main/install.sh)" _ uninstall`.

Dry run (prints the host report and plan, changes nothing):

```bash
DOTFILES_CHECK=1 bash -c "$(curl -fsSL https://raw.githubusercontent.com/sdc224/dotfiles/main/install.sh)"
```

Prompts (type the value, then Enter; empty keeps the default):

| Prompt | Default | Meaning |
|---|---|---|
| Machine profile | `work` on macOS, `personal` elsewhere | Sets `is_work` (packages, rules, work-only tools) |
| Your name | Sourodeep Chatterjee | Git author name |
| Personal git email | sourodeep224@outlook.com | Identity for everything under `~/Programming/Personal` |
| Work git email | (work profile only) | Identity for `~/Programming/Work` and the global default on work machines |

Answers are stored once; re-run `dotfiles-init` to change them.

After the first apply, prefer **`dotfiles-init`** for re-init (defaults are
pre-filled in the input — press Enter to keep them — then a decision summary):

```bash
dotfiles-init          # readline defaults + summary, then chezmoi init --apply -v
```

Then verify:

Open a new terminal first so the managed `.zprofile` adds `~/.local/bin` to
`PATH`, then run:

```bash
dotfiles-doctor
dotfiles-sync --check   # expect clean
```

### After first apply

| Command | Purpose |
|---|---|
| `chezmoi update -v` | Pull latest + re-converge packages/mise/configs |
| `dotfiles-doctor` | Interactive health check; fixes safe issues |
| `dotfiles-init` | Re-run init prompts with echo + summary, then apply |
| `dotfiles-uninstall [--yes]` | Undo the install: remove what it added, restore replaced files |
| `mise upgrade` | Bump all mise-owned tools |
| `reload` | Restart the shell (`exec zsh`) |

OS-specific notes (Ghostty COPR, launchd vs systemd, Docker stance, …) stay in [`docs/MANUAL.md`](docs/MANUAL.md) and [`docs/FEDORA.md`](docs/FEDORA.md) — they are host recipes, not the architecture.

---

## 2. How convergence works

`chezmoi apply` / `chezmoi update` runs ordered hooks. Hashes of manifests and configs are embedded in the scripts, so editing a TOML/JSON/`SKILL.md` re-triggers the right step on the next apply.

| Order | Script | What it does |
|---|---|---|
| once | `run_once_before_00-bootstrap` | Same functions as `install.sh` (host report, preflight, Homebrew, mise, zinit) + Linux Nerd Fonts |
| every apply | `run_after_10-install-packages` | Merges `shared.toml` + `work.toml` *or* `personal.toml`, installs what is missing via the host's backend; present packages are a fast no-op, so a skipped install heals on the next apply |
| every apply | `run_after_15-linux-apps` | Linux only: Ghostty (COPR), VS Code (Microsoft repo), Grok Build (RPM/DEB), Antigravity 2.0 + IDE (official tarballs), Grok/Antigravity CLIs |
| every apply | `run_after_20-mise-install` | `mise install` for runtimes + CLIs (no-op when current) |
| once | `run_once_after_25-workspace` | Creates `~/Programming/{Personal,Work,Playground}`, seeds zoxide |
| on change | `run_onchange_after_30-ide-keys` | Deploys the generated Windows-style keymap to VS Code, Grok Build, Antigravity IDE and Antigravity |
| every apply | `run_after_99-summary` | Prints ok / needs-you / failed with cause and fix; first run shows what the terminal can do |
| on change | `run_onchange_after_35-skills` | Symlinks personal skills into the host OS’s agent IDEs |
| on change | `run_onchange_after_36-rules` | Deploys work (`commit-pr-jira`) or personal (`personal-commits`) agent rules |
| on change | `run_onchange_after_45-containers` | Apple Silicon Macs: Podman machine (rootful, Apple Hypervisor), Zscaler root CA in the VM, `docker` context + compose plugin. Never fails the apply; problems land in the summary |
| once | `run_once_after_40-enable-schedulers` | Weekly auto-update (host scheduler: launchd, systemd, …) |

**Why chezmoi (not stow)?** Templates and data flags let one source tree serve every OS and profile. Sensitive or machine-local bits stay out of git (`~/.zsh_local`, `~/.gitconfig_local`).

---

## 3. Profiles, backends & docs

### Profiles (cross-OS)

Chezmoi data (from `.chezmoi.toml.tmpl`) gates **what** you get, not which OS you are on:

| Flag | Effect |
|---|---|
| `is_work` | Work packages, work-gated mise tools (e.g. kubectl), work shell blocks (e.g. ZIA cert store when present), DXS commit rules |
| `personal_email` / `work_email` | Per-folder git identity via `includeIf` (`~/Programming/Personal`, `~/Programming/Work`) |

### Package backends (per OS)

One manifest set; the dispatcher picks the section for the host:

| Backend | Typical host | Declared in |
|---|---|---|
| `[brew]` / `[cask]` | macOS | `dot_config/packages/*.toml` |
| `[dnf]` / `[flatpak]` / `[linux_apps]` | Linux (Fedora today) | same |
| `[winget]` | Windows (scaffolded; wire-up next) | same |

| File | When |
|---|---|
| `dot_config/packages/shared.toml` | Always (editors, terminal, browsers, shared CLIs, …) |
| `dot_config/packages/work.toml` | `is_work` — e.g. mysql (work CLIs like kubectl/awscli are in mise) |
| `dot_config/packages/personal.toml` | `!is_work` — e.g. neovim, distrobox (Linux), personal extras |

Runtimes and cross-platform CLIs stay in **mise**, not in these backends. That is what keeps Windows (and any future OS) cheap to add: same mise config, new/expanded winget (or other) rows only for GUI/OS packages.

### Docs map

| Doc | Covers |
|---|---|
| [`docs/DECISION.md`](docs/DECISION.md) | **Where does a new app go?** mise-first rule, banned backends, skills/rules policy |
| [`docs/MANUAL.md`](docs/MANUAL.md) | Hand installs, weekly update UX, `~/.zsh_local`, adding software later |
| [`docs/MDM.md`](docs/MDM.md) | Company apps that must **never** enter package manifests |
| [`docs/FEDORA.md`](docs/FEDORA.md) | Linux/Fedora host notes (COPR Ghostty, systemd timer, Docker) |
| [`docs/TESTING.md`](docs/TESTING.md) | How to run unit/integration/coverage/lint |
| [`docs/TEST_PLAN.md`](docs/TEST_PLAN.md) | OS × profile feature matrix |
| [`docs/TOOLS.md`](docs/TOOLS.md) | **Every tool and app:** how to use it, what it replaces, why |

---

## 4. Day-to-day usage

```bash
# Edit a managed file (opens source in repo, then apply)
chezmoi edit ~/.zshrc

# Apply everything from the repo source → home
chezmoi apply

# Pull remote + apply
chezmoi update -v

# See drift between this machine and the repo (files, packages, mise tools)
dotfiles-sync            # each item comes with the command that fixes it
dotfiles-sync --fix      # repo wins: apply + install what is missing
dotfiles-sync --adopt    # machine wins: hand-installed packages -> manifests
dotfiles-sync --pr       # --adopt, then a PR with only those files

# Record a deliberate home change back into the repo
chezmoi re-add ~/.zshrc   # or use doctor’s [r]e-add prompt
```

### Weekly automation

- **Local:** `dotfiles-auto-update` (host scheduler) upgrades mise + packages, then runs `dotfiles-sync --check`. Toast + log when drift appears. If you hand-installed packages, it opens one sync PR (`dotfiles-sync --pr`) when `gh` is logged in.
- **Logs:** `~/.local/share/dotfiles-update.log` and `~/.local/share/dotfiles-update.status`
- **Upstream:** scheduled GitHub Action audits declared packages + `mise outdated` and may open a deps PR.

**PRs from drift** need gh logged in to `github.com`: run `dotfiles-gh-login` once. The weekly run then opens one sync PR when you hand-install something. It cuts the PR from `origin/main` in a temporary worktree, so your checkout and its branch are untouched, and commits as your personal identity. If it can't open a PR, the status file says `drift-pr-blocked` and the log names the cause and the fix.

### GitHub accounts per folder

One gh login per host, each usable only in its own folder:

| Folder | git identity | GitHub account (git + gh) |
|---|---|---|
| `~/Programming/Personal` | personal email | `github.com` (your personal user) only; work credentials switched off |
| `~/Programming/Work` | work email | the enterprise host (`github.intuit.com`) only; personal credentials switched off |
| anywhere else | machine default | work Mac: enterprise host; personal machine: `github.com` |

`dotfiles-gh-login` logs in to each host (browser flow) and checks that `github.com` is your personal account. git asks gh for a token per host (`gh auth git-credential`). `~/.config/git/{personal,work}.gitconfig` reset the credential helpers per folder, so a personal repo cannot push with the work account and the reverse. In zsh, `GH_HOST` follows the folder, so `gh repo create` in Personal targets github.com and in Work the enterprise host.

**SSH and signed commits (optional).** `dotfiles-ssh-setup` switches each folder to SSH remotes and SSH-signed commits, one ed25519 key per account. It is safe to re-run and changes nothing it cannot prove works:

- A key already in `~/.ssh` that logs in as your gh account is reused, so nothing is created or uploaded twice. Otherwise it creates `~/.ssh/id_ed25519_personal` (or `_work`) and uploads it with gh. The passphrase is kept in the macOS Keychain.
- The same key is registered for signing, so GitHub shows your commits as Verified.
- It writes `~/.ssh/config.d/dotfiles` (port 22, or `ssh.github.com:443` when a network blocks 22) and adds one `Include` line at the top of your own `~/.ssh/config`, after a backup. Everything else in that file is kept.
- It writes `~/.config/git/ssh-{personal,work}.gitconfig`, which the folder configs include. An account that fails stays on HTTPS. Delete the file to go back.
- The weekly job's own commits are unsigned, and its SSH never waits for a passphrase.

What counts as drift: managed files edited locally or not yet applied, packages declared but missing, packages or mise tools installed by hand, failures from the last apply, and a package manager that cannot be queried (reported with its cause and fix). Brew dependencies are never flagged: only `brew leaves --installed-on-request` is compared. Unapproved apps (Postman, JetBrains Toolbox) are listed for removal and never adopted. Details: [`docs/MANUAL.md`](docs/MANUAL.md).

### Machine-local overrides

| File | Managed? | Use for |
|---|---|---|
| `~/.zshrc`, `~/.zsh_aliases` | Yes | Shared shell |
| `~/.zsh_local` | **No** | Machine-only shell snippets (installer init lines belong here) |
| `~/.gitconfig_local` | **No** | Machine-only git bits |

Hand-editing a managed file shows up in `chezmoi status` / `dotfiles-sync --check` and is reverted by the next `chezmoi apply`.

---

## 5. Terminal stack

### Ghostty (primary terminal)

Config: `dot_config/ghostty/config` → `~/.config/ghostty/config`. Same file on every Ghostty host.

- **Theme:** Dracula; JetBrainsMono Nerd Font (Ghostty also bundles the Nerd Font symbols)
- **Keys follow Windows Terminal**, so no shell key is stolen: `Ctrl+D` (EOF), `Ctrl+W` (delete word), `Ctrl+K`, `Ctrl+F`, `Ctrl+T`, `Ctrl+R` keep their shell meaning. macOS `Cmd` shortcuts keep working.
- **SSH:** `ssh-terminfo`/`ssh-env` shell integration, so remote hosts don't fail with `unknown terminal type`.

| Key | Action |
|---|---|
| `Ctrl+C` / `Ctrl+V` | Copy (only with a selection, else SIGINT) / paste |
| `Ctrl+Shift+T` / `Ctrl+Shift+W` | New tab / close pane or tab |
| `Ctrl+Tab` / `Ctrl+Alt+1..5` | Next tab / go to tab |
| `Alt+Shift+=` / `Alt+Shift+-` | Split right / down |
| `Ctrl+Alt+Arrows` / `Ctrl+Alt+Shift+Arrows` | Move between / resize panes |
| `Shift+Enter` | New line inside the command (no run) |
| `Ctrl+Shift+Z` | Zoom pane |
| `Ctrl+Shift+F` / `Ctrl+Shift+P` | Search scrollback / command palette |
| `Ctrl+=` / `-` / `0` | Font size |

`dotfiles-doctor` runs `ghostty +validate-config` so a renamed option after an upgrade is caught.

Host install path for Ghostty (cask, COPR, winget, …) is owned by the package dispatcher — see OS notes in the docs when something fails to land.

### Shell (zsh)

`dot_zshrc.tmpl` builds `~/.zshrc`:

1. PATH, history, `EDITOR=code --wait`
2. Aliases from `~/.zsh_aliases`
3. **mise** shims + `mise activate`
4. Interactive only: **Starship**, **zinit** turbo plugins, **zoxide** / **fzf** / **Atuin**
5. Work-gated blocks (e.g. container runtime PATH, corporate cert `profile.d`) when the profile needs them
6. `~/.zsh_local` last

**zinit turbo plugins:** zsh-autosuggestions, zsh-completions, fzf-tab, fast-syntax-highlighting, forgit, Oh-My-Zsh git snippets.

**Atuin** owns `Ctrl+R`: a SQLite-backed history search (filter by status, directory, time). Config: `dot_config/atuin/config.toml`.

**Keys in the prompt** are bound from terminfo plus the raw sequences Ghostty, VS Code and tmux send, so they work in every terminal:

| Key | Action |
|---|---|
| `Up` / `Down` | In a multi-line command: move the cursor between lines. On the first/last line: history that starts with what you typed |
| `Home` / `End`, `Delete`, `PageUp` / `PageDown` | Start / end of line, delete char, history |
| `Ctrl+Left` / `Ctrl+Right` (or `Alt+`) | Jump a word |
| `Ctrl+Backspace` / `Ctrl+Delete` | Delete a word back / forward |
| `Shift+Enter` | New line without running |
| `Shift+Tab` | Previous completion |

### Tools (mise-owned)

Declared in `dot_config/mise/config.toml.tmpl`. If mise can install it, it **must** live there — see [`docs/DECISION.md`](docs/DECISION.md). Same list on every OS.

| Category | Tools |
|---|---|
| Runtimes | node (LTS), bun, pnpm, python, uv, go, rust, java, dart |
| Shell UX | starship, atuin, zoxide, fzf, television, carapace (completions), chezmoi |
| Files & search | ripgrep, fd, bat, eza, yazi, dust, duf, glow, hexyl, ouch, sd |
| Git | gh, lazygit, delta, difftastic |
| Dev workflow | jq, yq, xh, hyperfine, just, watchexec, scc, ast-grep, shellcheck, shfmt, tealdeer, gum |
| System | bottom, procs, fastfetch, gping, doggo, lazydocker, docker-cli (macOS), protoc |
| Containers (Apple Silicon Macs) | podman, gvproxy + vfkit (VM helpers), docker-compose, docker-credential-osxkeychain; GUI: Podman Desktop (cask) |
| Work only | kubectl, k9s, kubectx, stern, helm, awscli |

Every tool resolves to a prebuilt binary (aqua/github backends): nothing compiles from source, nothing needs admin, and versions match on macOS and Linux. Homebrew stays for what it is best at: GUI apps (casks) and fonts.

Run **`dotfiles-help`** for every command with a one-line description.

How to use each tool, what it replaces and why: [`docs/TOOLS.md`](docs/TOOLS.md).

### Prompt

`dot_config/starship.toml` — one Starship config for every terminal that starts zsh.

---

## 6. Aliases & shortcuts

### Shell aliases (`dot_zsh_aliases`)

**Smart GUI launcher** — silences Electron noise and detaches from the terminal unless you pass CLI flags (`--help`, `-v`, …):

| Alias | App |
|---|---|
| `code` | VS Code |
| `gb` | Grok Build desktop (formerly Cursor) |
| `ag` / `agi` | Antigravity 2.0 / Antigravity IDE |
| `slack` / `discord` / `obsidian` | same pattern |

**Modern replacements** (only if the binary exists):

| Alias | Runs |
|---|---|
| `ls` / `ll` / `lt` | eza (+ git icons / tree) |
| `cat` / `dog` | bat |
| `ps` | procs |
| `top` / `htop` | btm (bottom) |
| `df` / `du` | duf / dust |
| `lg` / `ld` | lazygit / lazydocker |
| `ya` | yazi (cwd follows on quit) |
| `gst` / `gm` / `gdiff` | git shortcuts |
| `reload` | `exec zsh` |
| `:q` | exit |

**Navigation:** zoxide is wired as `cd` (and `z` / `zi` / `zf`). Fancy `Ctrl+Z` toggles a suspended job via fzf.

**Workspace (`~/Programming`):**

| Command | Does |
|---|---|
| `cd ~work` / `cd ~personal` / `cd ~prog` | Named directories |
| `cdw` / `cdp` / `cdprog` | Same, as aliases |
| `cd work`, `cd dotf` | zoxide jumps (seeded on setup) |
| `proj [query]` | Fuzzy-pick any repo under `~/Programming` |
| `gclone <url> [work\|personal]` | Clone into the right folder so the right git identity applies |
| `dotfiles-help` | Everything this terminal can do |

### Editor keybindings (Windows-style everywhere)

`tools/gen-keymaps.py` builds the keymaps from the vendors' own defaults, so nothing is hand-maintained or half-mapped:

- **VS Code family** (VS Code, Grok Build, Antigravity IDE, Antigravity): every default **Windows** binding the host OS lacks, plus a removal for each macOS default (e.g. `ctrl+k` deleteAllRight, `ctrl+f` cursorRight) that would shadow the Windows meaning. Output: `dot_config/ide/keybindings.{macos,linux}.json` (~770 entries on macOS). `Cmd` shortcuts keep working too.

Regenerate after a VS Code release: `tools/gen-keymaps.py`. `run_onchange_after_30-ide-keys` deploys and keeps a timestamped backup when your file differed.

---

## 7. Skills & agent rules

### Personal skills

Canonical store: `dot_config/skills/<name>/SKILL.md` → deployed to
`~/.config/skills/`, then symlinked into the host OS’s agent IDE:

- macOS: `~/.cursor/skills` and `~/.claude/skills`
- Fedora: `~/.gemini/config/skills` and legacy
  `~/.gemini/antigravity/skills` (Antigravity only)

| Skill | Purpose |
|---|---|
| `chrome-osascript-debug` | Drive the user’s real Chrome (SSO sessions) via AppleScript (macOS) |
| `review-github-pr` | Fetch PR diffs/comments and leave pending review comments |
| `split` | Split a large branch into stacked logical PRs |

**Work skills are never vendored** here (`vcode-sdlc-*`, `k8s-mysql`, plugin caches). The deploy script only manages symlinks that point back at `~/.config/skills`. Extra IDE targets: `SKILL_TARGETS_EXTRA=... chezmoi apply`.

Policy detail: [`docs/DECISION.md`](docs/DECISION.md) §6.

### Agent rules (profile-gated)

| Profile | Rule | Deployed to |
|---|---|---|
| Work | `dot_config/rules/commit-pr-jira.mdc` | macOS: Cursor `.mdc` + Claude command/block; Fedora: Antigravity `GEMINI.md` block |
| Personal | `dot_config/rules/personal-commits.mdc` | Same OS-specific targets; Conventional Commits style **without** Jira |

Inactive rule is removed on converge.

---

## 8. Debugging & health checks

### First stop: `dotfiles-doctor`

```bash
dotfiles-doctor
```

Checks profile, chezmoi install/source/drift, mise, package backends, scheduler (enables if missing), `gh` auth when needed, and reads the update log/status. Interactive TTY: choose **[a]pply** / **[r]e-add** / **[s]kip** for drift. Non-interactive: reports only (exit `1` if unfinished).

### Symptom → action

| Symptom | What to try |
|---|---|
| Shell looks wrong / old aliases | `chezmoi apply` then `reload`. Confirm Ghostty + zsh (or your intended shell). |
| Tool missing (`rg`, `bat`, `gh`, …) | `mise install` / `mise upgrade`. Confirm entry in `dot_config/mise/config.toml.tmpl`. |
| System package *and* mise both ship the same CLI | Expected to be cleaned by `run_onchange_after_15`. Re-apply; never add banned tools to package TOMLs. |
| `chezmoi status` dirty | Doctor → apply (repo wins) or re-add (home wins). Don’t leave managed files dirty. |
| Weekly update skipped / stale | Force: `dotfiles-auto-update --force`. Log: `~/.local/share/dotfiles-update.log`. Host scheduler notes in MANUAL / FEDORA. |
| Hand-installed app flagged as extra | `dotfiles-sync --adopt` (keep it, writes the TOML) or run the printed uninstall command. |
| IDE keys / skills / rules stale | Edit the source under `dot_config/` and `chezmoi apply` (hash lines re-trigger scripts 30/35/36). |
| Terminal / GUI missing | Check the OS backend section in the package TOMLs and re-run the dispatcher via `chezmoi apply`. |
| Work tools on personal (or reverse) | Check `~/.config/chezmoi/chezmoi.toml` → `is_work`. Doctor prints the profile. |
| Personal repo commits with the work email | Clone under `~/Programming/Personal` (`gclone`), or run `dotfiles-init`. Doctor checks this. |
| `permission denied` on `chezmoi.toml` | Leftover unreadable `~/.config/chezmoi` (ownership/ACL). `ls -la ~/.config/chezmoi`, fix ownership or move it aside, then re-init. |
| Bootstrap: `python3 still lacks tomllib` | Fixed by putting `mise where python@latest`/bin on PATH after install. Pull latest + `chezmoi apply -v`. |
| Homebrew: "Need sudo access" / "Insufficient permissions" / not admin | Re-run `install.sh` from a terminal (Homebrew's installer asks for the password itself), or install Homebrew by hand from brew.sh and re-run. Not admin or sudo blocked by EPM: it falls back to `~/.homebrew` automatically; force with `DOTFILES_BREW=user`. |
| Install stopped midway (sleep, closed terminal) | Re-run the same command: it names the step it stopped in and the log, then offers resume or fresh. Logs: `~/.local/state/dotfiles/install-*.log`. |
| Install looks stuck | Watch the `… downloading <app>: N MB` lines; `! no bytes for 90s` means the network or proxy stalled. Ctrl+C and re-run resumes (Homebrew continues partial downloads). |
| `sudo install.sh` / "Don't run this as root" | Never run with sudo. Run as yourself; it asks for the password when needed. |
| Intel Homebrew on an Apple Silicon Mac | The shell ran under Rosetta. Open a native terminal; doctor flags both cases. |
| Python `CERTIFICATE_VERIFY_FAILED ... Basic Constraints` | TLS-inspecting corporate proxy vs Python 3.13+ strict checks. Repo tools use curl (OS trust store); for your own scripts set `SSL_CERT_FILE` to the corporate bundle. |
| `brew` not found after install | Dotfiles own PATH: `~/.zprofile` + `~/.zshrc` eval `brew shellenv`; apply hooks do too. Open a new shell or `eval "$(/opt/homebrew/bin/brew shellenv)"` then `chezmoi apply -v`. |
| Installer polluted `~/.zshrc` | Move the snippet to `~/.zsh_local`, then `chezmoi apply` to restore the managed file. |

### Useful inspection commands

```bash
chezmoi data                    # rendered template data (is_work, …)
chezmoi doctor                  # chezmoi’s own diagnostics
mise ls                         # installed tools + versions
mise doctor
dotfiles-sync --check           # drift report, exit 1 when drifted
tail -f ~/.local/share/dotfiles-update.log
cat ~/.local/share/dotfiles-update.status
```

---

## 9. Local development & testing

Clone / edit in the chezmoi source directory (usually `~/.local/share/chezmoi`, or this repo if you `chezmoi init`’d from a working copy). Prefer editing via `chezmoi edit` or in the source tree, then `chezmoi apply`.

### Run tests (no installs for the hot path)

Python 3.11+ stdlib only for correctness:

```bash
python3 -m unittest discover -s tests/unit          # ~0.2s
python3 -m unittest discover -s tests/integration   # real chezmoi + stubbed package managers / mise / gh
./tests/smoke/docker-run.sh personal                # slow: real Fedora install smoke (also weekly in CI)
```

### Lint / format / coverage (opt-in locally; required in CI)

```bash
# Shell (shipped CLIs)
shellcheck -S warning dot_local/bin/executable_dotfiles-{sync,auto-update,doctor,init}
shfmt -i 2 --diff   dot_local/bin/executable_dotfiles-{sync,auto-update,doctor,init}

# Python tests
pip install -r tests/requirements.txt
ruff check tests/ && ruff format --check tests/

# 100% line+branch on tests/lib/repo.py (policy mirror)
coverage run -m unittest discover -s tests/unit
coverage report --fail-under=100 --show-missing
```

### Layout

| Path | Role |
|---|---|
| `tests/lib/repo.py` | Policy in testable Python (mise bans, profile merge, drift). **100% coverage gated.** |
| `tests/unit/` | Manifests, mise template, chezmoi gates, aliases, Ghostty, workflows, scripts |
| `tests/integration/test_converge.py` | Render + execute converge path for work vs personal (backends stubbed) |
| `tests/smoke/` | Real Fedora `chezmoi apply` + binary checks (personal + work) |

Full guide: [`docs/TESTING.md`](docs/TESTING.md). Feature matrix: [`docs/TEST_PLAN.md`](docs/TEST_PLAN.md).

### Shipped helper CLIs

| Binary | Role |
|---|---|
| `dotfiles-doctor` | Interactive verify + safe fixes |
| `dotfiles-init` | Re-init with echoed prompts + decision summary |
| `dotfiles-sync` | Drift report with per-item fixes; `--fix` / `--adopt` / `--pr` |
| `dotfiles-gh-login` | gh login per host (github.com personal + enterprise work); `--check` |
| `dotfiles-ssh-setup` | SSH key + commit signing per account, reusing keys that already work; `--check` |
| `dotfiles-auto-update` | Unattended weekly upgrade + sync check |

---

## 10. GitHub Actions

| Workflow | Trigger | Job |
|---|---|---|
| [`.github/workflows/tests.yml`](.github/workflows/tests.yml) | PR / push `main` | **unit**, **coverage** (100% on `tests/lib`), **lint**, **integration** across current CI hosts |
| [`.github/workflows/manifest-lint.yml`](.github/workflows/manifest-lint.yml) | PR touching packages/mise | Fails if banned tools (`node`, `python`, `java`, `kubectl`, `gum`, `gh`, …) appear outside mise |
| [`.github/workflows/brew-mise-audit.yml`](.github/workflows/brew-mise-audit.yml) | Weekly + manual | Upstream package / mise drift; may open an audit PR |
| [`.github/workflows/smoke.yml`](.github/workflows/smoke.yml) | Weekly (Thu) + manual | Real Fedora install smoke × `{personal, work}` |

CI does **not** mutate your machines. Local hand-install → repo is `dotfiles-sync`’s job. Upstream bumps → weekly audit PR. As Windows lands, expect a winget-aware job beside the existing matrix — not a separate product.

---

## 11. Adding software

**Rule zero:** if `mise search <name>` finds it → `dot_config/mise/config.toml.tmpl`. No system-package copies. Guard script + CI enforce this.

Quick branches (full flowchart: [`docs/DECISION.md`](docs/DECISION.md)):

1. **mise tool** → mise config (optionally `{{ if .is_work }}` like kubectl).
2. **GUI / OS package** → `shared.toml` or profile TOML, under the backend(s) that should install it (`[brew]`/`[cask]`, `[dnf]`/`[flatpak]`, `[winget]`, …). Declare every OS you care about in one PR when the tool is shared.
3. **No mise backend yet** → system backend with a comment explaining why; move to mise when a backend lands.
4. **MDM / company** → [`docs/MDM.md`](docs/MDM.md) only — never manifests.
5. **Personal skill** → `dot_config/skills/<name>/SKILL.md`.
6. **Commit/agent rule** → `dot_config/rules/*.mdc` (work vs personal gating in `run_onchange_after_36-rules`).

Then push, and on each machine: `chezmoi update -v`. Manifest hashes re-trigger install automatically.

---

## Included source → home map

| Source | Deploys to | What |
|---|---|---|
| `dot_zshrc.tmpl` | `~/.zshrc` | Unified zsh (Starship, zinit, mise, Atuin, work gates) |
| `dot_zsh_aliases` | `~/.zsh_aliases` | GUI launcher + Rust-tool aliases |
| `dot_config/starship.toml` | `~/.config/starship.toml` | Prompt |
| `dot_config/mise/config.toml.tmpl` | `~/.config/mise/config.toml` | Runtimes + CLIs (cross-OS) |
| `dot_config/ghostty/config` | `~/.config/ghostty/config` | GPU terminal |
| `dot_config/atuin/config.toml` | `~/.config/atuin/config.toml` | History DB UI |
| `dot_config/ide/keybindings.{macos,linux}.json` | IDE User dirs | Generated Windows-style keys |
| `dot_config/git/*.gitconfig.tmpl` | `~/.config/git/` | Per-folder git identities |
| `install.sh` | (not deployed) | Bootstrap + preflight |
| `dot_config/skills/*` | `~/.config/skills` + IDE symlinks | Personal agent skills |
| `dot_config/rules/*.mdc` | macOS Cursor/Claude; Fedora Antigravity | Profile-gated commit rules |
| `dot_config/packages/*.toml` | (via dispatcher) | System packages by profile + OS backend |
| `dot_local/bin/executable_dotfiles-*` | `~/.local/bin/` | Doctor, init, sync, auto-update, help (chezmoi `executable_` attr) |
