# Tools guide

This page covers every tool these dotfiles install: what each one is for, how to use it day to day, and why it replaced the older default. To see the same commands in the terminal, run `dotfiles-help`; it greys out any tool that is not installed on the current machine.

- **CLIs and runtimes** come from [mise](https://mise.jdx.dev/) (`dot_config/mise/config.toml.tmpl`). Each one is a prebuilt binary installed per user, so there is no admin, no compiling, and the same version on macOS and Linux.
- **Desktop apps and fonts** come from Homebrew casks on macOS and from official repos, RPMs or tarballs on Linux (`dot_config/packages/*.toml`).
- **Company apps** (Slack, Zoom, browsers) come from MDM on work Macs. See [MDM.md](MDM.md).
- **Not approved, never installed:** JetBrains Toolbox / IntelliJ, Postman, Docker Desktop. `dotfiles-sync` flags them for removal.

## Start here: the ten you will use most

| Do this | Type | Tool |
|---|---|---|
| Jump to a folder you have visited | `cd dotf` (part of its name) | zoxide |
| Pick a folder from a list | `cdi` | zoxide + fzf |
| Open any repo under ~/Programming | `proj` or `proj api` | fd + fzf |
| Clone into Work/ or Personal/ with the right git identity | `gclone <url>` | git |
| Find a command you ran before | `Ctrl+R` | atuin |
| Insert a file path | `Ctrl+T` | fzf |
| Search code | `rg "TODO" src/` | ripgrep |
| Browse files | `y` | yazi |
| Do git work in a UI | `lg` | lazygit |
| See how to use a command | `tldr tar` | tealdeer |

---

## Managing tools

### mise: runtimes and CLIs
**Replaces:** nvm, pyenv, rbenv, asdf, `brew install <cli>`.
**Why:** one tool for every language and CLI. It is written in Rust and uses no shims on the hot path, so it is fast. Versions switch on their own when you `cd` into a project. It needs no admin, which matters on the loaner Mac.

```bash
mise ls                     # everything installed and which version is active
mise use node@22            # pin Node 22 for this project (writes .mise.toml)
mise use -g python@3.13     # change the global default
mise upgrade                # upgrade every "latest" tool
mise x go@1.23 -- go test   # run a command once under another version
```

The repo reads `.nvmrc`, `.python-version` and similar files ("idiomatic version files") for node and python, so existing projects keep working.

### chezmoi: the dotfiles themselves
**Replaces:** symlink scripts, hand-copied configs.
**Why:** one source repo is rendered per machine, so the same templates produce the work and personal setups. `chezmoi diff` shows what an apply would change before it runs.

```bash
chezmoi diff                # preview
chezmoi apply               # make the machine match the repo
chezmoi update              # git pull + apply
chezmoi edit ~/.zshrc       # edit the source, not the rendered file
chezmoi cd                  # open a shell in the repo
```

### uv, bun, pnpm: package managers
| Tool | Replaces | Use | Why |
|---|---|---|---|
| **uv** | pip, venv, pipx, poetry | `uv venv && uv pip install -r requirements.txt`, `uv run script.py`, `uvx ruff check` | 10–100× faster installs, a global cache, and it runs one-off tools without installing them |
| **bun** | node (for scripts), npm | `bun install`, `bun run dev`, `bunx <pkg>` | starts fast, and the runtime, package manager and test runner are one binary |
| **pnpm** | npm, yarn | `pnpm i`, `pnpm -r build` | a content-addressed store saves disk, installs are strict, and monorepo workspaces work well |

Runtimes: **node** (LTS), **python**, **go**, **rust**, **java** (OpenJDK builds; pin a vendor and version per project in `.mise.toml`), **dart**.

---

## Shell and navigation

| Tool | Replaces | How to use | Benefit |
|---|---|---|---|
| **zoxide** | `cd` | `cd dotf` jumps to the best match; `cdi` picks one; `cd ~work`, `cd ~personal` | it learns where you go, so deep paths take a few letters. Work and Personal are seeded on day one |
| **fzf** | scrolling, `find \| grep` | `Ctrl+T` file, `Alt+C` subfolder, Tab completion menus with previews (fzf-tab) | fuzzy-filters any list as you type |
| **atuin** | `Ctrl+R`, `~/.zsh_history` | `Ctrl+R`, then type; Enter puts the command on your prompt to edit or run | SQLite history with directory, exit code and duration; searchable across sessions |
| **television** (`tv`) | ad-hoc fzf pipelines | `tv` (files), `tv text`, `tv git-repos`, `tv env` | ready-made channels with previews, fast on huge trees |
| **starship** | a hand-written `$PS1` | automatic | shows git state, runtime versions and the last command's time only when relevant; one config for every shell |
| **carapace** | missing completions | press Tab after any CLI | completions for 1000+ CLIs (kubectl, gh, docker, aws, …) |

Up and Down move the cursor between lines while you edit a multi-line command, and on the first or last line they search history for commands that start with what you have typed. `Shift+Enter` adds a line without running.

---

## Files: find, view, manage

| Tool | Replaces | How to use | Benefit |
|---|---|---|---|
| **ripgrep** (`rg`) | grep | `rg "func main"`, `rg -t py TODO`, `rg -l pattern` | very fast, skips `.gitignore`d and binary files by default |
| **fd** | find | `fd config`, `fd -e md`, `fd -H .env` | short syntax with sane defaults, runs in parallel |
| **bat** (`cat`) | cat, less | `cat file.py`, `bat -A file` (show whitespace) | syntax highlighting, line numbers, git change marks |
| **eza** (`ls`, `ll`, `lt`) | ls, tree | `ll` (long + git), `lt` (2-level tree) | icons, per-file git status, folders first |
| **yazi** (`y`) | Finder, ranger | `y`; arrows or `hjkl`, Enter opens, `q` quits **into** the folder you were in | async, previews images, PDFs and code without blocking |
| **dust** (`du`) | du | `du`, `du -d 2 ~/Library` | a bar chart of what is using the space |
| **duf** (`df`) | df | `df` | readable table of disks and free space |
| **sd** | sed | `sd 'oldName' 'newName' src/*.ts` | plain regex, no escaping rules to remember |
| **ouch** | tar, unzip, gzip flags | `ouch d archive.tar.zst`, `ouch c dir out.zip` | one command for every format, detected from the extension |
| **glow** | reading raw Markdown | `glow README.md` | renders Markdown in the terminal |
| **hexyl** | xxd, hexdump | `hexyl file.bin \| head` | colour-coded hex view |

---

## Git

| Tool | How to use | Benefit |
|---|---|---|
| **lazygit** (`lg`) | `lg`; space stages, `c` commits, `P` pushes, `?` shows every key | stage single lines, rebase, resolve conflicts and switch branches without memorising flags |
| **delta** | automatic pager for `git diff`, `git show`, `git log -p` | side-by-side, syntax-highlighted diffs with line numbers |
| **difftastic** (`gdt`) | `gdt`, `difft old.ts new.ts` | compares syntax trees, not lines, so reformatting and moved code don't show as noise |
| **gh** | `gh pr create`, `gh pr checks`, `gh run watch`, `gh repo clone` | PRs, issues and CI from the terminal |
| **forgit** (zsh plugin) | `ga` (interactive add), `glo` (log), `gd` (diff) | fzf menus on top of git |

**Two GitHub accounts, chosen by folder.** Run `dotfiles-gh-login` once to sign gh in to github.com (personal) and, on a work machine, the work host. Git then uses only the personal account for repos under `~/Programming/Personal` and only the work account under `~/Programming/Work`. Clone with `gclone <url>` so a repo lands in the right folder. Details: [README → GitHub accounts per folder](../README.md).

---

## Data, HTTP, everyday development

| Tool | Replaces | How to use | Benefit |
|---|---|---|---|
| **jq** | ad-hoc parsing | `curl … \| jq '.items[].name'` | query and reshape JSON |
| **yq** | hand-editing YAML | `yq '.spec.replicas' deploy.yaml`, `yq -i '.a = 1' f.yaml` | jq syntax for YAML, TOML and XML |
| **xh** (`http`) | curl, httpie, **Postman** | `xh :8080/health`, `xh POST api.dev/users name=sam`, `xh -A bearer -a $TOKEN …` | short syntax, coloured JSON. Use it instead of Postman, which is not approved |
| **just** | Makefile as a task runner | `just` (list tasks), `just test` | simple recipes with arguments and no tab rules |
| **watchexec** | nodemon, entr | `watchexec -e py -- pytest -q` | re-runs a command when files change |
| **hyperfine** | `time` | `hyperfine 'rg foo' 'grep -r foo'` | benchmarks with warmup and statistics |
| **ast-grep** (`sg`) | regex refactors | `sg -p 'console.log($A)' -r 'logger.debug($A)' -l ts` | structural search and replace that can't break syntax |
| **scc** | cloc, tokei | `scc`, `scc --by-file src/` | fast line counts, complexity and rough cost per language |
| **shellcheck / shfmt** | reading scripts closely | `shellcheck x.sh`, `shfmt -w -i 2 x.sh` | lint and format shell scripts (this repo's CI uses both) |
| **tealdeer** (`tldr`) | `man` for everyday use | `tldr tar`, `tldr --update` | the five examples you need, not fifty pages |
| **gum** | `read -p` prompts | `gum confirm "Deploy?" && …`, `gum choose a b c` | good-looking prompts and spinners for scripts |
| **protoc** | — | `protoc --go_out=. api.proto` | Protocol Buffers compiler |

---

## System, network, containers

| Tool | Replaces | How to use | Benefit |
|---|---|---|---|
| **bottom** (`btm`, `top`, `htop`) | top, htop, Activity Monitor | `btm`; `/` filters, `dd` kills, `Tab` moves between widgets | graphs for CPU, memory, network, disk and processes |
| **procs** (`ps`) | ps | `ps`, `ps node`, `procs --tree` | coloured, searchable, shows ports and a tree |
| **fastfetch** (`sysinfo`) | neofetch | `sysinfo` | OS, CPU (ARM or x64, M-series or Intel), memory and GPU at a glance |
| **gping** | ping | `gping google.com 1.1.1.1` | live latency graph for several hosts |
| **doggo** | dig | `doggo example.com MX`, `doggo @1.1.1.1 example.com` | readable DNS answers, DoH/DoT support |
| **lazydocker** (`ld`) | `docker ps` + logs | `ld` | containers, logs and stats in one screen |
| **docker-cli** (macOS) | Docker Desktop's CLI | `docker …` (talks to Podman, below) | only the client, with no Docker Desktop licence |

### Containers on a Mac: Podman

**Replaces:** Docker Desktop (not approved) and Rancher Desktop (unstable).
**Why Podman:** Intuit approves it, and it is light. It has no background daemon and runs a native arm64 VM on Apple's Hypervisor framework, with no Kubernetes running unless you ask for it. The engine, VM helpers, `docker` CLI and compose plugin all come from mise, so it needs no admin and no Homebrew. The only cask is the Podman Desktop GUI. Apple Silicon only.

`chezmoi apply` sets everything up through `dotfiles-containers setup`:
- a rootful VM sized to half your CPUs and RAM (max 8 GB), so ports below 1024, Docker socket mounts and Testcontainers behave as they do on Docker;
- the Zscaler root CA trusted inside the VM, so image pulls work on the corporate network;
- a `docker` context called `podman`, plus `DOCKER_HOST` in zsh for tools that ignore contexts;
- the `docker compose` plugin and the keychain credential helper.

```bash
docker run --rm -p 8080:80 nginx      # the docker CLI you already know
docker compose up -d                  # compose files work unchanged
podman machine start                  # after a reboot (or tick auto-start in Podman Desktop)
dotfiles-containers check             # every part, with the exact fix for anything wrong
```

| Tool | What it does |
|---|---|
| **podman** | Container engine and `podman machine` (the Linux VM) |
| **gvproxy**, **vfkit** | VM networking and VM runner; Podman finds them through `~/.config/containers/containers.conf` |
| **docker-compose** | `docker compose …`; `podman compose` uses it too |
| **docker-credential-osxkeychain** | Keeps `docker login` secrets in the macOS keychain |
| **Podman Desktop** | GUI for containers, images, volumes, and kind Kubernetes clusters |

If an image pull fails with `x509: certificate signed by unknown authority`, run `dotfiles-containers setup` to re-install the CA in the VM. For another root CA (a VPN, say), drop its `.pem` file into `~/.config/dotfiles/ca/` and run setup again. Linux (Fedora) runs Docker Engine directly and needs no VM.

**Work profile only:** **kubectl**, **k9s** (cluster UI: `k9s -n <ns>`), **kubectx / kubens** (switch context and namespace), **stern** (tail logs across pods: `stern api -n prod`), **helm**, **awscli**.

---

## AI coding CLIs (work profile)

Installed by mise on the work profile and upgraded weekly with everything else. Each one signs you in on its first run, once per machine.

| Command | What it is |
|---|---|
| `claude` | Claude Code. Its own updater is switched off (`DISABLE_AUTOUPDATER=1`) so mise stays the only copy. |
| `codex` | OpenAI Codex CLI |
| `grok` | Grok Build terminal agent |

## Desktop apps

| App | Launch | What it's for |
|---|---|---|
| **Ghostty** | Dock / app launcher | The terminal. GPU-rendered, native tabs and splits, Windows Terminal keys, so `Ctrl+C/V`, `Ctrl+Shift+T` and `Alt+Shift+=` work the same on every OS. Key table: [README → Ghostty](../README.md) |
| **VS Code** | `code .` | Main editor |
| **Grok Build** | `gb .` | AI editor (formerly Cursor) |
| **Antigravity 2.0** | `ag` (agent manager), `agi .` (IDE); personal profile only | Google's agent-first IDE |
| **Nerd Fonts** | — | JetBrains Mono and Meslo with icon glyphs for eza, yazi and starship |

**Same keys everywhere.** VS Code, Grok Build and Antigravity all get the **Windows** keybindings, generated from each editor's own defaults, so `Ctrl+C`, `Ctrl+Shift+P`, `Ctrl+P` and `Ctrl+/` behave the same on macOS, Linux and Windows. `Cmd` shortcuts still work on a Mac.

---

## Dotfiles commands

| Command | When to use it |
|---|---|
| `dotfiles-help` | You forgot a command. Lists everything on this page and greys out what is missing |
| `dotfiles-doctor` | Something looks wrong. Checks every part, gives the root cause and fix for each, and fixes the safe ones |
| `dotfiles-sync` | Shows drift between the repo and this machine, with a fix for each item |
| `dotfiles-sync --fix` | The repo wins: apply it and install whatever is missing |
| `dotfiles-sync --adopt` | The machine wins: record hand-installed tools and edited configs in the repo |
| `dotfiles-sync --pr` | Same as `--adopt`, but on a branch with a pull request, without touching your checkout |
| `dotfiles-gh-login` | Sign gh in to github.com (and the work host); `--check` only reports |
| `dotfiles-ssh-setup` | SSH remotes and signed commits per account; reuses a key that already works; `--check` only reports |
| `dotfiles-containers check` / `setup` | Podman VM, CA, docker context and plugins: report, or create and repair |
| `dotfiles-init` | Change the profile (work or personal) or the git identities |
| `reload` | Restart zsh after an apply |

A weekly job runs `dotfiles-auto-update`. It pulls, applies, runs `brew upgrade --greedy` and `mise upgrade`, and checks drift, then posts a notification with the result.

---

## Adding, upgrading, removing a tool

| I want to… | Do this |
|---|---|
| Try a CLI once | `mise x <tool> -- <cmd>` or `uvx` / `bunx` |
| Keep a CLI on every machine | Add it to `dot_config/mise/config.toml.tmpl`, then `chezmoi apply`. Or install it with `mise use -g <tool>` and run `dotfiles-sync --adopt` |
| Add a desktop app | Add the cask to `dot_config/packages/shared.toml` (or `work.toml` / `personal.toml`) and the Linux installer to `linux_apps` |
| Upgrade everything | `mise upgrade` (CLIs); `brew upgrade --greedy` (apps on macOS). Both run weekly anyway |
| Remove something | Delete it from the manifest, then `mise uninstall <tool>` / `brew uninstall --cask <app>` |

Where a new tool belongs (mise, brew, dnf or MDM) is set out in [DECISION.md](DECISION.md): if mise can install it, it goes in mise.
