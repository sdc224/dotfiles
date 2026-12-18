"""Unit tests: mise config template (runtimes, CLIs, work-gating)."""

import unittest

from tests.lib import repo

TEXT = (repo.REPO_ROOT / "dot_config/mise/config.toml.tmpl").read_text()

EXPECTED_TOOLS = [
    "java",
    "rust",
    "node",
    "python",
    "starship",
    "usage",
    "uv",
    "dart",
    "chezmoi",
    "ripgrep",
    "bat",
    "fd",
    "eza",
    "delta",
    "dust",
    "duf",
    "fzf",
    "zoxide",
    "lazygit",
    "lazydocker",
    "gping",
    "bottom",
    "atuin",
    "gh",
    "gum",
    "yazi",
    "bun",
    "pnpm",
    "go",
    "tealdeer",
    "protoc",
    "carapace",
    "television",
    "github:dalance/procs",
    "github:boyter/scc",
]

WORK_ONLY = [
    "kubectl",
    "k9s",
    "kubectx",
    "stern",
    "helm",
    "awscli",
    "claude",
    "codex",
    "grok",
]


class MiseTemplateTest(unittest.TestCase):
    def test_template_gates_on_is_work(self) -> None:
        self.assertTrue(repo.template_has_is_work_gate(TEXT))

    def test_kubectl_work_only(self) -> None:
        work_tools = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=True))
        personal_tools = repo.mise_tool_names(
            repo.render_mise_template(TEXT, is_work=False)
        )
        self.assertIn("kubectl", work_tools)
        self.assertNotIn("kubectl", personal_tools)

    def test_all_expected_tools_present_in_work_render(self) -> None:
        tools = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=True))
        for tool in EXPECTED_TOOLS + WORK_ONLY:
            self.assertIn(tool, tools, f"mise missing {tool}")

    def test_shared_tools_present_in_personal_render(self) -> None:
        tools = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=False))
        for tool in EXPECTED_TOOLS:
            self.assertIn(tool, tools, f"personal mise missing {tool}")
        for tool in WORK_ONLY:
            self.assertNotIn(tool, tools, f"personal mise has work tool {tool}")

    def test_no_brew_duplicates_of_mise_tools(self) -> None:
        # Every mise-owned CLI must not appear in system manifests either.
        shared = repo.load_toml(repo.REPO_ROOT / "dot_config/packages/shared.toml")
        entries = repo.manifest_entries(shared)
        for tool in ("node", "python", "gh", "gum"):
            self.assertNotIn(tool, entries["brew"])

    def test_render_is_valid_toml(self) -> None:
        import tomllib

        for is_work in (True, False):
            for os_name in ("darwin", "linux"):
                rendered = repo.render_mise_template(
                    TEXT, is_work=is_work, os_name=os_name
                )
                data = tomllib.loads(rendered)
                self.assertIn("tools", data)
                self.assertIn("settings", data)

    def test_docker_cli_macos_only(self) -> None:
        mac = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=False))
        linux = repo.mise_tool_names(
            repo.render_mise_template(TEXT, is_work=False, os_name="linux")
        )
        self.assertIn("docker-cli", mac)
        self.assertNotIn("docker-cli", linux)

    def test_podman_toolchain_apple_silicon_only(self) -> None:
        # Podman ships macOS binaries for arm64 only; helpers come from mise
        # too (no brew, no admin). Linux keeps Docker Engine.
        podman = [
            "podman",
            "github:containers/gvisor-tap-vsock",
            "github:crc-org/vfkit",
            "docker-compose",
            "github:docker/docker-credential-helpers",
        ]
        for is_work in (True, False):
            mac = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=is_work))
            for tool in podman:
                self.assertIn(tool, mac)
        intel = repo.mise_tool_names(
            repo.render_mise_template(TEXT, is_work=True, arch="amd64")
        )
        linux = repo.mise_tool_names(
            repo.render_mise_template(TEXT, is_work=True, os_name="linux")
        )
        for tool in podman:
            self.assertNotIn(tool, intel)
            self.assertNotIn(tool, linux)
        self.assertIn("docker-cli", intel)

    def test_credential_helper_renamed_to_plugin_name(self) -> None:
        # Release assets are versioned; docker looks up the bare name.
        self.assertIn('bin = "docker-credential-osxkeychain"', TEXT)

    def test_no_terminal_multiplexer(self) -> None:
        # Removed on purpose (9b716bc): zellij/tmux auto-attach confuses IDE
        # and agent terminals (VS Code, Grok Build, Claude). Ghostty does tabs
        # and splits locally.
        for is_work in (True, False):
            tools = repo.mise_tool_names(
                repo.render_mise_template(TEXT, is_work=is_work)
            )
            self.assertNotIn("zellij", tools)
            self.assertNotIn("tmux", tools)

    def test_no_cargo_backends(self) -> None:
        # procs/scc come as prebuilt github binaries, never compiled from source.
        tools = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=True))
        self.assertEqual([t for t in tools if t.startswith("cargo:")], [])

    def test_moved_brew_tools_now_in_mise(self) -> None:
        tools = repo.mise_tool_names(repo.render_mise_template(TEXT, is_work=True))
        for tool in ("awscli", "tealdeer", "protoc", "docker-cli"):
            self.assertIn(tool, tools)


if __name__ == "__main__":
    unittest.main()
