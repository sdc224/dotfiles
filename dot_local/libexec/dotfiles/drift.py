"""Drift engine for dotfiles-sync: compare THIS machine with the repo.

Four kinds of drift, each with the exact command that resolves it:
  files     chezmoi-managed files edited locally, or repo changes not applied
  missing   declared in a manifest but not installed
  extra     installed by hand but not declared in any manifest
  failed    the last `chezmoi apply` recorded a failure (report.tsv)

The manifests are the same ones the package dispatcher reads:
dot_config/packages/{shared,<profile>}.toml and the mise config.
Standard library only (needs Python 3.11+ for tomllib).
"""

from __future__ import annotations

import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tomllib

HOME = pathlib.Path.home()
STATE = pathlib.Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "dotfiles"
REPORT = STATE / "report.tsv"
OS = platform.system()  # Darwin | Linux

# Not approved: never adopted into a manifest, always reported for removal.
DENY = {"jetbrains-toolbox", "postman", "com.getpostman.Postman",
        "com.jetbrains.Toolbox", "intellij-idea", "intellij-idea-ce"}

# Known brew probe failures -> exact fix (keyed by the first 40 chars).
BREW_FIX = {
    "Error: Homebrew's master branch is no lo": "git -C \"$(brew --repo)\" checkout -B main origin/main && brew update",
}

# Manifest section -> (key, backend label) per OS.
SECTIONS = {
    "Darwin": [("brew", "formulae", "brew"), ("cask", "casks", "cask")],
    "Linux": [("dnf", "packages", "dnf"), ("flatpak", "packages", "flatpak"),
              ("linux_apps", "apps", "app")],
}


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def have(tool: str) -> bool:
    return shutil.which(tool) is not None


# ---------------------------------------------------------------- context
def source_dir() -> pathlib.Path:
    env = os.environ.get("CHEZMOI_SOURCE_DIR")
    if env:
        return pathlib.Path(env)
    if have("chezmoi"):
        p = run(["chezmoi", "source-path"])
        if p.returncode == 0 and p.stdout.strip():
            return pathlib.Path(p.stdout.strip())
    return HOME / ".local/share/chezmoi"


def profile() -> str:
    env = os.environ.get("DOTFILES_PROFILE")
    if env:
        return env
    if have("chezmoi"):
        p = run(["chezmoi", "data", "--format", "json"])
        if p.returncode == 0:
            try:
                return json.loads(p.stdout).get("profile", "personal")
            except json.JSONDecodeError:
                pass
    return "personal"


def load_manifests(repo: pathlib.Path, prof: str) -> dict[str, set[str]]:
    declared: dict[str, set[str]] = {}
    for name in ("shared.toml", f"{prof}.toml"):
        path = repo / "dot_config/packages" / name
        if not path.exists():
            continue
        data = tomllib.loads(path.read_text())
        for section, key, label in SECTIONS.get(OS, []):
            declared.setdefault(label, set()).update((data.get(section) or {}).get(key, []))
    return declared


def last_report() -> list[tuple[str, str, str, str]]:
    if not REPORT.exists():
        return []
    rows = []
    for line in REPORT.read_text().splitlines():
        parts = (line.split("\t") + ["", "", "", ""])[:4]
        rows.append(tuple(parts))  # type: ignore[arg-type]
    return rows


# ---------------------------------------------------------------- probes
class ProbeError(Exception):
    """A package manager could not be queried: report the cause, not drift."""


def installed_brew() -> dict[str, set[str]]:
    # `brew leaves --installed-on-request` = formulae you asked for that
    # nothing else depends on. No hardcoded dependency allowlist needed.
    leaves = run(["brew", "leaves", "--installed-on-request"])
    casks = run(["brew", "list", "--cask", "-1"])
    for r in (leaves, casks):
        if r.returncode != 0:
            cause = (r.stderr or r.stdout).strip().splitlines()
            raise ProbeError(cause[0] if cause else f"brew exited {r.returncode}")
    return {"brew": set(leaves.stdout.split()), "cask": set(casks.stdout.split())}


def installed_flatpak() -> set[str]:
    p = run(["flatpak", "list", "--app", "--columns=application"])
    return {x.strip() for x in p.stdout.splitlines() if x.strip() and x.strip() != "Application"}


def rpm_missing(pkgs: set[str]) -> set[str]:
    return {p for p in pkgs if run(["rpm", "-q", p]).returncode != 0}


def mise_state() -> tuple[list[str], list[str], list[str]]:
    """Return (missing, extra, stale_versions) for mise tools."""
    p = run(["mise", "ls", "--json"], cwd=HOME)
    if p.returncode != 0:
        return [], [], []
    try:
        data = json.loads(p.stdout or "{}")
    except json.JSONDecodeError:
        return [], [], []
    missing, extra, stale = [], [], []
    for tool, entries in data.items():
        requested = [e for e in entries if e.get("source")]
        if not requested:
            extra.append(tool)
            continue
        if any(not e.get("installed") for e in requested):
            missing.append(tool)
        if any(e.get("installed") and not e.get("source") for e in entries):
            stale.append(tool)
    return sorted(missing), sorted(extra), sorted(stale)


def chezmoi_files() -> tuple[list[str], list[str]]:
    """(edited_locally, not_applied). Scripts are excluded: run_after_*
    scripts run on every apply by design and are not drift."""
    if not have("chezmoi"):
        return [], []
    p = run(["chezmoi", "status", "--exclude=scripts"])
    edited, pending = [], []
    for line in p.stdout.splitlines():
        if len(line) < 4:
            continue
        local, target, path = line[0], line[1], line[3:]
        if local != " ":
            edited.append(path)
        elif target != " ":
            pending.append(path)
    return edited, pending


# ---------------------------------------------------------------- engine
def detect() -> dict:
    repo = source_dir()
    prof = profile()
    declared = load_manifests(repo, prof)
    report = last_report()
    skipped = {(b, n) for s, b, n, _ in report if s in ("skipped", "manual")}
    drift: dict = {"os": OS, "profile": prof, "repo": str(repo),
                   "files_edited": [], "files_pending": [],
                   "missing": [], "extra": [], "failed": [], "notes": [],
                   "probe_errors": []}

    drift["files_edited"], drift["files_pending"] = chezmoi_files()

    inst = None
    if OS == "Darwin" and have("brew"):
        try:
            inst = installed_brew()
        except ProbeError as e:
            drift["probe_errors"].append(("brew", str(e), BREW_FIX.get(str(e)[:40], "brew doctor")))
    if inst is not None:
        for label in ("brew", "cask"):
            for name in sorted(declared.get(label, set()) - inst[label]):
                if (label, name) in skipped:
                    drift["notes"].append(f"{label} {name}: skipped by design on this machine")
                elif label == "cask" and any(
                    r[0] == "ok" and r[1] == "cask" and r[2] == name for r in report
                ):
                    continue  # app present outside Homebrew (recorded ok)
                else:
                    drift["missing"].append((label, name))
            for name in sorted(inst[label] - declared.get(label, set())):
                drift["extra"].append((label, name))

    if OS == "Linux":
        if have("rpm") and declared.get("dnf"):
            for name in sorted(rpm_missing(declared["dnf"])):
                drift["missing"].append(("dnf", name))
        if have("flatpak"):
            inst = installed_flatpak()
            for name in sorted(declared.get("flatpak", set()) - inst):
                drift["missing"].append(("flatpak", name))
            for name in sorted(inst - declared.get("flatpak", set())):
                drift["extra"].append(("flatpak", name))
        for s, b, n, _ in report:
            if b == "app" and s != "ok" and n in declared.get("app", set()):
                drift["missing"].append(("app", n))

    if have("mise"):
        missing, extra, stale = mise_state()
        drift["missing"] += [("mise", t) for t in missing]
        drift["extra"] += [("mise", t) for t in extra]
        if stale:
            drift["notes"].append(
                f"mise keeps old versions of {len(stale)} tool(s); `mise prune` frees the space")

    drift["failed"] = [(b, n, d) for s, b, n, d in report if s == "failed"]
    return drift


def has_drift(d: dict) -> bool:
    return any(d[k] for k in ("files_edited", "files_pending", "missing", "extra",
                              "failed", "probe_errors"))


# ---------------------------------------------------------------- output
REMOVE = {"brew": "brew uninstall {}", "cask": "brew uninstall --cask {}",
          "flatpak": "flatpak uninstall --user {}", "mise": "mise uninstall --all {}"}


def manifest_for(label: str, prof: str) -> str:
    if label == "mise":
        return "dot_config/mise/config.toml.tmpl"
    return f"dot_config/packages/{prof}.toml"


def print_report(d: dict) -> None:
    say = print
    say(f"== dotfiles-sync: {d['os']} / {d['profile']} (repo: {d['repo']}) ==")
    if not has_drift(d):
        say("✓ no drift detected: files, packages and tools match the repo")
    if d["files_pending"]:
        say(f"\n↓ repo changes not applied yet ({len(d['files_pending'])}):")
        for p in d["files_pending"]:
            say(f"    ~/{p}")
        say("  fix: chezmoi apply            (or: dotfiles-sync --fix)")
    if d["files_edited"]:
        say(f"\n✎ files edited on this machine ({len(d['files_edited'])}):")
        for p in d["files_edited"]:
            say(f"    ~/{p}      see: chezmoi diff ~/{p}")
        say("  keep the edit : chezmoi re-add <file>   (or: dotfiles-sync --adopt)")
        say("  drop the edit : chezmoi apply --force <file>")
    if d["missing"]:
        say(f"\n✗ declared but not installed ({len(d['missing'])}):")
        for label, name in d["missing"]:
            say(f"    {label:8} {name}")
        say("  fix: dotfiles-sync --fix      (runs chezmoi apply + mise install)")
    denied = [(lb, n) for lb, n in d["extra"] if n in DENY]
    if denied:
        say(f"\n⛔ not approved, remove ({len(denied)}):")
        for label, name in denied:
            say(f"    {label:8} {name:32} {REMOVE[label].format(name)}")
    if d["extra"]:
        say(f"\n+ installed by hand, not in any manifest ({len(d['extra'])}):")
        for label, name in d["extra"]:
            say(f"    {label:8} {name:32} remove: {REMOVE[label].format(name)}")
        # Old marker strings kept for scripts that grep them.
        for label in ("brew", "cask", "flatpak"):
            names = [n for lb, n in d["extra"] if lb == label]
            if names:
                tag = "EXTRA-FLATPAK" if label == "flatpak" else "EXTRA-BREW"
                say(f"  {tag}:{','.join(names)}")
        say("  keep them: dotfiles-sync --adopt   (packages go into "
            f"{manifest_for('brew', d['profile'])}; mise tools are listed for "
            f"{manifest_for('mise', d['profile'])})")
    if d["failed"]:
        say(f"\n! last apply recorded failures ({len(d['failed'])}):")
        for backend, name, detail in d["failed"]:
            say(f"    {backend:8} {name}: {detail}")
        say("  cause + fix: dotfiles-doctor")
    for tool, cause, fixcmd in d["probe_errors"]:
        say(f"\n! could not read {tool} state (its packages were not compared)")
        say(f"    cause: {cause}")
        say(f"    fix:   {fixcmd}")
    for n in d["notes"]:
        say(f"  · {n}")


# ---------------------------------------------------------------- actions
def fix(d: dict) -> int:
    rc = 0
    if d["files_pending"] or d["missing"] or d["failed"]:
        print("→ chezmoi apply")
        rc |= subprocess.call(["chezmoi", "apply"])
    if any(lb == "mise" for lb, _ in d["missing"]) and have("mise"):
        print("→ mise install")
        rc |= subprocess.call(["mise", "install", "--yes"], cwd=HOME)
    return rc


def add_to_toml(path: pathlib.Path, section: str, key: str, names: list[str]) -> bool:
    """Append names to `key = [...]` inside [section], keeping comments."""
    text = path.read_text()
    lines = text.splitlines(keepends=True)
    in_sec, start = False, None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("["):
            in_sec = s == f"[{section}]"
            continue
        if in_sec and re.match(rf"{re.escape(key)}\s*=\s*\[", s):
            start = i
            break
    if start is None:
        return False
    items = "".join(f'  "{n}",\n' for n in names)
    if re.search(r"\[\s*\]", lines[start]):
        lines[start] = re.sub(r"\[\s*\]", "[\n" + items + "]", lines[start])
    else:
        end = next(j for j in range(start, len(lines)) if lines[j].strip().startswith("]"))
        lines[end:end] = [items]
    new = "".join(lines)
    tomllib.loads(new)  # never write an invalid manifest
    path.write_text(new)
    return True


def adopt(d: dict) -> list[str]:
    """Record this machine's state into the repo. Returns changed repo paths."""
    repo = pathlib.Path(d["repo"])
    changed: list[str] = []
    keys = {"brew": ("brew", "formulae"), "cask": ("cask", "casks"),
            "flatpak": ("flatpak", "packages")}
    for label, (section, key) in keys.items():
        names = [n for lb, n in d["extra"] if lb == label and n not in DENY]
        if not names:
            continue
        rel = manifest_for(label, d["profile"])
        if add_to_toml(repo / rel, section, key, names):
            print(f"✓ added {', '.join(names)} to {rel} [{section}]")
            changed.append(rel)
    mise_extra = [n for lb, n in d["extra"] if lb == "mise"]
    if mise_extra:
        print("· mise tools are not auto-added (the config is a template). Add to "
              "dot_config/mise/config.toml.tmpl:")
        for n in mise_extra:
            print(f'    "{n}" = "latest"')
    for p in d["files_edited"]:
        src = run(["chezmoi", "source-path", str(HOME / p)]).stdout.strip()
        if src.endswith(".tmpl"):
            print(f"· ~/{p} comes from a template; move the change into it by hand: "
                  f"chezmoi edit ~/{p}")
            continue
        if run(["chezmoi", "re-add", str(HOME / p)]).returncode == 0 and src:
            print(f"✓ re-added ~/{p}")
            changed.append(os.path.relpath(src, repo))
        else:
            print(f"✗ re-add failed for ~/{p}: see chezmoi diff ~/{p}")
    return sorted(set(changed))


def open_pr(repo: pathlib.Path, paths: list[str]) -> int:
    if not paths:
        print("nothing to record: no manifest or file changes")
        return 0
    if not have("gh") or run(["gh", "auth", "status"]).returncode != 0:
        print("gh is missing or not logged in: run `gh auth login`, then dotfiles-sync --pr")
        return 1
    host = platform.node().split(".")[0] or "machine"
    branch = f"sync/{host}-{run(['date', '+%Y%m%d%H%M%S']).stdout.strip()}"
    title = "chore(sync): 🤖 record local machine drift"
    git = ["git", "-C", str(repo)]
    base = run(git + ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    steps = [
        git + ["switch", "-c", branch],
        git + ["add", "--", *paths],
        git + ["commit", "-m", title, "--", *paths],
        git + ["push", "-u", "origin", branch],
    ]
    for cmd in steps:
        r = run(cmd)
        if r.returncode != 0:
            print(f"✗ {' '.join(cmd[3:])}: {(r.stderr or r.stdout).strip()}")
            run(git + ["switch", base])
            return 1
    body = (f"Opened by `dotfiles-sync --pr` on {OS} ({host}).\n\n"
            "Files:\n" + "".join(f"- `{p}`\n" for p in paths))
    r = run(["gh", "pr", "create", "--title", title, "--body", body], cwd=repo)
    print(r.stdout.strip() or r.stderr.strip())
    run(git + ["switch", base])
    return r.returncode


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "--report"
    if mode in ("-h", "--help"):
        print(__doc__)
        print("usage: dotfiles-sync [--check | --fix | --adopt | --pr | --json]")
        print("  (none)   report drift and how to fix each item")
        print("  --check  same report, exit 1 when there is drift (for scripts)")
        print("  --fix    repo wins: chezmoi apply + install what is missing")
        print("  --adopt  machine wins: add hand-installed packages to the manifests")
        print("           and re-add locally edited files into the repo")
        print("  --pr     --adopt, then commit only those files and open a PR")
        print("  --json   machine-readable report")
        return 0
    d = detect()
    if mode == "--json":
        print(json.dumps(d, indent=2))
        return 1 if has_drift(d) else 0
    print_report(d)
    if mode == "--check":
        return 1 if has_drift(d) else 0
    if mode == "--fix":
        return fix(d)
    if mode in ("--adopt", "--pr"):
        paths = adopt(d)
        return open_pr(pathlib.Path(d["repo"]), paths) if mode == "--pr" else 0
    if has_drift(d):
        print("\nnext: dotfiles-sync --fix (repo wins) or --adopt (machine wins)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
