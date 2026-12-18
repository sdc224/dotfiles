"""Unit tests: package manifests (shared/work/personal) + mise-first policy.

Covers docs/DECISION.md rules, the dispatcher merge order, work-profile
assumptions (MySQL work-only, no casks on work), and MDM exclusions.
"""

import pathlib
import unittest

from tests.lib import repo

REPO = repo.REPO_ROOT
SHARED = repo.load_toml(REPO / "dot_config/packages/shared.toml")
WORK = repo.load_toml(REPO / "dot_config/packages/work.toml")
PERSONAL = repo.load_toml(REPO / "dot_config/packages/personal.toml")


class ManifestShapeTest(unittest.TestCase):
    def test_all_manifests_parse(self) -> None:
        for manifest in (SHARED, WORK, PERSONAL):
            self.assertIsInstance(manifest, dict)

    def test_expected_sections_only(self) -> None:
        allowed = {"brew", "cask", "dnf", "flatpak", "linux_apps", "winget"}
        for manifest in (SHARED, WORK, PERSONAL):
            self.assertTrue(set(manifest) <= allowed, set(manifest) - allowed)

    def test_entries_are_nonempty_strings(self) -> None:
        for manifest in (SHARED, WORK, PERSONAL):
            for backend, names in repo.manifest_entries(manifest).items():
                for name in names:
                    self.assertIsInstance(name, str)
                    self.assertTrue(name.strip(), f"{backend} has blank entry")

    def test_no_duplicates_within_manifest(self) -> None:
        for manifest in (SHARED, WORK, PERSONAL):
            for backend, names in repo.manifest_entries(manifest).items():
                self.assertEqual(len(names), len(set(names)), f"dup in {backend}")

    def test_manifest_files_exist(self) -> None:
        for name in ("shared.toml", "work.toml", "personal.toml"):
            self.assertTrue((REPO / "dot_config/packages" / name).is_file())


class LinuxAppsTest(unittest.TestCase):
    def test_shared_linux_apps_have_named_installers(self) -> None:
        apps = SHARED["linux_apps"]["apps"]
        script = (REPO / "run_after_15-linux-apps.sh.tmpl").read_text()
        self.assertEqual(
            sorted(apps),
            sorted(
                [
                    "ghostty",
                    "vscode",
                    "grok-build-app",
                ]
            ),
        )
        for app in apps + PERSONAL["linux_apps"]["apps"]:
            self.assertIn(app, script, f"no installer for linux app {app}")

    def test_antigravity_linux_apps_are_personal_only(self) -> None:
        self.assertEqual(WORK["linux_apps"]["apps"], [])
        self.assertEqual(
            sorted(PERSONAL["linux_apps"]["apps"]),
            ["antigravity", "antigravity-ide"],
        )


class MiseFirstPolicyTest(unittest.TestCase):
    def test_no_banned_tools_in_any_manifest(self) -> None:
        bad = repo.find_bannedDeclarations(SHARED, WORK, PERSONAL)
        self.assertEqual(bad, [], f"banned backends declared: {bad}")

    def test_each_banned_tool_individually(self) -> None:
        for tool in sorted(repo.BANNED_SYSTEM_BACKENDS):
            for manifest in (SHARED, WORK, PERSONAL):
                entries = repo.manifest_entries(manifest)
                for backend in ("brew", "dnf", "winget"):
                    self.assertNotIn(tool, entries[backend])

    def test_no_transitive_brew_deps_declared(self) -> None:
        for manifest, label in (
            (SHARED, "shared"),
            (WORK, "work"),
            (PERSONAL, "personal"),
        ):
            self.assertEqual(
                repo.find_transitive_declarations(manifest),
                [],
                f"{label} lists transitive deps",
            )

    def test_protobuf_awscli_tealdeer_docker_moved_to_mise(self) -> None:
        # These used to be brew formulae; mise owns them now.
        for manifest in (SHARED, WORK, PERSONAL):
            brew = repo.manifest_entries(manifest)["brew"]
            for name in ("protobuf", "awscli", "tealdeer", "docker"):
                self.assertNotIn(name, brew)

    def test_brew_formulae_are_minimal(self) -> None:
        self.assertEqual(repo.manifest_entries(SHARED)["brew"], ["git", "duti"])
        self.assertEqual(repo.manifest_entries(WORK)["brew"], ["mysql"])
        self.assertEqual(repo.manifest_entries(PERSONAL)["brew"], [])


class WorkProfileTest(unittest.TestCase):
    def test_work_has_mysql_only_formula(self) -> None:
        brew = repo.manifest_entries(WORK)["brew"]
        self.assertIn("mysql", brew)
        self.assertNotIn("awscli", brew)

    def test_work_has_no_casks(self) -> None:
        self.assertEqual(repo.manifest_entries(WORK)["cask"], [])

    def test_shared_casks(self) -> None:
        casks = repo.manifest_entries(SHARED)["cask"]
        for cask in (
            "ghostty",
            "visual-studio-code",
            "grok-build-app",
        ):
            self.assertIn(cask, casks)
        # AI CLIs are mise tools on the work profile, never casks.
        for cask in ("grok-build", "claude-code", "codex"):
            self.assertNotIn(cask, casks)
        for cask in ("antigravity", "antigravity-ide", "antigravity-cli"):
            self.assertNotIn(cask, casks, "Antigravity is personal-only")
        nerd = [c for c in casks if c.startswith("font-") and "nerd-font" in c]
        self.assertEqual(len(nerd), 2, nerd)

    def test_antigravity_casks_are_personal_only(self) -> None:
        personal = repo.manifest_entries(PERSONAL)["cask"]
        self.assertEqual(sorted(personal), ["antigravity", "antigravity-ide"])

    def test_flagged_zed_never_declared(self) -> None:
        # Flagged by endpoint security: gone from every manifest and OS list.
        for path in sorted((REPO / "dot_config/packages").glob("*.toml")):
            self.assertNotIn("zed", path.read_text().lower(), path.name)

    def test_antigravity_cli_never_declared(self) -> None:
        for m in (SHARED, WORK, PERSONAL):
            entries = repo.manifest_entries(m)
            for names in entries.values():
                self.assertNotIn("antigravity-cli", names)

    def test_removed_apps_never_declared(self) -> None:
        # Not approved or renamed: IntelliJ, Toolbox, Windsurf, Postman, Cursor.
        removed = {
            "intellij-idea",
            "jetbrains-toolbox",
            "windsurf",
            "devin-desktop",
            "postman",
            "cursor",
            "com.getpostman.Postman",
        }
        for manifest in (SHARED, WORK, PERSONAL):
            for backend, names in repo.manifest_entries(manifest).items():
                self.assertTrue(
                    removed.isdisjoint(names), f"removed app in {backend}: {names}"
                )

    def test_personal_has_no_flatpaks(self) -> None:
        self.assertEqual(repo.manifest_entries(PERSONAL)["flatpak"], [])

    def test_personal_has_no_mysql(self) -> None:
        entries = repo.manifest_entries(PERSONAL)
        for backend, names in entries.items():
            self.assertNotIn("mysql", names, backend)

    def test_personal_has_fedora_tools(self) -> None:
        dnf = repo.manifest_entries(PERSONAL)["dnf"]
        self.assertIn("neovim", dnf)
        self.assertIn("distrobox", dnf)
        for package in (
            "docker-ce",
            "docker-ce-cli",
            "containerd.io",
            "docker-buildx-plugin",
            "docker-compose-plugin",
        ):
            self.assertIn(package, dnf)

    def test_work_and_personal_do_not_overlap(self) -> None:
        for backend in ("brew", "cask", "dnf", "flatpak", "winget"):
            overlap = set(repo.manifest_entries(WORK)[backend]) & set(
                repo.manifest_entries(PERSONAL)[backend]
            )
            self.assertEqual(overlap, set(), f"overlap in {backend}")

    def test_podman_desktop_cask_and_no_docker_desktop(self) -> None:
        casks = repo.manifest_entries(SHARED)["cask"]
        self.assertIn("podman-desktop", casks)
        for manifest in (SHARED, WORK, PERSONAL):
            names = repo.manifest_entries(manifest)["cask"]
            self.assertTrue({"docker", "docker-desktop", "rancher"}.isdisjoint(names))

    def test_mdm_apps_never_declared(self) -> None:
        mdm = {"slack", "zoom", "rancher-desktop", "slack-app", "zoom-app"}
        for manifest in (SHARED, WORK, PERSONAL):
            for backend, names in repo.manifest_entries(manifest).items():
                self.assertTrue(mdm.isdisjoint(names), f"MDM app in {backend}")


class DispatcherMergeTest(unittest.TestCase):
    def test_work_plan_contains_shared_plus_work(self) -> None:
        plan = repo.merged_plan(SHARED, WORK)
        self.assertIn("brew:git", plan)
        self.assertIn("brew:duti", plan)
        self.assertIn("brew:mysql", plan)
        self.assertIn("cask:ghostty", plan)
        self.assertNotIn("brew:awscli", plan)
        self.assertNotIn("cask:jetbrains-toolbox", plan)
        self.assertNotIn("cask:windsurf", plan)

    def test_personal_plan_contains_shared_plus_personal(self) -> None:
        plan = repo.merged_plan(SHARED, PERSONAL)
        self.assertIn("brew:git", plan)
        self.assertIn("dnf:neovim", plan)
        self.assertNotIn("brew:mysql", plan)
        self.assertNotIn("cask:jetbrains-toolbox", plan)

    def test_plan_dedupes_shared_first(self) -> None:
        plan = repo.merged_plan(SHARED, WORK)
        self.assertEqual(len(plan), len(set(plan)))
        self.assertLess(plan.index("brew:git"), plan.index("brew:mysql"))

    def test_plan_for_backend_filters(self) -> None:
        plan = repo.merged_plan(SHARED, WORK)
        brew = repo.plan_for_backend(plan, "brew")
        self.assertIn("git", brew)
        self.assertIn("mysql", brew)
        self.assertNotIn("awscli", brew)

    def test_missing_overlay_loads_empty(self) -> None:
        missing = repo.load_toml(pathlib.Path("/nonexistent/overlay.toml"))
        plan = repo.merged_plan(SHARED, missing)
        self.assertIn("brew:git", plan)

    def test_extras_drift_helper(self) -> None:
        declared = {"git", "awscli"}
        self.assertEqual(
            repo.extras_vs_declared({"git", "hand-brewed"}, declared, set()),
            ["hand-brewed"],
        )
        self.assertEqual(repo.extras_vs_declared({"git"}, declared, set()), [])

    def test_merge_dedupes_across_overlays(self) -> None:
        shared = {"brew": {"formulae": ["git", "duti"]}}
        overlay = {"brew": {"formulae": ["git", "awscli"]}}
        self.assertEqual(
            repo.merged_plan(shared, overlay),
            ["brew:git", "brew:duti", "brew:awscli"],
        )

    def test_banned_tool_flagged_in_synthetic_manifest(self) -> None:
        bad_manifest = {"brew": {"formulae": ["git", "node"]}}
        bad = repo.find_bannedDeclarations(bad_manifest)
        self.assertEqual(bad, ["brew:node"])

    def test_transitive_dep_flagged_except_protobuf(self) -> None:
        self.assertEqual(
            repo.find_transitive_declarations({"brew": {"formulae": ["openssl@3"]}}),
            ["openssl@3"],
        )
        self.assertEqual(
            repo.find_transitive_declarations({"brew": {"formulae": ["protobuf"]}}),
            [],
        )


if __name__ == "__main__":
    unittest.main()
