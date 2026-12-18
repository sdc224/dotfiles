"""Unit tests: chezmoi templates (gates, prompts, ignore rules)."""

import unittest

from tests.lib import repo

REPO = repo.REPO_ROOT


def read(path: str) -> str:
    return (REPO / path).read_text()


class ChezmoiConfigTest(unittest.TestCase):
    def test_prompts_for_name_and_emails(self) -> None:
        text = read(".chezmoi.toml.tmpl")
        self.assertIn("promptStringOnce", text)
        self.assertIn('"Your name"', text)
        self.assertIn("Sourodeep Chatterjee", text)
        self.assertIn("Personal git email (~/Programming/Personal)", text)
        self.assertIn("sourodeep224@outlook.com", text)
        self.assertIn("Work git email (~/Programming/Work)", text)

    def test_work_email_prompt_only_on_work(self) -> None:
        text = read(".chezmoi.toml.tmpl")
        gate = text.index('if eq $profile "work"')
        self.assertGreater(text.index("Work git email"), gate)
        self.assertLess(text.index("Work git email"), text.index("{{- end -}}", gate))

    def test_data_keys(self) -> None:
        text = read(".chezmoi.toml.tmpl")
        for key in (
            "profile",
            "is_work",
            "name",
            "email",
            "personal_email",
            "work_email",
        ):
            self.assertRegex(text, rf"(?m)^\s*{key} = ", key)

    def test_profile_uses_prompt_choice_not_bool(self) -> None:
        text = read(".chezmoi.toml.tmpl")
        self.assertIn("promptChoiceOnce", text)
        self.assertIn('"Machine profile"', text)
        self.assertNotRegex(text, r"\bpromptBool\b")
        self.assertIn('"work"', text)
        self.assertIn('"personal"', text)
        self.assertIn("is_work", text)
        self.assertIn('eq .chezmoi.os "darwin"', text)

    def test_intellij_prompt_removed(self) -> None:
        text = read(".chezmoi.toml.tmpl")
        self.assertNotIn("install_intellij", text)
        self.assertNotIn("IntelliJ", text)


class ChezmoiIgnoreTest(unittest.TestCase):
    def test_docs_and_github_never_deployed(self) -> None:
        text = read(".chezmoiignore")
        self.assertIn("docs/", text)
        self.assertIn(".github/", text)

    def test_test_tooling_never_deployed(self) -> None:
        text = read(".chezmoiignore")
        for entry in ("tests/", "pyproject.toml", ".coveragerc"):
            self.assertIn(entry, text)

    def test_launchagents_macos_only(self) -> None:
        text = read(".chezmoiignore")
        self.assertIn("Library/", text)
        self.assertIn('ne .chezmoi.os "darwin"', text)

    def test_systemd_linux_only(self) -> None:
        text = read(".chezmoiignore")
        self.assertIn("dot_config/systemd/", text)
        self.assertIn('ne .chezmoi.os "linux"', text)

    def test_repo_only_files_never_deployed(self) -> None:
        text = read(".chezmoiignore")
        for entry in (
            "install.sh",
            "tools/",
            ".chezmoiremove",
        ):
            self.assertIn(entry, text)

    def test_chezmoiremove_lists_old_targets(self) -> None:
        text = read(".chezmoiremove")
        self.assertIn(".config/ide/keybindings.json", text)
        self.assertIn(".config/ide/intellij", text)

    def test_ide_state_dirs_ignored(self) -> None:
        text = read(".chezmoiignore")
        for entry in (".idea/", ".vscode/", ".cursor/", ".windsurf/"):
            self.assertIn(entry, text)


class GitconfigTemplateTest(unittest.TestCase):
    def test_name_email_templated(self) -> None:
        text = read("dot_gitconfig.tmpl")
        self.assertIn(".name", text)
        self.assertIn(".email", text)

    def test_gh_credential_helper_per_machine_default(self) -> None:
        # Outside the two trees: work machine -> enterprise host only,
        # personal machine -> github.com only.
        text = read("dot_gitconfig.tmpl")
        self.assertIn("gh auth git-credential", text)
        self.assertIn('[credential "https://{{ $workHost }}"]', text)
        self.assertIn('[credential "https://github.com"]', text)

    def test_folder_credentials_are_isolated(self) -> None:
        personal = read("dot_config/git/personal.gitconfig.tmpl")
        work = read("dot_config/git/work.gitconfig.tmpl")
        # Personal: github.com via gh as the personal user; work host disabled.
        self.assertIn("username = {{ .github_user }}", personal)
        p_work = personal.index('[credential "https://{{ $workHost }}"]')
        self.assertEqual(personal[p_work:].split("\n")[1].strip(), "helper =")
        # Work: enterprise host via gh; github.com credentials disabled.
        w_gh = work.index('[credential "https://github.com"]')
        self.assertEqual(work[w_gh:].split("\n")[1].strip(), "helper =")

    def test_new_data_keys_have_defaults(self) -> None:
        # Machines initialised before these prompts must keep applying.
        data = read(".chezmoidata.toml")
        self.assertIn('github_user = "sdc224"', data)
        self.assertIn('work_github_host = ""', data)

    def test_local_override_include(self) -> None:
        text = read("dot_gitconfig.tmpl")
        self.assertIn("~/.gitconfig_local", text)

    def test_per_folder_identity_includes(self) -> None:
        text = read("dot_gitconfig.tmpl")
        self.assertIn('[includeIf "gitdir:~/Programming/Personal/"]', text)
        self.assertIn("~/.config/git/personal.gitconfig", text)
        # Work include only when a work email was given.
        work = text.index('[includeIf "gitdir:~/Programming/Work/"]')
        self.assertIn("if or .work_email $workHost", text[:work])
        self.assertIn("~/.config/git/work.gitconfig", text)

    def test_personal_gitconfig_uses_personal_email(self) -> None:
        text = read("dot_config/git/personal.gitconfig.tmpl")
        self.assertIn(".personal_email", text)
        self.assertIn(".name", text)

    def test_delta_pager_kept(self) -> None:
        text = read("dot_gitconfig.tmpl")
        self.assertIn("pager = delta", text)


class ZshrcTemplateTest(unittest.TestCase):
    def test_zia_block_work_only_and_rancher_gone(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertTrue(repo.template_has_is_work_gate(text))
        self.assertIn("ZIA-CERT-STORE", text)
        self.assertNotIn("RANCHER DESKTOP", text)
        self.assertNotIn(".rd/bin", text)

    def test_podman_docker_host_apple_silicon_only(self) -> None:
        text = read("dot_zshrc.tmpl")
        block = text.split('(eq .chezmoi.arch "arm64") -}}', 1)[1].split("{{ end", 1)[0]
        self.assertIn("podman-machine-default-api.sock", block)
        self.assertIn("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", block)
        # No subprocess at shell start: the path is derived from TMPDIR.
        self.assertNotIn("$(podman", block)

    def test_claude_self_updater_off_on_work_only(self) -> None:
        # mise owns Claude Code; its own updater would install a second copy.
        text = read("dot_zshrc.tmpl")
        work = text.split("{{ if .is_work -}}", 1)[1].split("{{ end", 1)[0]
        self.assertIn("export DISABLE_AUTOUPDATER=1", work)
        self.assertEqual(text.count("DISABLE_AUTOUPDATER"), 1)

    def test_zsh_local_sourced(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertIn("~/.zsh_local", text)

    def test_mise_starship_zoxide_wired(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertIn("mise activate zsh", text)
        self.assertIn("starship init zsh", text)
        self.assertIn("zoxide init zsh", text)

    def test_dump_zsh_state_stub(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertIn("dump_zsh_state", text)

    def test_sources_zprofile_when_brew_missing(self) -> None:
        # IDE terminals often skip ~/.zprofile; pull in brew via it on macOS.
        text = read("dot_zshrc.tmpl")
        self.assertRegex(text, r"-z \$HOMEBREW_PREFIX")
        self.assertIn('"$(uname -s)" == Darwin', text)
        self.assertIn('source "$HOME/.zprofile"', text)

    def test_workspace_variables(self) -> None:
        text = read("dot_zshrc.tmpl")
        for var in ("PROGRAMMING", "WORK", "PERSONAL"):
            self.assertIn(f"export {var}=", text)

    def test_carapace_guarded_on_compdef(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertIn("$+functions[compdef]", text)
        self.assertLess(
            text.index("$+functions[compdef]"), text.index("carapace _carapace zsh")
        )

    def test_welcome_card_on_first_shell(self) -> None:
        text = read("dot_zshrc.tmpl")
        self.assertIn("show-welcome", text)
        self.assertIn("dotfiles-help --short", text)


class IdeKeysTemplateTest(unittest.TestCase):
    def test_no_intellij_or_profile_gating(self) -> None:
        text = read("run_onchange_after_30-ide-keys.sh.tmpl")
        self.assertNotIn("IntelliJ", text)
        self.assertNotIn("install_intellij", text)

    def test_deploys_to_code_grok_build_antigravity(self) -> None:
        text = read("run_onchange_after_30-ide-keys.sh.tmpl")
        # Grok Build is labelled as itself but still reads Cursor's folder.
        self.assertIn('APPS=("VS Code|Code" "Grok Build|Cursor")', text)
        gate = text.index("{{- if not .is_work }}")
        self.assertLess(gate, text.index('APPS+=("Antigravity IDE|Antigravity IDE"'))
        self.assertNotIn("Windsurf", text)
        self.assertIn('dest="$BASE/${entry#*|}/User"', text)
        self.assertIn('echo "ide-keys: ✓ $label"', text)
        self.assertNotIn('ide-keys: ✓ $app"', text)

    def test_picks_generated_file_per_os(self) -> None:
        text = read("run_onchange_after_30-ide-keys.sh.tmpl")
        self.assertIn("keybindings.macos.json", text)
        self.assertIn("keybindings.linux.json", text)
        self.assertIn("Library/Application Support", text)
        self.assertIn("XDG_CONFIG_HOME", text)

    def test_backs_up_before_overwrite(self) -> None:
        text = read("run_onchange_after_30-ide-keys.sh.tmpl")
        self.assertIn(".backup.", text)

    def test_src_dir_appends_ide_subdir(self) -> None:
        # Same CHEZMOI_SOURCE_DIR root regression as the package dispatcher:
        # when set, it is the source root — must append /dot_config/ide.
        text = read("run_onchange_after_30-ide-keys.sh.tmpl")
        self.assertIn(
            "${CHEZMOI_SOURCE_DIR:-$HOME/.local/share/chezmoi}/dot_config/ide",
            text,
        )
        self.assertNotIn(
            "${CHEZMOI_SOURCE_DIR:-$HOME/.local/share/chezmoi/dot_config/ide}",
            text,
        )


if __name__ == "__main__":
    unittest.main()


class ZinitIceTest(unittest.TestCase):
    def test_wait_ice_suffix_is_a_b_or_c(self) -> None:
        # zinit warns "invalid suffix letter" for anything else (seen: 0d/0e/0f).
        import re

        text = (REPO / "dot_zshrc.tmpl").read_text()
        waits = re.findall(r'wait"(\d+)([a-z]?)"', text)
        self.assertTrue(waits)
        for _, suffix in waits:
            self.assertIn(suffix, ("", "a", "b", "c"))
