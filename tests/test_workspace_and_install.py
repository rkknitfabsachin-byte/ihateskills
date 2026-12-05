"""Focused checks for workspace isolation and Codex MCP config merging."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sf import config, index, install


class WorkspaceIndexTests(unittest.TestCase):
    def _write_skill(self, workspace: Path, name: str, phrase: str) -> Path:
        skill = workspace / ".agents" / "skills" / name / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            f"---\nname: {name}\ndescription: {phrase}\n---\n\n{phrase}\n",
            encoding="utf-8",
        )
        return skill

    def test_project_roots_and_database_are_workspace_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            appdata = base / "skillfinder-data"
            first = base / "repo-one"
            second = base / "repo-two"
            first.mkdir()
            second.mkdir()
            self._write_skill(first, "alpha-workflow", "alpha workspace-specific deployment")
            self._write_skill(second, "beta-workflow", "beta workspace-specific migration")

            with patch.dict(os.environ, {
                "SKILLFINDER_HOME": str(appdata),
                "SKILLFINDER_ROOTS": "",
            }):
                with patch.dict(os.environ, {"SKILLFINDER_PROJECT_ROOT": str(first)}, clear=False):
                    first_db = config.db_path()
                    roots = config.default_skill_roots()
                    self.assertIn(first.resolve() / ".agents" / "skills", roots)
                    with patch.dict(os.environ, {
                        "SKILLFINDER_ROOTS": str(first / ".agents" / "skills")
                    }):
                        index.build_index(verbose=False)
                    first_names = {h.name for h in index_search("alpha deployment")}
                    self.assertIn("alpha-workflow", first_names)
                    self.assertNotIn("beta-workflow", first_names)

                with patch.dict(os.environ, {"SKILLFINDER_PROJECT_ROOT": str(second)}, clear=False):
                    second_db = config.db_path()
                    self.assertNotEqual(first_db, second_db)
                    with patch.dict(os.environ, {
                        "SKILLFINDER_ROOTS": str(second / ".agents" / "skills")
                    }):
                        index.build_index(verbose=False)
                    second_names = {h.name for h in index_search("beta migration")}
                    self.assertIn("beta-workflow", second_names)
                    self.assertNotIn("alpha-workflow", second_names)

                with patch.dict(os.environ, {"SKILLFINDER_PROJECT_ROOT": str(first)}, clear=False):
                    self.assertEqual(config.db_path(), first_db)
                    first_names = {h.name for h in index_search("alpha deployment")}
                    self.assertIn("alpha-workflow", first_names)
                    self.assertNotIn("beta-workflow", first_names)

    def test_search_reindexes_added_and_removed_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / "skills"
            root.mkdir()
            alpha = root / "alpha-workflow"
            alpha.mkdir()
            alpha_file = alpha / "SKILL.md"
            alpha_file.write_text(
                "---\nname: alpha-workflow\ndescription: alpha deployment pipeline\n---\n",
                encoding="utf-8",
            )

            with patch.dict(os.environ, {
                "SKILLFINDER_HOME": str(base / "data"),
                "SKILLFINDER_ROOTS": str(root),
                "SKILLFINDER_PROJECT_ROOT": str(base),
            }):
                index.build_index(verbose=False)
                from sf.search import find
                first = find("alpha deployment", limit=5)
                self.assertIn("alpha-workflow", {hit["name"] for hit in first["results"]})

                beta = root / "beta-workflow"
                beta.mkdir()
                beta_file = beta / "SKILL.md"
                beta_file.write_text(
                    "---\nname: beta-workflow\ndescription: beta database migration\n---\n",
                    encoding="utf-8",
                )
                added = find("beta database migration", limit=5)
                self.assertTrue(added["rebuilt"])
                self.assertIn("beta-workflow", {hit["name"] for hit in added["results"]})

                alpha_file.unlink()
                alpha.rmdir()
                removed = find("alpha deployment", limit=5)
                self.assertTrue(removed["rebuilt"])
                self.assertNotIn("alpha-workflow", {hit["name"] for hit in removed["results"]})

    def test_nested_skills_are_found_but_generated_trees_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "skills"
            nested = root / "frontend" / "forms" / "validation"
            hidden = root / ".cache" / "not-a-skill"
            nested.mkdir(parents=True)
            hidden.mkdir(parents=True)
            (nested / "SKILL.md").write_text(
                "---\nname: form-validation\ndescription: validate user form input\n---\n",
                encoding="utf-8",
            )
            (hidden / "SKILL.md").write_text(
                "---\nname: hidden-skill\ndescription: hidden test skill\n---\n",
                encoding="utf-8",
            )
            found = {skill.name for skill in index.discover(root)}
            self.assertIn("form-validation", found)
            self.assertNotIn("hidden-skill", found)



def index_search(prompt: str):
    from sf.search import search_local
    return search_local(prompt, limit=10)


class CodexInstallerTests(unittest.TestCase):
    def test_antigravity_config_is_workspace_local_and_keeps_other_servers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            config_path = project / ".agents" / "mcp_config.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(
                '{"mcpServers":{"other":{"command":"keep-me"}}}',
                encoding="utf-8",
            )
            result = install.install_antigravity(project)
            self.assertTrue(result.startswith("wrote "), result)
            import json
            data = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual(data["mcpServers"]["other"]["command"], "keep-me")
            sf = data["mcpServers"]["skillfinder"]
            self.assertEqual(sf["cwd"], str(project.resolve()))
            self.assertEqual(sf["env"]["SKILLFINDER_PROJECT_ROOT"], str(project.resolve()))

    def test_codex_config_merges_idempotently_and_keeps_other_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            config_path = project / ".codex" / "config.toml"
            config_path.parent.mkdir(parents=True)
            original = 'model = "test-model"\n\n[history]\npersistence = "save-all"\n'
            config_path.write_text(original, encoding="utf-8")

            try:
                import tomllib
            except ImportError:
                result = install.install_codex(project)
                self.assertTrue(result.startswith("SKIPPED"), result)
                self.assertEqual(config_path.read_text(encoding="utf-8"), original)
                return

            result = install.install_codex(project)
            self.assertTrue(result.startswith("wrote "), result)
            first_text = config_path.read_text(encoding="utf-8")
            result = install.install_codex(project)
            self.assertTrue(result.startswith("wrote "), result)
            final_text = config_path.read_text(encoding="utf-8")
            self.assertEqual(final_text.count("[mcp_servers.skillfinder]"), 1)
            self.assertEqual(final_text.count("[mcp_servers.skillfinder.env]"), 1)
            self.assertIn('model = "test-model"', final_text)
            self.assertIn('persistence = "save-all"', final_text)
            self.assertEqual(first_text, final_text)

            parsed = tomllib.loads(final_text)
            server = parsed["mcp_servers"]["skillfinder"]
            self.assertEqual(server["cwd"], str(project.resolve()))
            self.assertEqual(server["env"]["SKILLFINDER_PROJECT_ROOT"], str(project.resolve()))

    def test_codex_installer_leaves_invalid_toml_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            config_path = project / ".codex" / "config.toml"
            config_path.parent.mkdir(parents=True)
            original = "model = [\n"
            config_path.write_text(original, encoding="utf-8")
            result = install.install_codex(project)
            self.assertTrue(result.startswith("SKIPPED"), result)
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)

    def test_native_agent_rules_are_managed_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            project.mkdir()
            (project / "AGENTS.md").write_text("Existing project instructions.\n", encoding="utf-8")

            first = install.install_rule(project)
            cursor_path = project / ".cursor" / "rules" / "skillfinder.mdc"
            copilot_path = project / ".github" / "copilot-instructions.md"
            cline_path = project / ".clinerules" / "skillfinder.md"
            antigravity_path = project / ".agents" / "rules" / "skillfinder.md"
            self.assertTrue(first.startswith("updated "), first)
            self.assertTrue(cursor_path.exists())
            self.assertTrue(copilot_path.exists())
            self.assertTrue(cline_path.exists())
            self.assertIn("trigger: model_decision", antigravity_path.read_text(encoding="utf-8"))
            self.assertIn("Existing project instructions.", (project / "AGENTS.md").read_text(encoding="utf-8"))

            snapshot = {p: p.read_text(encoding="utf-8") for p in project.rglob("*") if p.is_file()}
            second = install.install_rule(project)
            self.assertTrue(second.startswith("updated "), second)
            self.assertEqual(snapshot, {p: p.read_text(encoding="utf-8") for p in snapshot})

    def test_zed_config_and_generic_snippets_are_project_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "project"
            settings = project / ".zed" / "settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text('{"theme":"keep"}\n', encoding="utf-8")
            result = install.install_zed(project)
            self.assertTrue(result.startswith("wrote "), result)
            import json
            data = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(data["theme"], "keep")
            server = data["context_servers"]["skillfinder"]
            self.assertEqual(server["env"]["SKILLFINDER_PROJECT_ROOT"], str(project.resolve()))

            portable = json.loads(install.snippet_json(project))
            portable_server = portable["mcpServers"]["skillfinder"]
            self.assertEqual(portable_server["env"]["SKILLFINDER_PROJECT_ROOT"], str(project.resolve()))
            self.assertNotIn("cwd", portable_server)

    def test_malformed_server_maps_are_left_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            target = project / ".cursor" / "mcp.json"
            target.parent.mkdir(parents=True)
            original = '{"mcpServers": []}\n'
            target.write_text(original, encoding="utf-8")
            result = install.install_cursor(project)
            self.assertTrue(result.startswith("SKIPPED"), result)
            self.assertEqual(target.read_text(encoding="utf-8"), original)


class ProviderOptInTests(unittest.TestCase):
    def test_external_reranking_requires_explicit_opt_in(self) -> None:
        with patch.dict(os.environ, {"SKILLFINDER_RERANK": ""}):
            self.assertFalse(config.rerank_opted_in())
        with patch.dict(os.environ, {"SKILLFINDER_RERANK": "on"}):
            self.assertTrue(config.rerank_opted_in())


if __name__ == "__main__":
    unittest.main()
